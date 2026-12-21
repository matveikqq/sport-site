"""Общая модель данных для сайта и бота: день, матчи, последние снимки, выгодные и невыгодные рынки."""
import datetime, re
from . import store
from .markets import explain
from .core.windows import WIN

MODE_RU = {"A": "А", "B": "Б", "V": "В"}
KEY_RE = re.compile(r"^(x12:ft:|dc:ft:|btts:ft:|tot:ft:all:[ou]:(1\.5|2\.5|3\.5)$|ml:ot:)")
WINDOWS = {k: hi for k, (_, hi) in WIN.items()}   # за сколько минут до начала открывается окно снимка

def is_key_market(key):
    """Основные рынки матча: исход, двойной шанс, обе забьют, тоталы 1.5–3.5."""
    return bool(KEY_RE.match(key or ""))

def ago(minutes):
    if minutes is None or minutes < 0: return ""
    if minutes < 60: return f"{minutes} мин назад"
    return f"{minutes // 60} ч {minutes % 60} мин назад"

def kick_text(minutes):
    """Сколько до начала матча. Без подтвержденного статуса источника не пишем «завершен»."""
    if minutes > 0:
        if minutes < 60: return f"через {minutes} мин"
        return f"через {minutes // 60} ч {minutes % 60} мин"
    return "идет" if minutes > -115 else "итог не подтвержден"

def _hm(t):
    h, m = map(int, t.split(":")); return h * 60 + m

def load_evals(day, n):
    return {mode: store.jload(store.day_dir(day) / "evals" / f"{mode}{n}.json", None) for mode in "ABV"}

def latest_eval(day, n):
    """(режим, оценка, оценка предыдущего снимка) или (None, None, None)."""
    evs = load_evals(day, n)
    mode = next((x for x in "VBA" if evs[x]), None)
    if not mode: return None, None, None
    prev = evs["B"] or evs["A"] if mode == "V" else (evs["A"] if mode == "B" else None)
    return mode, evs[mode], prev

def likely_first(r):
    """Порядок показа: от самого вероятного исхода к наименее вероятному, при равной вероятности — больший перевес выше.
    Так сверху стоят рынки, на которые мы реально ставим, а не кэфы 50–100 с большим перевесом.
    Порядок в оценке (по перевесу) не трогаем: по нему выбирается контрольная ставка."""
    return (-(r.get("p") or 0), -r["ev"])

def _match_item(day, today, now_min, m, st):
    n = str(m["n"]); mode, ev, prev = latest_eval(day, m["n"])
    left = _hm(m["time"]) - now_min if day == today else None
    names = m["match"].split(" – ", 1)
    done = [n in st[x] for x in "ABV"]
    # Подсветка следующего/активного снимка по тем же правилам окон, что у сборщика (windows.due / next_snapshot)
    can_a = (not done[0]) and (not done[1]) and left is not None and left > 60
    can_b = (not done[1]) and left is not None and left > 8 and not can_a
    can_v = done[1] and (not done[2]) and left is not None and left > WIN["V"][0]
    next_flags = [can_a, can_b, can_v]
    logos = [u if isinstance(u, str) and u.startswith("https://a.espncdn.com/") else None for u in (m.get("logos") or [])][:2]
    item = dict(m=m, n=m["n"], home=names[0], away=names[1] if len(names) > 1 else "", logos=(logos + [None, None])[:2], left=left,
                kick=f"{day}T{m['time']}:00+03:00", kick_text=kick_text(left) if left is not None else "", started=left is None or left <= 0,
                snaps=[(MODE_RU[x], done[i], next_flags[i]) for i, x in enumerate("ABV")],
                snap_times={x: (st[x].get(n) or {}).get("time") if n in st[x] else None for x in "ABV"},
                ev=ev, mode=MODE_RU[mode] if mode else "", mode_id=mode, rows=[], age="", age_min=None, snap_at=None)
    if ev:
        prev_odds = {r["key"]: r["odds"] for r in prev["rows"]} if prev else {}
        for r in ev["rows"]:
            p = prev_odds.get(r["key"])
            item["rows"].append(dict(r, prev=p, move=(r["odds"] / p - 1) if p and p != r["odds"] else None,
                                     ex=explain(r["key"], item["home"], item["away"])))
        item["rows"].sort(key=likely_first)
        item["snap_at"] = f"{day}T{ev['time']}:00+03:00"
        if day == today:
            item["age_min"] = now_min - _hm(ev["time"]); item["age"] = ago(item["age_min"])
    return item

def day_view(day, now):
    today = now.strftime("%Y-%m-%d"); now_min = now.hour * 60 + now.minute
    plan, st = store.load_day(day)
    matches = [_match_item(day, today, now_min, m, st) for m in (plan or {}).get("matches", [])]
    return dict(day=day, today=today, plan=plan, state=st, matches=matches)

def _upcoming(view):
    """Матчи, по которым еще можно смотреть цены: сегодня только не начавшиеся, в прошлые дни все."""
    return [it for it in view["matches"] if view["day"] != view["today"] or not it["started"]]

