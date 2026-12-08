"""Расчет перевеса по всем основным рынкам матча (стратегия v1 + правки 08.11). Проверено 08.11.2026.

Запуск: python3 -I fullcalc.py in.json [a_out.json]
  in.json: {"matches":[{"match":"Брест – Лион","league":"Лига 1",
     "winline": <JSON из winline_extract.js>,
     "ref_x12":[П1,Х,П2 лучшие цены odds.ru] (или null),
     "alts":[[Bet 365 1X2],[DraftKings 1X2]],
     "ref_totals":[{"line":2.5,"over":1.74,"under":2.10},{"line":2.75,"over":1.975,"under":1.875}],
     "pinnacle":false}]}
  a_out.json: выход этого же скрипта на снимке А (для правила дрейфа). Без него кандидаты только бумажные.
Выход: таблица в консоль и <in>_out.json.

Как считается:
 - 1X2 и двойной шанс: прямо из рынка без маржи (как calc.py, с заменой выбросов). Порог +3% (+5% при низкой уверенности).
 - Тоталы всех линий, азиатские форы, обе забьют, индивидуальные тоталы: модель Пуассона с поправкой Диксона – Коулза,
   подогнанная под рынок (1X2 без маржи + тоталы DraftKings и Bet 365 без маржи). Своего мнения в модели нет.
   Порог +6% (+8% при низкой уверенности или плохой подгонке): модель грубее прямой цены рынка.
 - Целые линии (2.0, -1.0 и т. п.) считаются с возвратом.
Тестовый уровень (с 08.11, по просьбе Матвея): перевес от +2% (рынок) или +4% (модель) до порога = «ТЕСТ»,
 условные 1000, но учет отдельно от основных ставок. Те же фильтры и лимит 2 на матч (основные ставки идут первыми).
Фильтры (правила 07–08.11): коэф. Winline от 1.25 до 6.0; дрейф: если справедливый коэф. исхода вырос от А к Б на 3%+, не берем;
 без снимка А только бумажная; до 2 ставок на матч, вторая только если корреляция с первой ниже 0.25 (иначе это та же идея).
"""
import json, sys, math

MAX_ODDS, MIN_ODDS, DRIFT, CORR_MAX, MAX_PER_MATCH = 6.0, 1.25, 0.03, 0.25, 2
THR_DIRECT, THR_MODEL = 0.03, 0.06
TEST_TIER = False  # тест +2% включается только флагом "test_tier" в day.json (разово 08.11)
G = 11

def pois(l, k): return math.exp(-l) * l**k / math.factorial(k)

def grid(lh, la, rho):
    g = [[pois(lh, i) * pois(la, j) for j in range(G)] for i in range(G)]
    tau = {(0, 0): 1 - lh*la*rho, (0, 1): 1 + lh*rho, (1, 0): 1 + la*rho, (1, 1): 1 - rho}
    for (i, j), t in tau.items(): g[i][j] *= max(t, 0)
    s = sum(map(sum, g))
    return [[x/s for x in row] for row in g]

def settle(g, f):
    """f(i,j) -> число v: v>0 выигрыш, v=0 возврат. Возвращает (P выигрыша, P возврата)."""
    w = p = 0.0
    for i in range(G):
        for j in range(G):
            v = f(i, j)
            if v > 1e-9: w += g[i][j]
            elif abs(v) <= 1e-9: p += g[i][j]
    return w, p

def asian_ev(g, f_line, line, k):
    """EV ставки по линии с учетом четвертных линий (x.25 / x.75 делятся пополам)."""
    frac = round((line * 4) % 2, 6)
    if frac in (1.0,):  # четвертная линия
        lo, hi = line - 0.25, line + 0.25
        return 0.5 * asian_ev(g, f_line, lo, k) + 0.5 * asian_ev(g, f_line, hi, k)
    w, p = settle(g, lambda i, j: f_line(i, j, line))
    return w * k + p - 1

