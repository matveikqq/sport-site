"""НБА (баскетбол): разбор основных рынков Winline (с ОТ) и оценка по ориентиру DraftKings (ESPN).

Рынки:
  - Исход 12 (с ОТ): ml:ot:П1, ml:ot:П2 (группа main) — прямая вероятность без маржи из DraftKings.
  - Фора (с ОТ): hcp:ot:home:<L>, hcp:ot:away:<L> (группа line) — прямая на линии DraftKings и нормальная
    модель (sigma=12.0) в пределах +-3 очка от основной линии.
  - Тотал (с ОТ): tot:ot:all:o:<L>, tot:ot:all:u:<L> (группа line) — прямая на линии DraftKings и нормальная
    модель (sigma=17.5) в пределах +-3 очка от основной линии.
"""
import math, re

SIGMA_SPREAD = 12.0   # стандартное отклонение разницы очков в НБА
SIGMA_TOTAL = 17.5    # стандартное отклонение суммарного тотала в НБА
MAX_LINE_SHIFT = 3.0  # дальше +-3 очка от основной линии DraftKings не экстраполируем

_NUM_RE = re.compile(r"^\d+\.\d{1,2}$")
_TOT_RE = re.compile(r"^([бмБМ])\s+(\d+(?:\.\d+)?)$")
_HCP_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)$")

def _odds(s):
    s = (s or "").strip()
    if not _NUM_RE.match(s): return None
    v = float(s)
    return v if v > 1.0 else None

def _norm_sign(s):
    return (s or "").strip().replace("\u2212", "-").replace("–", "-")

def _cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))

def _inv_cdf(p):
    """Обратная функция стандартного нормального распределения (бинарный поиск, точность 1e-7)."""
    p = min(max(p, 1e-6), 1.0 - 1e-6)
    lo, hi = -6.0, 6.0
    for _ in range(50):
        mid = 0.5 * (lo + hi)
        if _cdf(mid) < p: lo = mid
        else: hi = mid
    return 0.5 * (lo + hi)

def _no_vig(a, b):
    """Честные вероятности двух исходов без комиссии букмекера."""
    if not a or not b or a <= 1.0 or b <= 1.0: return None
    ia, ib = 1.0 / a, 1.0 / b
    s = ia + ib
    return ia / s, ib / s

def _line_probs(mu, sigma, line, is_over):
    """(p_win, p_push) для целочисленного результата ~ N(mu, sigma^2) относительно порога line.
    Для целых линий (напр. 215.0) учитываем возврат по интервалу [L-0.5, L+0.5]."""
    if abs(line - round(line)) < 1e-9:
        lo = _cdf((line - 0.5 - mu) / sigma)
        hi = _cdf((line + 0.5 - mu) / sigma)
        pp = max(0.0, hi - lo)
        pw = max(0.0, 1.0 - hi) if is_over else max(0.0, lo)
        return pw, pp
    p_le = _cdf((line - mu) / sigma)
    return (max(0.0, 1.0 - p_le), 0.0) if is_over else (max(0.0, p_le), 0.0)

def _mu_from_line(line, p_over, sigma):
    """Среднее mu, при котором P(X > line) = p_over (для полуцелой или целой линии)."""
    # Для целой линии p_over = P(X > line | X != line) ≈ P(X > line), сдвиг по 0.5 минимален
    return line - sigma * _inv_cdf(1.0 - p_over)

def _fmt_hcp(v):
    s = f"{v:g}"
    return f"+{s}" if v > 0 else s

