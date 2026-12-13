"""Расчет открытых ставок по счетам таймов."""
import datetime, glob
from .. import settings, store
from . import espn, nba, wl_parse

def _market_fns(day, n, cache, espn_id=""):
    k = (day, str(n))
    if k not in cache:
        fs = sorted(glob.glob(str(store.day_dir(day) / "snaps" / f"B{n}_*.json")))
        fns = {}
        if fs:
            w = store.jload(fs[0], {}).get("wl") or {}
            parser = nba.parse_nba if str(espn_id).startswith("nba:") else wl_parse.parse
            try: fns = {x["key"]: x["fn"] for x in parser(w.get("raw", ""), w.get("home"), w.get("away")) if x.get("fn")}
            except Exception: fns = {}
        cache[k] = fns
    return cache[k]

SETTLE_AFTER_MIN = 105   # раньше матч точно не закончен: ESPN не спрашиваем

def _over(b, now):
    """С начала матча прошло больше SETTLE_AFTER_MIN минут (время начала по Москве в день плана)."""
    try: start = datetime.datetime.strptime(f"{b['day']} {b['kickoff']}", "%Y-%m-%d %H:%M").replace(tzinfo=settings.MSK)
    except (KeyError, ValueError): return True
    return now >= start + datetime.timedelta(minutes=SETTLE_AFTER_MIN)

def settle_open(score_fn=None, now=None):
    """Рассчитывает ставки без результата за любые дни. С now — только матчи, которые уже должны были закончиться.
    Повторный запуск безопасен. bets — ставки, рассчитанные в этот раз."""
    score_fn = score_fn or espn.score
    bets = store.load_bets(); scores, fns, miss, done = {}, {}, [], []
    for b in bets:
        if b.get("result") is not None: continue
        if now is not None and not _over(b, now): continue
        k = (b["day"], str(b["n"]))
        if k not in scores:
            try: scores[k] = score_fn(b["espn"])
            except Exception as e: scores[k] = (None, f"ошибка: {e}")
        s, status = scores[k]
        if not s: miss.append(f"{b['match']} ({status})"); continue
        fn = _market_fns(b["day"], b["n"], fns, b.get("espn", "")).get(b["key"])
        if fn is None: miss.append(f"{b['match']}: {b['label']} (нет снимка Б)"); continue
        v = fn(tuple(s))
        res = "выигрыш" if v > 1e-9 else ("возврат" if abs(v) <= 1e-9 else "проигрыш")
        stake = b["stake"] if b["stake"] else 1000  # бумажные считаем на 1000 для статистики
        prof = stake * (b["odds"] - 1) if res == "выигрыш" else (0 if res == "возврат" else -stake)
        b["result"] = res
        b["settled_at"] = (now or settings.now_msk()).strftime("%Y-%m-%d %H:%M:%S")
        b["score"] = f"{s[0]}:{s[1]}" if str(b.get("espn", "")).startswith("nba:") else f"{s[0]}:{s[1]} / {s[0]+s[2]}:{s[1]+s[3]}"
        b["profit"] = round(prof, 2) if b.get("bank") else 0; b["paper_profit"] = round(prof, 2); done.append(b)
    if done: store.save_bets(bets)
    return dict(settled=len(done), missing=sorted(set(miss)), bets=done)