def x12_probs(g):
    h = sum(g[i][j] for i in range(G) for j in range(G) if i > j)
    d = sum(g[i][i] for i in range(G))
    return [h, d, 1 - h - d]

def demargin2(o, u):
    s = 1/o + 1/u
    return o * s, u * s  # справедливые коэф.

def nelder_mead(f, x0, step=0.15, iters=400):
    n = len(x0)
    pts = [list(x0)] + [[x0[k] + (step if k == i else 0) for k in range(n)] for i in range(n)]
    vals = [f(p) for p in pts]
    for _ in range(iters):
        order = sorted(range(n+1), key=lambda i: vals[i]); pts = [pts[i] for i in order]; vals = [vals[i] for i in order]
        c = [sum(p[k] for p in pts[:-1]) / n for k in range(n)]
        r = [c[k] + (c[k] - pts[-1][k]) for k in range(n)]; fr = f(r)
        if fr < vals[0]:
            e = [c[k] + 2*(c[k] - pts[-1][k]) for k in range(n)]; fe = f(e)
            pts[-1], vals[-1] = (e, fe) if fe < fr else (r, fr)
        elif fr < vals[-2]: pts[-1], vals[-1] = r, fr
        else:
            cc = [c[k] + 0.5*(pts[-1][k] - c[k]) for k in range(n)]; fc = f(cc)
            if fc < vals[-1]: pts[-1], vals[-1] = cc, fc
            else:
                pts = [pts[0]] + [[pts[0][k] + 0.5*(p[k] - pts[0][k]) for k in range(n)] for p in pts[1:]]
                vals = [vals[0]] + [f(p) for p in pts[1:]]
    i = min(range(n+1), key=lambda i: vals[i]); return pts[i], vals[i]

f_over = lambda i, j, L: (i + j) - L
f_under = lambda i, j, L: L - (i + j)

def fit(px12, totals):
    tgt = []
    for t in totals:
        if t and t.get("over") and t.get("under"):
            fo, fu = demargin2(t["over"], t["under"]); tgt.append((t["line"], fo, fu))
    def loss(x):
        lh, la, rho = x
        if lh <= 0.05 or la <= 0.05 or abs(rho) > 0.25: return 1e9
        g = grid(lh, la, rho)
        e = sum((a - b)**2 for a, b in zip(x12_probs(g), px12))
        for L, fo, fu in tgt:
            e += 0.25 * (asian_ev(g, f_over, L, fo)**2 + asian_ev(g, f_under, L, fu)**2)
        return e
    best = None
    for lh0, la0 in ((1.4, 1.1), (1.8, 0.9), (1.0, 1.5), (2.3, 0.6)):
        x, v = nelder_mead(loss, [lh0, la0, -0.05])
        if best is None or v < best[1]: best = (x, v)
    x = best[0]; g = grid(*x)
    resid = max(abs(a - b) for a, b in zip(x12_probs(g), px12))
    return x, g, resid, len(tgt)

def corr(g, fa, fb):
    pa = settle(g, fa)[0]; pb = settle(g, fb)[0]
    pab = settle(g, lambda i, j: 1 if fa(i, j) > 1e-9 and fb(i, j) > 1e-9 else -1)[0]
    den = math.sqrt(max(pa*(1-pa)*pb*(1-pb), 1e-12))
    return (pab - pa*pb) / den