def parse_nba(raw, home="", away=""):
    """Парсит текст страницы НБА Winline (часть после «Все») в список рынков с функциями расчета fn(s).
    s = (home_score, away_score, 0, 0) — итоговый счет с учетом овертайма."""
    lines = [x.strip() for x in (raw or "").split("\n") if x.strip()]
    out, seen = [], set()
    h_name, a_name = (home or "").strip(), (away or "").strip()

    def add(key, label, grp, odds, fn):
        if key in seen or odds is None: return
        seen.add(key)
        out.append(dict(key=key, label=label, grp=grp, odds=odds, fn=fn))

    n = len(lines)
    i = 0
    while i < n:
        ln = lines[i]
        # 1. Исход 12 (с ОТ)
        if ln == "Исход 12" and i + 1 < n and lines[i + 1] == "с ОТ":
            j = i + 2
            while j + 1 < n and lines[j] in ("П1", "П2"):
                lab = lines[j]; od = _odds(lines[j + 1])
                if lab == "П1":
                    add("ml:ot:П1", "П1 (с ОТ)", "main", od, lambda s: s[0] - s[1])
                else:
                    add("ml:ot:П2", "П2 (с ОТ)", "main", od, lambda s: s[1] - s[0])
                j += 2
            i = j
            continue

        # 2. Тотал (с ОТ)
        if ln == "Тотал (с ОТ)":
            j = i + 1
            while j < n:
                cur = lines[j]
                if cur in ("Больше", "Меньше"):
                    j += 1; continue
                m = _TOT_RE.match(cur)
                if m and j + 1 < n:
                    od = _odds(lines[j + 1])
                    ou = "o" if m.group(1).lower() == "б" else "u"
                    L = float(m.group(2))
                    if ou == "o":
                        add(f"tot:ot:all:o:{L:g}", f"ТБ {L:g} (с ОТ)", "line", od, lambda s, L=L: (s[0] + s[1]) - L)
                    else:
                        add(f"tot:ot:all:u:{L:g}", f"ТМ {L:g} (с ОТ)", "line", od, lambda s, L=L: L - (s[0] + s[1]))
                    j += 2
                    continue
                break
            i = j
            continue

        # 3. Фора (с ОТ)
        if ln == "Фора (с ОТ)":
            j = i + 1
            side = None
            while j < n:
                cur = lines[j]
                if h_name and cur == h_name:
                    side = "home"; j += 1; continue
                if a_name and cur == a_name:
                    side = "away"; j += 1; continue
                m = _HCP_RE.match(_norm_sign(cur))
                if m and side and j + 1 < n:
                    od = _odds(lines[j + 1])
                    if od is not None:
                        L = float(m.group(1))
                        if side == "home":
                            add(f"hcp:ot:home:{L:g}", f"Ф1 ({_fmt_hcp(L)}) с ОТ", "line", od, lambda s, L=L: (s[0] - s[1]) + L)
                        else:
                            add(f"hcp:ot:away:{L:g}", f"Ф2 ({_fmt_hcp(L)}) с ОТ", "line", od, lambda s, L=L: (s[1] - s[0]) + L)
                        j += 2
                        continue
                # Если встретили название команды при пустых home/away, пробуем определить по порядку
                if not h_name and not a_name and j + 2 < n and _HCP_RE.match(_norm_sign(lines[j + 1])) and _odds(lines[j + 2]):
                    side = "home" if side != "home" else "away"
                    j += 1; continue
                break
            i = j
            continue

        i += 1
    return out

