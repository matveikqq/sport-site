"""Снимок одного матча: А (база), Б (решение и виртуальные ставки), В (закрытие)."""
import re
from .. import settings, store
from .evaluate import evaluate, corr
from .nba import evaluate_nba
from .tactics import tactics_for
from .bank import bank_state
from . import picks as pk
from .windows import mins

MIN_MARKETS = 50
MAX_TIME_SHIFT = 5
LINE_REMOVED = "Winline снял ставки на матч: страница открывается, но рынков на ней нет"
FULL_TABS = ("Комбо", "Счет")   # вкладки, которые есть на странице с полной линией

def short_line(raw, n_markets):
    """Winline сам выставил короткую линию, и разобрана вся она: на странице нет вкладок полной линии,
    а каждый коэффициент на странице стал рынком. Частично загруженная страница сюда не попадает: вкладки у нее есть."""
    head = raw.split("Исход 1X2", 1)[0].split("\n")
    if any(t in head for t in FULL_TABS): return False
    odds = sum(1 for line in raw.split("\n") if re.fullmatch(r"\d+\.\d{1,2}", line.strip()))
    return odds > 0 and n_markets >= odds

NO_NET = ("ERR_NAME_NOT_RESOLVED", "ERR_INTERNET_DISCONNECTED", "ERR_NETWORK_CHANGED",
          "ERR_ADDRESS_UNREACHABLE", "ERR_NETWORK_ACCESS_DENIED", "ERR_NETWORK_IO_SUSPENDED")
NO_NET_RU = "нет интернета на Mac: winline.ru не открылся"
CONN_DROP = ("ERR_CONNECTION_CLOSED", "ERR_CONNECTION_RESET", "ERR_CONNECTION_ABORTED", "ERR_CONNECTION_REFUSED",
             "ERR_TUNNEL_CONNECTION_FAILED", "ERR_PROXY_CONNECTION_FAILED")
CONN_DROP_RU = "соединение с winline.ru сброшено (интернет есть, но мешает VPN или защита сайта — проверь INCY)"
CONN_TIMEOUT = ("ERR_TIMED_OUT", "ERR_CONNECTION_TIMED_OUT")
TIMEOUT_RU = "Winline не ответил вовремя: страница грузилась слишком долго"

def reason(err):
    """Ошибка браузера -> причина по-русски для Telegram. Сырой текст остается в журнале запусков."""
    if not err or err == "не прочитан": return ""
    if any(c in err for c in NO_NET): return NO_NET_RU
    if any(c in err for c in CONN_TIMEOUT) or ("Timeout" in err and "exceeded" in err): return TIMEOUT_RU
    if any(c in err for c in CONN_DROP) or "ERR_CONNECTION_" in err: return CONN_DROP_RU
    first = re.sub(r"https?://\S+", "", err.split("\n", 1)[0]).strip(" :")
    return first[:120]

def _res(status, note="", placed=None): return dict(status=status, note=note, placed=placed or [])

def _bet(day_key, m, r, ev, tm, **kw):
    b = dict(id=f"{day_key}-{m['n']}-{r['key']}", day=day_key, n=m["n"], match=m["match"], league=m["league"], kickoff=m["time"],
             espn=m["espn"], key=r["key"], label=r["label"], grp=r["grp"], odds=r["odds"], p=r["p"], push=r["push"], fair=r["fair"],
             ev=r["ev"], tactics=[], drift=None, ref=ev["ref_kind"], stake=0, bank=False, placed=tm, result=None)
    b.update(kw); return b

def _control(bets, day_key, m, ev, tm, n):
    """Контрольная ставка T5 вне банка: первый рынок с коэффициентом 1.3–10."""
    control = next((r for r in ev["rows"] if 1.3 <= r["odds"] <= 10), None)
    if not control: return
    b = _bet(day_key, m, control, ev, tm, tactics=["T5"], control=True)
    b["id"] = f"{day_key}-{n}-CTRL-{control['key']}"
    if b["id"] not in {x["id"] for x in bets}: bets.append(b)