def run(data, a_out):
    a_probs = {m["match"]: m["probs"] for m in (a_out or [])}
    out = []
    for m in data["matches"]:
        w = m["winline"]; notes = []
        ref = list(m.get("ref_x12") or [])
        alts = [a for a in m.get("alts", []) if a and all(a)]
        if not ref:
            ref = alts[0] if alts else None; notes.append("odds.ru не прочитан, ориентир 1X2 из ESPN")
        if not ref or not w.get("x12"):
            out.append(dict(match=m["match"], error="нет 1X2 Winline или ориентира")); continue
        for i in range(3):
            others = [w["x12"][i]] + [a[i] for a in alts]
            if ref[i] > 1.08 * max(others):
                notes.append(f"выброс {['П1','Х','П2'][i]} {ref[i]} -> {max(others)}"); ref[i] = max(others)
        s = sum(1/x for x in ref); px = [(1/x)/s for x in ref]; ref_margin = s - 1
        low = ref_margin < 0.005 and not m.get("pinnacle")
        (lh, la, rho), g, resid, ntot = fit(px, m.get("ref_totals", []))
        model_low = low or resid > 0.02 or ntot == 0
        if ntot == 0: notes.append("нет ориентира по тоталу: модель только по 1X2")
        mk = []  # (key, name, k, p_win, p_push, kind, f)
        names = ["П1", "Х", "П2"]
        fx = [lambda i, j: i - j, lambda i, j: 1 if i == j else -1, lambda i, j: j - i]
        for i in range(3): mk.append((f"x12:{names[i]}", names[i], w["x12"][i], px[i], 0.0, "рынок", fx[i]))
        if w.get("dc"):
            dcp = [px[0]+px[1], px[0]+px[2], px[1]+px[2]]
            dcf = [lambda i, j: 1 if i >= j else -1, lambda i, j: 1 if i != j else -1, lambda i, j: 1 if j >= i else -1]
            for i, nm in enumerate(["1X", "12", "X2"]): mk.append((f"dc:{nm}", nm, w["dc"][i], dcp[i], 0.0, "рынок", dcf[i]))
        def add_line(key, name, k, f):
            wp, pp = settle(g, f); mk.append((key, name, k, wp, pp, "модель", f))
        for side, f0, lab in (("over", f_over, "ТБ"), ("under", f_under, "ТМ")):
            for L, k in (w.get("total", {}).get(side) or {}).items():
                L = float(L); add_line(f"total:{side}:{L}", f"{lab} {L}", k, (lambda L, f0: lambda i, j: f0(i, j, L))(L, f0))
        for who, lab in (("home", "Ф1"), ("away", "Ф2")):
            for h, k in (w.get("ah", {}).get(who) or {}).items():
                hv = float(h)
                f = (lambda hv: lambda i, j: (i - j) + hv)(hv) if who == "home" else (lambda hv: lambda i, j: (j - i) + hv)(hv)
                add_line(f"ah:{who}:{hv}", f"{lab} ({hv:+.1f})", k, f)
        if w.get("btts"):
            add_line("btts:yes", "Обе забьют да", w["btts"][0], lambda i, j: 1 if i > 0 and j > 0 else -1)
            add_line("btts:no", "Обе забьют нет", w["btts"][1], lambda i, j: -1 if i > 0 and j > 0 else 1)
        for team, lab in (("home_total", "ИТ1"), ("away_total", "ИТ2")):
            for side in ("over", "under"):
                for L, k in ((w.get(team) or {}).get(side) or {}).items():
                    L = float(L)
                    if team == "home_total": f = (lambda L, s: lambda i, j: (i - L) if s == "over" else (L - i))(L, side)
                    else: f = (lambda L, s: lambda i, j: (j - L) if s == "over" else (L - j))(L, side)
                    add_line(f"{team}:{side}:{L}", f"{lab} {'Б' if side=='over' else 'М'} {L}", k, f)
        ap = a_probs.get(m["match"])
        rows, probs = [], {}
        for key, name, k, wp, pp, kind, f in mk:
            ev = wp * k + pp - 1
            fair = (1 - pp) / wp if wp > 0 else None  # коэф., при котором EV = 0
            probs[key] = round(wp, 5)
            thr = (THR_DIRECT + (0.02 if low else 0)) if kind == "рынок" else (THR_MODEL + (0.02 if model_low else 0))
            paper_thr = 0.01 if kind == "рынок" else 0.03
            take_from = round((1 + thr - pp) / wp, 2) if wp > 0 else None
            drift = None
            if ap and key in ap and ap[key] > 0: drift = round(ap[key] / wp - 1, 4) if wp > 0 else None
            test_thr = (thr - (0.01 if kind == "рынок" else 0.02)) if TEST_TIER else thr  # тест: +2% рынок, +4% модель
            st = "СТАВКА" if ev >= thr else ("ТЕСТ" if ev >= test_thr else ("бумажная" if ev >= paper_thr else "нет"))
            if st != "нет":
                if not (MIN_ODDS <= k <= MAX_ODDS): st = f"нет: коэф. вне {MIN_ODDS}–{MAX_ODDS}"
                elif drift is None: st = "бумажная (дрейф не проверен: нет снимка А)"
                elif drift >= DRIFT: st = f"нет: рынок уводит исход (справедливый коэф. А→Б {drift*100:+.1f}%)"
            rows.append(dict(key=key, market=name, kind=kind, winline=k, p_win=round(wp, 4), p_push=round(pp, 4),
                             fair=round(fair, 3) if fair else None, ev=round(ev, 4), thr=thr, take_from=take_from,
                             drift_ab=drift, status=st, _f=f))
        rows.sort(key=lambda r: -r["ev"])
        picks = []
        for r in rows:
            if not (r["status"].startswith("СТАВКА") or r["status"].startswith("ТЕСТ")) or len(picks) >= MAX_PER_MATCH: continue
            cs = [corr(g, r["_f"], p["_f"]) for p in picks]
            if any(c >= CORR_MAX for c in cs):
                r["status"] = f"нет: та же идея, что {picks[0]['market']} (корр. {max(cs):.2f})"; continue
            if cs: r["corr_with_first"] = round(cs[0], 2)
            picks.append(r)
        for r in rows:
            if r["status"] in ("СТАВКА", "ТЕСТ") and r not in picks: r["status"] = "нет: лимит 2 ставки на матч"
        papers = [r for r in rows if r["status"].startswith("бумажная")]
        for r in rows: r.pop("_f", None)
        out.append(dict(match=m["match"], league=m.get("league"), notes=notes, ref_used=ref, ref_margin=round(ref_margin, 4),
                        winline_margin=round(sum(1/x for x in w["x12"]) - 1, 4), low_conf=low, model_low=model_low,
                        lam=[round(lh, 3), round(la, 3)], rho=round(rho, 3), fit_resid_x12=round(resid, 4), n_totals=ntot,
                        picks=[r["key"] for r in picks], best_paper=papers[0]["key"] if papers else None,
                        rows=rows, probs=probs))
    return out

