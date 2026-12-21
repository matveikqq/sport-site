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
        cache[k] = (bool(fs), fns)
    return cache[k]

def fn_by_key(key, espn_id=""):
    """Резервный расчет по точному ключу рынка (когда снимок Б отсутствует).
    Поддерживает основные и линейные рынки футбола (ft/1h/2h) и НБА (ot). Неизвестный ключ -> None."""
    if not key: return None
    parts = key.split(":")
    fam = parts[0]
    is_nba = str(espn_id).startswith("nba:")
    try:
        if is_nba or (len(parts) > 1 and parts[1] == "ot"):
            if fam == "ml" and len(parts) == 3 and parts[1] == "ot":
                if parts[2] == "П1": return lambda s: s[0] - s[1]
                if parts[2] == "П2": return lambda s: s[1] - s[0]
            if fam == "tot" and len(parts) == 5 and parts[1] == "ot" and parts[2] == "all" and parts[3] in ("o", "u"):
                L = float(parts[4]); over = parts[3] == "o"
                return (lambda s, L=L: (s[0] + s[1]) - L) if over else (lambda s, L=L: L - (s[0] + s[1]))
            if fam == "hcp" and len(parts) == 4 and parts[1] == "ot" and parts[2] in ("home", "away"):
                hv = float(parts[3]); side = parts[2]
                return (lambda s, hv=hv: (s[0] - s[1]) + hv) if side == "home" else (lambda s, hv=hv: (s[1] - s[0]) + hv)
            return None
        if len(parts) < 3 or parts[1] not in ("ft", "1h", "2h"): return None
        p = parts[1]
        if fam == "btts" and len(parts) == 3 and parts[2] in ("Да", "Нет"):
            yes = parts[2] == "Да"
            return lambda s, yes=yes, p=p: (1 if (min(wl_parse.per(s, p)) > 0) == yes else -1)
        if fam == "tot" and len(parts) == 5 and parts[2] in ("all", "home", "away") and parts[3] in ("o", "u"):
            L = float(parts[4]); over = parts[3] == "o"
            who = {"home": 0, "away": 1}.get(parts[2])
            if wl_parse.quarter(L): return None
            def _ftot(s, over=over, L=L, p=p, who=who):
                h, a = wl_parse.per(s, p); n = (h + a) if who is None else (h, a)[who]
                return (n - L) if over else (L - n)
            return _ftot
        if fam == "x12" and len(parts) == 3 and parts[2] in ("П1", "X", "П2"):
            f = {"П1": lambda h, a: 1 if h > a else -1, "X": lambda h, a: 1 if h == a else -1, "П2": lambda h, a: 1 if a > h else -1}[parts[2]]
            return lambda s, f=f, p=p: f(*wl_parse.per(s, p))
        if fam == "dc" and len(parts) == 3 and parts[2] in ("1X", "12", "X2"):
            f = {"1X": lambda h, a: 1 if h >= a else -1, "12": lambda h, a: 1 if h != a else -1, "X2": lambda h, a: 1 if a >= h else -1}[parts[2]]
            return lambda s, f=f, p=p: f(*wl_parse.per(s, p))
        if fam == "ah" and len(parts) == 4 and parts[2] in ("home", "away"):
            hv = float(parts[3]); side = parts[2]
            if wl_parse.quarter(abs(hv)): return None
            return (lambda s, hv=hv, p=p: (wl_parse.per(s, p)[0] - wl_parse.per(s, p)[1]) + hv) if side == "home" else \
                   (lambda s, hv=hv, p=p: (wl_parse.per(s, p)[1] - wl_parse.per(s, p)[0]) + hv)
    except ValueError:
        return None
    return None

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
        has_snap, mfns = _market_fns(b["day"], b["n"], fns, b.get("espn", ""))
        fn = mfns.get(b["key"])
        used_fallback = False
        if fn is None and not has_snap:
            fn = fn_by_key(b["key"], b.get("espn", ""))
            used_fallback = fn is not None
        if fn is None:
            reason = "рынок не найден в снимке Б" if has_snap else "нет снимка Б, неизвестный рынок"
            miss.append(f"{b['match']}: {b['label']} ({reason})"); continue
        v = fn(tuple(s))
        res = "выигрыш" if v > 1e-9 else ("возврат" if abs(v) <= 1e-9 else "проигрыш")
        stake = b["stake"] if b["stake"] else 1000  # бумажные считаем на 1000 для статистики
        prof = stake * (b["odds"] - 1) if res == "выигрыш" else (0 if res == "возврат" else -stake)
        b["result"] = res
        b["settled_at"] = (now or settings.now_msk()).strftime("%Y-%m-%d %H:%M:%S")
        b["score"] = f"{s[0]}:{s[1]}" if str(b.get("espn", "")).startswith("nba:") else f"{s[0]}:{s[1]} / {s[0]+s[2]}:{s[1]+s[3]}"
        if used_fallback: b["settle_rule"] = "key_fallback"
        b["profit"] = round(prof, 2) if b.get("bank") else 0; b["paper_profit"] = round(prof, 2); done.append(b)
    if done: store.save_bets(bets)
    return dict(settled=len(done), missing=sorted(set(miss)), bets=done)
