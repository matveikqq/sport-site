"""План дня: пары ESPN ↔ Winline, отбор до 10 матчей, запись day.json."""
import re
from .. import store, settings
from ..core.windows import mins
from .names import similar, key_ru, split_tags

STRONG, PLAUSIBLE, MAX_SHIFT = 0.8, 0.6, 5
BOTH_MIN, BOTH_SUM = 0.7, 1.5
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]

def card_time(when, day_key):
    """Время начала ЧЧ:ММ, если карточка Winline относится к этому дню и матч еще не начался; иначе None."""
    if not when: return None
    y, mo, d = day_key.split("-")
    m = re.match(r"^(Сегодня|(\d\d)\.(\d\d)\.(\d\d)) (\d{1,2}):(\d\d)$", when.strip())
    if not m: return None
    if m.group(1) != "Сегодня" and (m.group(2), m.group(3), m.group(4)) != (d, mo, y[2:]): return None
    return f"{int(m.group(5)):02d}:{m.group(6)}"

def load_aliases():
    al = {k: list(v) for k, v in store.jload(settings.SEED_DIR / "teams.json", {}).items()}
    for k, v in store.jload(store.root() / "teams.json", {}).items():
        al[k] = sorted(set(al.get(k, [])) | set(v))
    return al

def match_pairs(espn, winline, aliases, day_key):
    pairs, unmatched, used = [], [], set()
    cards = [(card_time(w.get("when"), day_key), w) for w in winline]
    for e in espn:
        cands = []
        for t, w in cards:
            if t is None or abs(mins(t) - mins(e["time"])) > MAX_SHIFT: continue
            sh, sa = similar(w.get("home"), e["home"], aliases), similar(w.get("away"), e["away"], aliases)
            if (max(sh, sa) >= STRONG and min(sh, sa) >= PLAUSIBLE) or (min(sh, sa) >= BOTH_MIN and sh + sa >= BOTH_SUM):
                cands.append((min(sh, sa) >= STRONG, t, w, round(sh, 3), round(sa, 3)))
        strong = [c for c in cands if c[0]]
        pick = strong if strong else cands
        reason = None
        if not pick: reason = "не найден на Winline"
        elif len(pick) > 1: reason = "несколько кандидатов на Winline"
        elif pick[0][2]["id"] in used: reason = "матч Winline уже занят другой парой"
        if reason:
            unmatched.append({"match": f"{e['home']} – {e['away']}", "time": e["time"], "espn": e["espn"], "odds": bool(e.get("odds")), "reason": reason})
            continue
        ok, t, w, sh, sa = pick[0]; used.add(w["id"])
        pairs.append({"espn": e, "wl": w, "time": t, "weak": not ok, "score": [sh, sa]})
    return pairs, unmatched

