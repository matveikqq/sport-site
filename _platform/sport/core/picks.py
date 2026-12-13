"""Отбор ставок двумя способами: сначала событие должно быть вероятным, потом цена Winline должна быть выгодной.

Способ 1 «От вероятности» (s1): любой вероятный рынок с хорошей ценой; метки В1 (основа), В2 (надежная), В3 (движение рынка).
Способ 2 «От прогноза» (s2): модель называет исход матча, подходят только рынки, выигрывающие при нем с минимальным счетом.
"""
from .evaluate import X12

GROUPS = ("main", "line")
FORECAST = ("П1", "X", "П2")
# минимальные счета, при которых прогноз сбывается: (хозяева, гости)
MIN_SCORES = {"П1": ((1, 0), (2, 1)), "П2": ((0, 1), (1, 2)), "X": ((0, 0), (1, 1))}

def _extra(r, ctx, cfg):
    t = cfg["tactics"]
    return (t["internal_extra"] if ctx["ref_kind"] == "внутренний" else 0) + (t["model_low_extra"] if ctx["model_low"] and r["grp"] != "main" else 0)

def _base(r, ctx, cfg):
    """Коэффициент, группа и опора: то, без чего рынок не рассматривается ни одной меткой."""
    pk = cfg["picks"]
    if r["grp"] not in GROUPS: return False
    if ctx["ref_kind"] == "внутренний" and r["grp"] == "main": return False   # 1X2 против самого себя не сравниваем
    return pk["odds"][0] <= r["odds"] <= pk["odds"][1]

def common_ok(r, ctx, cfg):
    """Общие правила обоих способов: вероятность от p_min и перевес не ниже порога группы."""
    pk = cfg["picks"]
    return _base(r, ctx, cfg) and r["p"] >= pk["p_min"] and r["ev"] >= pk["thr"][r["grp"]] + _extra(r, ctx, cfg)

def marks_s1(r, ctx, drift, cfg):
    pk = cfg["picks"]; out = []
    falling = drift is not None and drift >= cfg["drift"]      # вероятность заметно упала со снимка А
    if common_ok(r, ctx, cfg) and not falling: out.append("В1")
    if _base(r, ctx, cfg) and r["p"] >= pk["p_safe"] and r["ev"] >= 0 and not falling: out.append("В2")
    t4, steam = cfg["tactics"]["T4"], ctx.get("steam")
    if steam and r["key"] in X12 and r["p"] >= pk["p_min"] and pk["odds"][0] <= r["odds"] <= pk["odds"][1]:
        if steam[X12.index(r["key"])] >= t4["move"] and r["ev"] >= max(t4["min_ev"], 0): out.append("В3")
    return out

def forecast(px):
    return FORECAST[max(range(3), key=lambda i: px[i])]

def fits_forecast(r, fc):
    """Рынок на весь матч, который выигрывает (не возврат) при каждом минимальном счете прогноза
    и проигрывает при каждом минимальном счете хотя бы одного другого исхода: ставка должна зависеть от прогноза.
    Для НБА (с ОТ): чистая победа фаворита или минусовая фора на фаворита (<= -0.5)."""
    k = r["key"].split(":")
    if len(k) < 2 or not r.get("_fn"): return False
    if k[1] == "ot":
        if k[0] == "ml": return k[2] == fc
        if k[0] == "hcp" and len(k) >= 4:
            side, L = k[2], float(k[3])
            return ((fc == "П1" and side == "home") or (fc == "П2" and side == "away")) and L <= -0.5
        return False
    if k[1] != "ft": return False
    f = lambda h, a: r["_fn"]((h, a, 0, 0))
    if not all(f(h, a) > 1e-9 for h, a in MIN_SCORES[fc]): return False
    return any(all(f(h, a) < -1e-9 for h, a in MIN_SCORES[o]) for o in FORECAST if o != fc)

def pick(rows, ctx, drifts, cfg, book):
    """(строка, метки) первого подходящего рынка; rows уже по убыванию перевеса. None, если ничего не подошло."""
    is_s2 = book.endswith("s2")
    fc = forecast(ctx["px"]) if is_s2 else None
    for r in rows:
        if not is_s2:
            m = marks_s1(r, ctx, drifts.get(r["key"]), cfg)
            if m: return r, m
        elif common_ok(r, ctx, cfg) and fits_forecast(r, fc):
            return r, [f"С2:{fc}"]
    return None