def value_rows(view, min_ev=0.0, grp=""):
    """Рынки с перевесом выше порога по не начавшимся матчам, от самого вероятного к наименее вероятному."""
    out = [dict(r, match=it["m"]["match"], time=it["m"]["time"], n=it["n"]) for it in _upcoming(view) for r in it["rows"]
           if r["ev"] > min_ev and (not grp or r["grp"] == grp)]
    return sorted(out, key=likely_first)

def bad_rows(view):
    """Основные рынки с отрицательным перевесом: где цена Winline хуже справедливой. От худшего к лучшему."""
    out = [dict(r, match=it["m"]["match"], time=it["m"]["time"], n=it["n"]) for it in _upcoming(view) for r in it["rows"]
           if r["ev"] < 0 and is_key_market(r["key"])]
    return sorted(out, key=lambda r: r["ev"])

def next_snapshot(view):
    """Ближайший ожидаемый снимок: {mode, mode_ru, n, match, wait}; wait = 0, если окно уже открыто. None, если снимков больше не будет."""
    if view["day"] != view["today"]: return None
    st, best = view["state"], None
    for it in view["matches"]:
        m, n, left = it["m"], str(it["n"]), it["left"]
        if m.get("skip"): continue
        cands = []
        if n not in st["B"]:
            if n not in st["A"] and left > 60: cands.append(("A", max(left - WINDOWS["A"], 0)))
            if left > 8: cands.append(("B", max(left - WINDOWS["B"], 0)))
        elif n not in st["V"] and left > WIN["V"][0]:
            cands.append(("V", max(left - WINDOWS["V"], 0)))
        if not cands: continue
        mode, wait = min(cands, key=lambda c: c[1])
        key = (wait, left)
        if best is None or key < best[0]:
            best = (key, dict(mode=mode, mode_ru=MODE_RU[mode], n=it["n"], match=m["match"], wait=wait))
    return best[1] if best else None

def bet_now(bet):
    """Перевес ставки по последнему снимку матча: коэффициент ставки против текущей справедливой цены. None, если снимка или рынка нет."""
    _, ev, _ = latest_eval(bet["day"], bet["n"])
    r = next((x for x in (ev or {}).get("rows", []) if x["key"] == bet["key"]), None)
    if not r: return None
    push = 1 - r["p"] * r["fair"]              # справедливая цена = (1 - возврат) / вероятность
    if push < 0.004: push = 0.0
    return bet["odds"] * r["p"] + push - 1

def summary(view):
    bets = [b for b in store.load_bets() if b["day"] == view["day"] and b.get("bank")]
    return dict(matches=len(view["matches"]), snaps_done=sum(1 for it in view["matches"] for _, d, _ in it["snaps"] if d),
                snaps_total=3 * len(view["matches"]), bets=len(bets))

def day_activity(day, bets):
    """Итоги по дате матча (МСК); не путать с датой записи результата в журнал."""
    groups = {"bank": "Виртуальные банки", "control": "Контроль вне банка", "other": "Прочие вне банка"}
    counts = {key: [0, 0] for key in groups}  # рассчитано, ждут результата
    pending = 0
    for b in bets:
        d = b.get("day")
        if not d: continue
        waiting = b.get("result") is None
        if d < day and waiting: pending += 1
        if d != day: continue
        key = "control" if b.get("control") else ("bank" if b.get("bank") else "other")
        counts[key][int(waiting)] += 1
    lines = []
    for key, (done, waiting) in counts.items():
        total = done + waiting
        if key == "other" and not total: continue
        if total:
            lines.append(f"{groups[key]}: рассчитано {done} из {total}, в ожидании {waiting}.")
        elif key == "bank":
            lines.append("Виртуальные банки: ставок 0.")
        else:
            lines.append("Контроль вне банка: записей 0.")
    if pending:
        lines.append(f"Еще ждут результата по матчам прошлых дней: {pending}.")
    return lines

def settlement_text(r):
    """Не приписываем старые итоги виртуальным банкам без разбивки в журнале."""
    if r.get("error"): return "Расчет: сбой запуска"
    fields = ("settled_bank", "settled_control", "settled_paper")
    if all(r.get(k) is not None for k in fields):
        text = (f"Расчет: в банках {r['settled_bank']}, контроль {r['settled_control']}, "
                f"прочие вне банка {r['settled_paper']}")
    else:
        text = f"Расчет: записей с результатом — {r.get('settled', 0)} (все категории)"
    if r.get("missing"):
        text += f". Без результата: записей в журнале {len(r['missing'])}"
    return text

def plan_summary(plan):
    """В журнал не попадают все матчи за пределами плана. Не угадываем данные старых дней."""
    if plan.get("retry"):
        return "План пока не подтвержден. Ждем повторной проверки источников."
    matches = plan.get("matches") or []
    excluded = len(plan.get("unmatched") or [])
    funnel = plan.get("funnel") or {}
    groups = [funnel.get(key) or {} for key in ("football", "nba")]
    if all(isinstance(g.get("espn"), int) and isinstance(g.get("planned"), int)
           and 0 <= g["planned"] <= g["espn"] for g in groups):
        total = sum(g["espn"] for g in groups)
        outside = total - len(matches)
        if sum(g["planned"] for g in groups) == len(matches) and outside >= excluded:
            return (f"В плане {len(matches)} из {total} матчей ESPN. Вне плана: {outside}. "
                    f"С указанной причиной: {excluded}, без разбивки: {outside - excluded}.")
    return f"В плане матчей: {len(matches)}. Записей с причиной исключения: {excluded}."