def evaluate_nba(match, wl, esp, cfg):
    """Оценка рынков НБА по ориентиру DraftKings (ESPN). Формат ответа совместим с evaluate()."""
    ms = parse_nba(wl.get("raw", ""), wl.get("home") or "", wl.get("away") or "")
    by_key = {m["key"]: m["odds"] for m in ms}
    dk = (esp or {}).get("dk") or (esp or {}).get("alt") or {}
    ref_provider = (esp or {}).get("provider") or ("DraftKings" if (esp or {}).get("dk") else None)

    # 1. Главная линия (П1 / П2 с ОТ)
    ml_dk = dk.get("ml") if dk.get("ml") and all(dk["ml"]) else None
    ml_wl = [by_key.get("ml:ot:П1"), by_key.get("ml:ot:П2")]
    if ml_dk:
        ref_kind = "внешний"
        p_home, p_away = _no_vig(ml_dk[0], ml_dk[1])
    elif all(ml_wl):
        ref_kind = "внутренний"
        p_home, p_away = _no_vig(ml_wl[0], ml_wl[1])
    else:
        return {"error": "нет исхода 12 (с ОТ) ни у ESPN, ни у Winline", "match": match, "n_markets": len(ms)}

    # 2. Фора (spread): на ESPN spread = фора хозяев (например -3.5 значит хозяева фавориты на 3.5)
    sp = dk.get("spread") or {}
    sp_line = sp.get("line")
    sp_p_home = None
    mu_diff = None   # ожидаемая разница (home - away)
    if sp_line is not None and sp.get("home") and sp.get("away"):
        nv = _no_vig(sp["home"], sp["away"])
        if nv:
            sp_p_home = nv[0]
            # P((home - away) + sp_line > 0) = P((home - away) > -sp_line) = sp_p_home
            mu_diff = _mu_from_line(-sp_line, sp_p_home, SIGMA_SPREAD)

    # 3. Тотал (over/under)
    tot = dk.get("total") or {}
    tot_line = tot.get("line")
    tot_p_over = None
    mu_tot = None
    if tot_line is not None and tot.get("over") and tot.get("under"):
        nv = _no_vig(tot["over"], tot["under"])
        if nv:
            tot_p_over = nv[0]
            mu_tot = _mu_from_line(tot_line, tot_p_over, SIGMA_TOTAL)

    rows = []
    for m in ms:
        k = m["key"]
        pw = pp = None
        if k == "ml:ot:П1":
            pw, pp = p_home, 0.0
        elif k == "ml:ot:П2":
            pw, pp = p_away, 0.0
        elif k.startswith("hcp:ot:") and mu_diff is not None:
            parts = k.split(":")
            side, L = parts[2], float(parts[3])
            h_line = L if side == "home" else -L
            if abs(h_line - sp_line) < 1e-9:
                p_cond = sp_p_home if side == "home" else (1.0 - sp_p_home)
                if abs(h_line - round(h_line)) < 1e-9:
                    _, pp = _line_probs(mu_diff, SIGMA_SPREAD, -h_line, is_over=(side == "home"))
                    pw = (1.0 - pp) * p_cond
                else:
                    pw, pp = p_cond, 0.0
            elif abs(h_line - sp_line) <= MAX_LINE_SHIFT + 1e-9:
                # (home - away) > -h_line для home; (home - away) < -h_line для away
                pw, pp = _line_probs(mu_diff, SIGMA_SPREAD, -h_line, is_over=(side == "home"))
        elif k.startswith("tot:ot:all:") and mu_tot is not None:
            parts = k.split(":")
            ou, L = parts[3], float(parts[4])
            if abs(L - tot_line) < 1e-9:
                p_cond = tot_p_over if ou == "o" else (1.0 - tot_p_over)
                if abs(L - round(L)) < 1e-9:
                    _, pp = _line_probs(mu_tot, SIGMA_TOTAL, L, is_over=(ou == "o"))
                    pw = (1.0 - pp) * p_cond
                else:
                    pw, pp = p_cond, 0.0
            elif abs(L - tot_line) <= MAX_LINE_SHIFT + 1e-9:
                pw, pp = _line_probs(mu_tot, SIGMA_TOTAL, L, is_over=(ou == "o"))
        if pw is None or pw <= 1e-6: continue
        ev = pw * m["odds"] + pp - 1.0
        rows.append(dict(key=k, label=m["label"], grp=m["grp"], odds=m["odds"], p=round(pw, 5), push=round(pp, 5),
                         fair=round((1.0 - pp) / pw, 3), ev=round(ev, 4), _fn=m["fn"]))

    rows.sort(key=lambda r: -r["ev"])
    wl_margin = round(1.0 / ml_wl[0] + 1.0 / ml_wl[1] - 1.0, 4) if all(ml_wl) else None
    return dict(match=match, sport="nba", ref_kind=ref_kind, ref_provider=ref_provider, px=[round(p_home, 4), 0.0, round(p_away, 4)],
                lam=[0.0, 0.0], rho=0.0, resid=0.0, n_tot=1 if tot_line is not None else 0,
                model_low=(mu_diff is None and mu_tot is None), steam=None,
                wl_margin=wl_margin, rows=rows, J=[], n_markets=len(ms))