def _clean_control(bets, day_key, m, ev, tm, n, cfg):
    """Чистый контроль К0 вне банка: 1 прогноз на матч строго среди разрешенных рынков и диапазона коэффициентов."""
    p_cfg = (cfg or {}).get("picks") or {}
    p_min = p_cfg.get("p_min", 0.4)
    lo, hi = (p_cfg.get("odds") or [1.3, 4.0])[:2]
    r = next((x for x in ev["rows"] if x.get("grp") in ("main", "line") and x["p"] >= p_min and lo <= x["odds"] <= hi), None)
    if not r: return
    sp = "nba" if (str(m.get("espn", "")).startswith("nba:") or m.get("sport") == "nba") else "football"
    b = _bet(day_key, m, r, ev, tm, tactics=["К0"], control=True, control_kind="clean", sport=sp)
    b["id"] = f"{day_key}-{n}-CLEAN-{r['key']}"
    if b["id"] not in {x["id"] for x in bets}: bets.append(b)

def _marks(r, ev, drift, cfg, fc):
    """Метки рынка для показа: метки способа 1 и «С2», если рынок прошел бы способ 2."""
    return pk.marks_s1(r, ev, drift, cfg) + (["С2"] if pk.common_ok(r, ev, cfg) and pk.fits_forecast(r, fc) else [])