def select(pairs, limit=10, hmin="12:30", hmax="23:45"):
    """Приоритеты: цены DraftKings, разные турниры, окно времени hmin–hmax, не больше 5 в одном 15-минутном отрезке."""
    pool = [p for p in pairs if mins(hmin) <= mins(p["time"]) <= mins(hmax)]
    out, per_tour, per_slot = [], {}, {}
    while pool and len(out) < limit:
        pool.sort(key=lambda p: (not p["espn"].get("odds"), per_tour.get(p["espn"].get("tournament"), 0), p["time"]))
        p = next((x for x in pool if per_slot.get(mins(x["time"]) // 15, 0) < 5), None)
        if p is None: break
        pool.remove(p); out.append(p)
        tr = p["espn"].get("tournament"); per_tour[tr] = per_tour.get(tr, 0) + 1
        sl = mins(p["time"]) // 15; per_slot[sl] = per_slot.get(sl, 0) + 1
    return sorted(out, key=lambda p: p["time"])

TOP_LEAGUES = {"Англия: АПЛ", "Испания: Ла Лига", "Италия: Серия A", "Италия: Серия А", "Германия: Бундеслига", "Франция: Лига 1",
               "Нидерланды: Высшая Лига", "Португалия: Премьер Лига", "Англия: Чемпионшип",
               "Международные (клубы): Лига Чемпионов", "Международные (клубы): Лига Европы", "Международные (клубы): Лига Конференций",
               "Испания: Кубок", "Англия: Кубок ФА", "Италия: Кубок", "Германия: Кубок",
               "США: NBA"}     # расширено 03.12.2026 по решению Матвея
YOUTH_RE = re.compile(r"\(мол\)|до\s?\d\d|U\d\d", re.I)

def league_ok(league, match):
    """Топ-5 лиг, еврокубки, Кубок Испании и матчи сборных; без женского футбола и молодежных сборных. Названия турниров — как у Winline."""
    league = league or ""
    if "Женщин" in league or "(ж)" in (match or ""): return False
    if league in TOP_LEAGUES: return True
    return league.startswith("Международные: ") and not YOUTH_RE.search(league)

def _league(w): return (w.get("tour") or "").replace(" | ", ": ").replace("|", "/")

def build_day(day_key, espn, cards, url_fn, limit=10, leagues=False, hmin="12:30", hmax="23:45", nba_only=False, allow_empty=True, now_time=None):
    """Пишет days/<день>/day.json. Готовый план не перезаписывает (кроме дописывания поверх ночного nba_only или после сбоя retry)."""
    path = store.day_dir(day_key) / "day.json"
    old = store.jload(path, None)
    can_rebuild = old is not None and ((nba_only and old.get("retry_nba")) or (not nba_only and (old.get("nba_only") or old.get("retry"))))
    if old is not None and not can_rebuild: return old
    if old is not None and old.get("retry") and now_time:
        # При повторной сборке после сбоя берем только будущие матчи
        if mins(now_time) > mins(hmin):
            hmin = now_time
    aliases = load_aliases()
    pairs, unmatched = match_pairs(espn, cards, aliases, day_key)
    if not allow_empty and espn and not pairs and old is None and not nba_only:
        raise RuntimeError(f"на Winline не найден ни один матч из {len(espn)} (страница могла не успеть загрузиться)")
    pool = list(pairs)
    if leagues:   # только нужные турниры; остальные видны в unmatched с причиной
        for p in [p for p in pool if not league_ok(_league(p["wl"]), f"{p['wl']['home']} – {p['wl']['away']}")]:
            pool.remove(p); e = p["espn"]
            unmatched.append({"match": f"{e['home']} – {e['away']}", "time": e["time"], "espn": e["espn"], "odds": bool(e.get("odds")),
                              "league": _league(p["wl"]), "reason": "турнир вне списка"})
    allowed_pairs = list(pool)
    url_fails = 0
    while True:   # если адрес матча не получен, его место занимает следующий по приоритету
        new = [p for p in select(pool, limit, hmin=hmin, hmax=hmax) if "url" not in p]
        if not new: break
        for p in new:
            p["url"] = url_fn(p["wl"].get("slug"), p["wl"]["id"]) or ""
            if not p["url"]:
                url_fails += 1
                pool.remove(p); e = p["espn"]
                unmatched.append({"match": f"{e['home']} – {e['away']}", "time": e["time"], "espn": e["espn"], "odds": bool(e.get("odds")),
                                  "reason": "не получен адрес страницы Winline"})
    picked = select(pool, limit, hmin=hmin, hmax=hmax)
    # Массовый обрыв получения адресов (как 02.12 при мигающей сети): не сохраняем обрезанный план,
    # чтобы утренний запуск повторился через 5 минут и добрал все матчи.
    if url_fails >= 3 and len(picked) < limit and url_fails > len(picked):
        raise RuntimeError(f"сбой Winline: не удалось получить адреса {url_fails} матчей")
    matches = list(old["matches"]) if old else []
    seen_espn = {m.get("espn") for m in matches}
    learned = store.jload(store.root() / "teams.json", {})
    for p in picked:
        e, w = p["espn"], p["wl"]
        if e["espn"] in seen_espn: continue
        seen_espn.add(e["espn"])
        provs = [x for x in (e.get("odds") or []) if x]
        ref_label = "DK" if "DraftKings" in provs else (provs[0] if provs else "Winline")
        item = {"n": len(matches) + 1, "match": f"{w['home']} – {w['away']}", "league": _league(w), "time": p["time"], "url": p["url"],
                "espn": e["espn"], "ref": ref_label, "weak": p["weak"],
                "espn_names": f"{e['home']} – {e['away']}", "logos": list(e.get("logos") or [None, None])}
        if p.get("score"): item["match_score"] = p["score"]
        if e.get("sport") == "nba" or str(e["espn"]).startswith("nba:"): item["sport"] = "nba"
        matches.append(item)
        if not p["weak"]:
            for ru, en in ((w["home"], e["home"]), (w["away"], e["away"])):
                k, v = key_ru(ru), split_tags(en, False)[1]
                if k and v and v not in learned.get(k, []): learned.setdefault(k, []).append(v)
    y, mo, d = day_key.split("-")
    unmatched.sort(key=lambda u: (not u["odds"], u["time"]))
    def _sp(x): return "nba" if x.get("sport") == "nba" or str(x.get("espn", "")).startswith("nba:") else "football"
    prev_f = (old or {}).get("funnel") or {}
    prev_ids = (old or {}).get("funnel_ids") or {}
    funnel = {}
    funnel_ids = {}
    for sp in ("football", "nba"):
        p_ids = prev_ids.get(sp) or {}
        e_ids = set(p_ids.get("espn") or []) | {e["espn"] for e in espn if _sp(e) == sp}
        m_ids = set(p_ids.get("matched") or []) | {p["espn"]["espn"] for p in pairs if _sp(p["espn"]) == sp}
        a_ids = set(p_ids.get("allowed") or []) | {p["espn"]["espn"] for p in allowed_pairs if _sp(p["espn"]) == sp}
        pl_ids = {m["espn"] for m in matches if _sp(m) == sp}
        # Если ранее наборов ID не было (старый day.json), берем максимум с предыдущими счетчиками при доборе НБА
        pf = prev_f.get(sp) or {}
        if not p_ids and old and old.get("nba_only") and sp == "nba" and pf:
            if not e_ids:
                funnel[sp] = dict(pf, planned=len(pl_ids))
            else:
                funnel[sp] = {"espn": max(len(e_ids), pf.get("espn", 0)), "matched": max(len(m_ids), pf.get("matched", 0)),
                              "allowed": max(len(a_ids), pf.get("allowed", 0)), "planned": len(pl_ids)}
        else:
            funnel[sp] = {"espn": len(e_ids), "matched": len(m_ids), "allowed": len(a_ids), "planned": len(pl_ids)}
        funnel_ids[sp] = {"espn": sorted(e_ids), "matched": sorted(m_ids), "allowed": sorted(a_ids)}
    day = {"date": f"{d}.{mo}.{y}", "title": f"{int(d)} {MONTHS[int(mo) - 1]}", "matches": matches, "unmatched": unmatched,
           "funnel": funnel, "funnel_ids": funnel_ids}
    if nba_only:
        day["nba_only"] = True
        if espn and not pairs and not matches:
            day["retry_nba"] = True
    # Если ESPN вернул матчи для дневного плана, а на Winline не нашлось ни одной пары — помечаем для повторной попытки
    # (даже если в matches уже лежат ночные матчи НБА)
    if not nba_only and espn and not pairs:
        day["retry"] = True
    store.jsave(path, day); store.jsave(store.root() / "teams.json", learned)
    return day