if __name__ == "__main__":
    data = json.load(open(sys.argv[1]))
    a_out = json.load(open(sys.argv[2])) if len(sys.argv) > 2 else None
    out = run(data, a_out)
    for o in out:
        if o.get("error"): print(f"\n{o['match']}: ОШИБКА {o['error']}"); continue
        print(f"\n{o['match']}  λ {o['lam'][0]}–{o['lam'][1]} ρ {o['rho']}  подгонка 1X2 ±{o['fit_resid_x12']*100:.1f} п.п., тоталов {o['n_totals']}  "
              f"маржа ориентира {o['ref_margin']*100:.1f}%, Winline {o['winline_margin']*100:.1f}%" + (f"  [{'; '.join(o['notes'])}]" if o['notes'] else ""))
        for r in o["rows"][:8]:
            print(f"  {r['market']:18} {r['kind']:6} Winline {r['winline']:5.2f} справ. {r['fair'] or 0:5.2f} EV {r['ev']*100:+5.1f}% "
                  f"порог {r['thr']*100:.0f}% брать от {r['take_from']}" + (f" дрейф {r['drift_ab']*100:+.1f}%" if r['drift_ab'] is not None else "") + f"  {r['status']}")
        print("  ВЫБОР:", ", ".join(o["picks"]) or "нет", "| лучшая бумажная:", o["best_paper"] or "нет")
    json.dump(out, open(sys.argv[1].replace(".json", "_out.json"), "w"), ensure_ascii=False, indent=1)
