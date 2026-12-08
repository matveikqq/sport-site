"""Тактики T1–T4: какие из них берут рынок."""
from .evaluate import X12

def tactics_for(r, ev_ctx, drift, cfg):
    T = cfg["tactics"]; out = []
    k, ev, grp = r["odds"], r["ev"], r["grp"]
    internal = ev_ctx["ref_kind"] == "внутренний"
    extra = (T["internal_extra"] if internal else 0) + (T["model_low_extra"] if ev_ctx["model_low"] and grp != "main" else 0)
    if internal and grp == "main": return out  # 1X2 против самого себя не сравниваем
    for name in ("T1", "T2", "T3"):
        t = T[name]
        if not t.get("on", True): continue
        if not (t["odds"][0] <= k <= t["odds"][1]): continue
        if ev < t["thr"][grp] + extra: continue
        if t.get("drift") and drift is not None and drift >= cfg["drift"]: continue
        out.append(name)
    t4 = T["T4"]
    if t4.get("on", True) and ev_ctx.get("steam") and r["key"] in X12:
        i = X12.index(r["key"])
        if ev_ctx["steam"][i] >= t4["move"] and ev >= t4["min_ev"] and t4["odds"][0] <= k <= t4["odds"][1]: out.append("T4")
    return out
