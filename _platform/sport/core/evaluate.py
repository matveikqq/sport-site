"""Оценка всех рынков матча: модель счета по таймам, подогнанная под ориентир (ESPN или главные рынки Winline)."""
import math, re
from . import fullcalc, wl_parse

X12 = ["x12:ft:П1", "x12:ft:X", "x12:ft:П2"]

def joint(lh, la, rho, share):
    g = fullcalc.grid(lh, la, rho); G = len(g); J = []
    for H in range(G):
        for A in range(G):
            pg = g[H][A]
            if pg < 1e-7: continue
            for h1 in range(H + 1):
                ph = math.comb(H, h1) * share**h1 * (1 - share)**(H - h1)
                for a1 in range(A + 1):
                    pa = math.comb(A, a1) * share**a1 * (1 - share)**(A - a1)
                    J.append(((h1, a1, H - h1, A - a1), pg * ph * pa))
    return J

def prob(J, fn):
    w = p = 0.0
    for s, pr in J:
        v = fn(s)
        if v > 1e-9: w += pr
        elif abs(v) <= 1e-9: p += pr
    return w, p

def corr(J, fa, fb):
    pa = pb = pab = 0.0
    for s, pr in J:
        a, b = fa(s) > 1e-9, fb(s) > 1e-9
        pa += pr * a; pb += pr * b; pab += pr * (a and b)
    den = math.sqrt(max(pa * (1 - pa) * pb * (1 - pb), 1e-12))
    return (pab - pa * pb) / den

def wl_main(ms):
    d = {m["key"]: m["odds"] for m in ms}
    x12 = [d.get(k) for k in X12]
    tots = []
    for k, v in d.items():
        m = re.match(r"tot:ft:all:o:(\d+\.5)$", k)
        if m and d.get(f"tot:ft:all:u:{m.group(1)}"):
            L = float(m.group(1))
            if 1.5 <= L <= 3.5: tots.append({"line": L, "over": v, "under": d[f"tot:ft:all:u:{m.group(1)}"]})
    return x12, tots

def evaluate(match, wl, esp, cfg):
    """dict: ref_kind, px, lam, rows (по убыванию перевеса; _fn не сериализуется), J. Или {"error": ...}."""
    ms = [m for m in wl_parse.parse(wl["raw"], wl.get("home"), wl.get("away")) if m["grp"] != "error"]
    x12w, totw = wl_main(ms)
    srcs = ((esp or {}).get("dk"), (esp or {}).get("b365"))
    alts = [x["x12"] for x in srcs if x and x.get("x12") and all(x["x12"])]
    tots = [x["total"] for x in srcs if x and x.get("total") and x["total"].get("over") and x["total"].get("under")]
    if alts:
        ref_kind = "внешний"
        ps = []
        for a in alts:
            s = sum(1 / x for x in a); ps.append([(1 / x) / s for x in a])
        px = [sum(p[i] for p in ps) / len(ps) for i in range(3)]
        ref_tots = tots
    elif all(x12w):
        ref_kind = "внутренний"
        s = sum(1 / x for x in x12w); px = [(1 / x) / s for x in x12w]
        ref_tots = totw
    else:
        return {"error": "нет 1X2 ни у ESPN, ни у Winline", "match": match, "n_markets": len(ms)}
    (lh, la, rho), g, resid, ntot = fullcalc.fit(px, ref_tots)
    J = joint(lh, la, rho, cfg["half_share"])
    direct = {X12[0]: px[0], X12[1]: px[1], X12[2]: px[2],
              "dc:ft:1X": px[0] + px[1], "dc:ft:12": px[0] + px[2], "dc:ft:X2": px[1] + px[2]}
    rows = []
    for m in ms:
        if m["key"] in direct: pw, pp = direct[m["key"]], 0.0
        else: pw, pp = prob(J, m["fn"])
        if pw <= 1e-6: continue
        ev = pw * m["odds"] + pp - 1
        rows.append(dict(key=m["key"], label=m["label"], grp=m["grp"], odds=m["odds"], p=round(pw, 5), push=round(pp, 5),
                         fair=round((1 - pp) / pw, 3), ev=round(ev, 4), _fn=m["fn"]))
    rows.sort(key=lambda r: -r["ev"])
    steam = None
    dk = (esp or {}).get("dk") or {}
    if dk.get("x12_open") and all(dk["x12_open"]) and dk.get("x12") and all(dk["x12"]):
        so = sum(1 / x for x in dk["x12_open"]); sn = sum(1 / x for x in dk["x12"])
        steam = [round(((1 / dk["x12"][i]) / sn) / ((1 / dk["x12_open"][i]) / so) - 1, 4) for i in range(3)]
    return dict(match=match, ref_kind=ref_kind, px=[round(x, 4) for x in px], lam=[round(lh, 3), round(la, 3)], rho=round(rho, 3),
                resid=round(resid, 4), n_tot=ntot, model_low=(resid > 0.02 or ntot == 0), steam=steam,
                wl_margin=round(sum(1 / x for x in x12w) - 1, 4) if all(x12w) else None, rows=rows, J=J, n_markets=len(ms))