# ---------- связь с сервисом ----------
FRESH_MIN, WORK_FROM, HELLO_FROM = 20, 10, 9     # единый порог свежести 20 мин (2 цикла Actions по 10 мин); в 9:00 утренний wake

def service_state(hb, now, active=None):
    """none — ни разу не запускался; ok — на связи; morning — с 9 до 10 после утреннего wake;
    night — тихое окно (08:00–09:59 без активного плана); stale — нет связи больше 20 минут."""
    if not hb: return "none"
    try: age = (now.replace(tzinfo=None) - datetime.datetime.strptime(hb, "%Y-%m-%d %H:%M:%S")).total_seconds() / 60
    except ValueError: return "stale"
    hello = HELLO_FROM <= now.hour < WORK_FROM and hb[:10] == now.strftime("%Y-%m-%d") and int(hb[11:13]) >= HELLO_FROM
    if hello: return "morning"
    if age <= FRESH_MIN: return "ok"
    quiet = 8 <= now.hour < WORK_FROM and not active
    return "night" if quiet else "stale"


def plural(n):
    if n % 10 == 1 and n % 100 != 11: return f"{n} матч"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14): return f"{n} матча"
    return f"{n} матчей"

def empty_plan_text(espn_list, unmatched):
    """Почему план пуст: по правилам ничего не подошло или Winline не нашел ни одного матча."""
    from collections import Counter
    c = Counter(u.get("reason") for u in unmatched)
    off, miss = c.get("турнир вне списка", 0), len(unmatched) - c.get("турнир вне списка", 0)
    parts = ([f"{off} из турниров вне списка (кубки, низшие лиги, женский и молодежный футбол)"] if off else []) + \
            ([f"{miss} нет на Winline"] if miss else [])
    return f"У ESPN {plural(len(espn_list))}, но по нашим правилам ничего не подходит: {', '.join(parts)}." if parts else ""

def day_funnel(day_key, now=None):
    """Воронка от расписания до ставки по видам спорта (уникальные матчи; ожидающие Б не считаются пропусками)."""
    plan, st = store.load_day(day_key)
    if plan is None: return []
    bets = [b for b in store.load_bets() if b.get("day") == day_key and b.get("bank")]
    today = now.strftime("%Y-%m-%d") if now else None
    now_min = (now.hour * 60 + now.minute) if now else None
    f_raw = plan.get("funnel") or {}
    ms = plan.get("matches") or []
    def _sp(x): return "nba" if x.get("sport") == "nba" or str(x.get("espn", "")).startswith("nba:") else "football"
    rows = []
    for sp, label in (("football", "Футбол"), ("nba", "НБА")):
        sp_ms = [m for m in ms if _sp(m) == sp]
        b_done = sum(1 for m in sp_ms if str(m["n"]) in st["B"])
        if today == day_key and now_min is not None:
            b_closed = sum(1 for m in sp_ms if (_hm(m["time"]) - now_min) <= 8)
            b_missed = sum(1 for m in sp_ms if (_hm(m["time"]) - now_min) <= 8 and str(m["n"]) not in st["B"])
        else:
            b_closed = len(sp_ms)
            b_missed = len(sp_ms) - b_done
        cands = 0
        for m in sp_ms:
            ev = store.jload(store.day_dir(day_key) / "evals" / f"B{m['n']}.json", None)
            if ev and any(r.get("tactics") for r in ev.get("rows") or []):
                cands += 1
        bk_n = sum(1 for b in bets if _sp(b) == sp)
        fr = f_raw.get(sp)
        rows.append(dict(
            sport=sp, label=label,
            espn=fr["espn"] if fr and "espn" in fr else None,
            matched=fr["matched"] if fr and "matched" in fr else None,
            allowed=fr["allowed"] if fr and "allowed" in fr else None,
            planned=len(sp_ms), b_closed=b_closed, b_done=b_done, b_missed=b_missed,
            candidates=cands, bank_bets=bk_n,
        ))
    tot = dict(sport="total", label="Всего",
               espn=sum(r["espn"] for r in rows) if all(r["espn"] is not None for r in rows) else None,
               matched=sum(r["matched"] for r in rows) if all(r["matched"] is not None for r in rows) else None,
               allowed=sum(r["allowed"] for r in rows) if all(r["allowed"] is not None for r in rows) else None,
               planned=sum(r["planned"] for r in rows),
               b_closed=sum(r["b_closed"] for r in rows),
               b_done=sum(r["b_done"] for r in rows),
               b_missed=sum(r["b_missed"] for r in rows),
               candidates=sum(r["candidates"] for r in rows),
               bank_bets=sum(r["bank_bets"] for r in rows))
    rows.append(tot)
    return rows