def snap_match(mode, day_key, m, wl, esp, tm, cfg=None):
    cfg = cfg or store.load_cfg()
    _, st = store.load_day(day_key); n = str(m["n"])
    if n in st[mode]: return _res("dup", "снимок уже есть")
    if not wl or not wl.get("ok") or not wl.get("raw"):
        if (wl or {}).get("error") == "на странице нет рынков": return _res("unread", LINE_REMOVED)
        why = reason((wl or {}).get("error"))
        return _res("unread", "Winline не прочитан" + (f": {why}" if why else ""))
    if wl.get("live"): return _res("live", "на Winline уже лайв")
    if wl.get("time") and abs(mins(wl["time"]) - mins(m["time"])) > MAX_TIME_SHIFT:
        return _res("moved", f"время на Winline {wl['time']}, в плане {m['time']}")
    if mode == "V" and mins(tm) >= min(mins(m["time"]), mins(wl.get("time") or m["time"])):
        return _res("unread", "линия получена не раньше времени начала матча, в закрытие не включена")
    wd = wl.get("day") or ""
    y, mo, d = day_key.split("-")
    if wd == "Завтра" or (len(wd) == 8 and wd[2] == "." and wd != f"{d}.{mo}.{y[2:]}"):
        return _res("moved", f"на Winline матч стоит на другой день: {wd}")
    is_nba = str(m.get("espn", "")).startswith("nba:") or m.get("sport") == "nba"
    try:
        ev = (evaluate_nba if is_nba else evaluate)(m["match"], wl, esp, cfg)
    except Exception as e:
        return _res("error", f"ошибка оценки: {e}")
    short = False
    if is_nba:
        if ev.get("n_markets", 0) < 2: return _res("suspect", f"разобрано рынков НБА: {ev.get('n_markets', 0)}")
    else:
        short = ev.get("n_markets", 0) < MIN_MARKETS
        if short and not short_line(wl["raw"], ev.get("n_markets", 0)): return _res("suspect", f"разобрано рынков: {ev.get('n_markets', 0)}")
    if ev.get("error"): return _res("error", ev["error"])
    dd = store.day_dir(day_key); bets = store.load_bets()
    store.jsave(dd / "snaps" / f"{mode}{n}_{tm.replace(':', '')}.json", {"wl": wl, "espn": esp})
    probs = {r["key"]: r["p"] for r in ev["rows"]}
    a = st["A"].get(n)
    tact, picked, placed, note = {}, set(), [], ""
    sport_kind = "nba" if is_nba else "football"
    all_cfg_books = cfg.get("books") or {}
    books = [k for k, v in all_cfg_books.items() if (v or {}).get("sport", "football") == sport_kind]
    fc = pk.forecast(ev["px"]) if books else None
    for r in ev["rows"]:
        drift = round(a["probs"][r["key"]] / r["p"] - 1, 4) if a and r["key"] in a["probs"] and r["p"] > 0 else None
        tact[r["key"]] = (_marks(r, ev, drift, cfg, fc) if books else tactics_for(r, ev, drift, cfg), drift)

    if mode == "A":
        st["A"][n] = {"time": tm, "probs": probs, "px": ev["px"]}
    elif mode == "V":
        st["V"][n] = {"time": tm, "probs": probs, "odds": {r["key"]: r["odds"] for r in ev["rows"]}, "px": ev["px"]}
        by_key = {r["key"]: r for r in ev["rows"]}
        for b in bets:
            if b["day"] != day_key or str(b["n"]) != n: continue
            r = by_key.get(b["key"])
            if not r: continue
            b["close_odds"] = r["odds"]; b["close_fair"] = r["fair"]
            b["clv_fair"] = round(b["odds"] * r["p"] + r["push"] - 1, 4)
            b["clv_wl"] = round(b["odds"] / r["odds"] - 1, 4)
    elif books:
        drifts = {k: v[1] for k, v in tact.items()}
        ids = {b["id"] for b in bets}; new = []
        for book in books:
            got = pk.pick(ev["rows"], ev, drifts, cfg, book)
            if not got: continue
            r, marks = got
            bs = bank_state(bets, cfg, book)
            day_n = len([b for b in bets if b["day"] == day_key and b.get("bank") and b.get("book") == book])
            lim = cfg.get("max_bets_per_day_book", 5)
            has_money = bs["available"] >= cfg["stake"]
            under_lim = day_n < lim
            bank = has_money and under_lim
            extra = {"avail_at_decision": bs["available"], "day_count_at_decision": day_n,
                     "rule_ver": cfg.get("rule_ver", "v2"),
                     "quoted_at": settings.now_msk().strftime("%Y-%m-%d %H:%M:%S")}
            if not bank:
                reasons = ([] if under_lim else ["day_limit"]) + ([] if has_money else ["low_bank"])
                extra["skip_reason"] = "+".join(reasons)
            b = _bet(day_key, m, r, ev, tm, tactics=marks, drift=drifts.get(r["key"]), stake=cfg["stake"] if bank else 0, bank=bank, book=book, **extra)
            b["id"] = f"{day_key}-{n}-{book}-{r['key']}"
            if b["id"] not in ids:
                bets.append(b); ids.add(b["id"]); new.append(b)
                if bank: placed.append(b); picked.add(r["key"])
        _control(bets, day_key, m, ev, tm, n)
        _clean_control(bets, day_key, m, ev, tm, n, cfg)
        st["B"][n] = {"time": tm, "probs": probs, "px": ev["px"], "picks": [b["id"] for b in new]}
    else:
        picks = []
        for r in ev["rows"]:  # уже по убыванию перевеса
            tl, drift = tact[r["key"]]
            if not tl: continue
            if len(picks) >= cfg["max_bets_per_match"]: break
            if any(abs(corr(ev["J"], r["_fn"], p[0]["_fn"])) >= cfg["corr_max"] for p in picks): continue
            picks.append((r, tl, drift))
        bs = bank_state(bets, cfg)
        day_bets = len([b for b in bets if b["day"] == day_key and b.get("bank")])
        ids = {b["id"] for b in bets}; new = []
        for r, tl, drift in picks:
            bank = bs["available"] >= cfg["stake"] and day_bets < cfg["max_bets_per_day"]
            if bank: bs["available"] -= cfg["stake"]; day_bets += 1
            b = _bet(day_key, m, r, ev, tm, tactics=tl, drift=drift, stake=cfg["stake"] if bank else 0, bank=bank)
            if b["id"] not in ids:
                bets.append(b); ids.add(b["id"]); new.append(b)
                if bank: placed.append(b); picked.add(r["key"])
        _control(bets, day_key, m, ev, tm, n)
        st["B"][n] = {"time": tm, "probs": probs, "px": ev["px"], "picks": [b["id"] for b in new]}

    rows = [dict(key=r["key"], label=r["label"], grp=r["grp"], odds=r["odds"], fair=r["fair"], ev=r["ev"], p=r["p"],
                 tactics=tact[r["key"]][0], drift=tact[r["key"]][1], picked=r["key"] in picked) for r in ev["rows"]]
    store.jsave(dd / "evals" / f"{mode}{n}.json", dict(mode=mode, n=m["n"], time=tm, ref_kind=ev["ref_kind"], px=ev["px"], lam=ev["lam"],
                resid=ev["resid"], steam=ev["steam"], wl_margin=ev["wl_margin"], n_markets=ev["n_markets"], model_low=ev["model_low"], rows=rows))
    store.save_state(day_key, st); store.save_bets(bets)
    if short: note = "; ".join(x for x in (f"короткая линия Winline: {ev['n_markets']} рынков", note) if x)
    return _res("ok", note, placed)
