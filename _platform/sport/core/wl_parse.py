"""Разбор сырого текста страницы матча Winline (raw из winline_raw.js) в список рынков.

Каждый рынок: key (уникальный), label (по-русски), odds, grp, fn.
fn(s) -> v, где s = (h1, a1, h2, a2) голы хозяев/гостей в 1 и 2 тайме (основное время):
  v > 0 выигрыш, v == 0 возврат, v < 0 проигрыш.
grp: main (1X2 и двойной шанс матча), line (тоталы, форы, обе забьют, инд. тоталы матча),
     half (рынки таймов), exotic (точный счет, комбо, тайм/матч, диапазоны, чет/нечет, гандикап, разница).
Четвертные линии (x.25, x.75) пропускаются. Первый/последний гол пропускаются (нужен порядок голов).
"""
import re

NUM = re.compile(r"^[−+-]?\d+(\.\d+)?$")
def isnum(x): return bool(NUM.match(x.strip()))
def fnum(x): return float(x.strip().replace("−", "-"))

EXACT = ["Исход 1X2", "Двойной шанс", "Тотал (осн.время)", "1 тайм тотал", "2 тайм тотал", "Какая команда забьет (осн.время)",
         "Следующий гол", "1-й гол (осн.время)", "1-й гол, 1 тайм", "Первый гол", "Последний гол", "Точное кол-во голов (осн.время)",
         "Кол-во голов (осн.время)", "Чет/Нечет", "Обе забьют", "Самый результативный тайм", "В каком тайме забьет больше",
         "Исход и тотал (осн.время)", "Исход и обе забьют (осн.время)", "Двойной шанс и тотал (осн.время)", "Обе забьют и тотал (осн.время)",
         "1 тайм/Матч (осн.время)", "1 тайм/2 тайм обе забьют", "1 тайм исход и тотал", "2 тайм исход и тотал",
         "1 тайм исход и обе забьют", "2 тайм исход и обе забьют", "Фора (осн.время)", "1 тайм фора", "2 тайм фора",
         "Европейский гандикап (осн.время)", "1 тайм европейский гандикап", "2 тайм европейский гандикап",
         "Победа с разницей (осн.время)", "Точный счет (осн.время)", "1 тайм точный счет", "2 тайм точный счет"]
GROUPS = {"Исход", "Тотал", "Комбо", "Фора", "Счет", "Угловые", "Карточки", "Статистика", "Голы", "Тайм", "Все"}
IGNORE_PREFIX = ("Угловые", "Желт", "Карточ", "Удар", "Офсайд", "Фол", "Пенальти", "Удален", "Исход 1X2 (", "Выиграет остаток",
                 "Любая команда", "Минута", "Интервал", "Гол в ", "Победа в ", "Сухая", "Забьет в обоих", "Победа хотя", "Тотал (")
PERIODS = {"осн.время": "ft", "1 тайм": "1h", "2 тайм": "2h"}
PER_RU = {"ft": "", "1h": "1т ", "2h": "2т "}
LABELS = {"П1", "X", "П2", "1X", "12", "X2", "Больше", "Меньше", "Да", "Нет", "Чет", "Нечет", "Обе", "Никто", "Равны", "Ничья",
          "Забьет только", "Другой"} | set(PERIODS)

def per(s, p):
    h1, a1, h2, a2 = s
    return (h1 + h2, a1 + a2) if p == "ft" else ((h1, a1) if p == "1h" else (h2, a2))

def quarter(L): return abs((L * 4) % 2 - 1) < 1e-9

def blocks(raw, home, away):
    team_hdr = {f"Чет/Нечет {home}": ("Чет/Нечет", "home"), f"Чет/Нечет {away}": ("Чет/Нечет", "away"),
                f"Тотал (осн.время) {home}": ("ИТ", "home", "ft"), f"Тотал (осн.время) {away}": ("ИТ", "away", "ft"),
                f"1 тайм тотал {home}": ("ИТ", "home", "1h"), f"1 тайм тотал {away}": ("ИТ", "away", "1h"),
                f"2 тайм тотал {home}": ("ИТ", "home", "2h"), f"2 тайм тотал {away}": ("ИТ", "away", "2h")}
    lines = [x.strip() for x in raw.split("\n") if x.strip()]
    out, cur = [], None
    for i, x in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        hdr = None
        if x in team_hdr: hdr = team_hdr[x]
        elif x in EXACT: hdr = (x,)
        elif x in GROUPS and not isnum(nxt) and nxt not in ("1", "2"): hdr = ("GROUP",)
        elif x.startswith(IGNORE_PREFIX) and x not in team_hdr: hdr = ("IGNORE",)
        elif (not isnum(x) and len(x) >= 10 and x not in (home, away) and x not in LABELS
              and not x.startswith(("Гандикап", "Больше ", "Меньше ")) and not re.match(r"^[бм] \d", x)
              and not re.match(r"^(П1|X|П2|Н|1X|12|X2|Да|Нет)/", x) and not re.match(r"^\d+:\d+", x)):
            hdr = ("IGNORE",)  # неизвестный рынок: пропускаем целиком
        if hdr:
            cur = [hdr, []]; out.append(cur)
        elif cur: cur[1].append(x)
    return out

def parse(raw, home, away):
    M = []
    def add(key, label, odds, grp, fn):
        if odds is None or odds <= 1.0: return
        M.append(dict(key=key, label=label, odds=round(odds, 3), grp=grp, fn=fn))
    team_of = lambda x: "home" if x == home else ("away" if x == away else ("draw" if x == "Ничья" else None))
    res = {"home": lambda h, a: h - a, "draw": lambda h, a: 1 if h == a else -1, "away": lambda h, a: a - h}
    RES_RU = {"home": "П1", "draw": "X", "away": "П2"}
    seen_ranges = 0
    for hdr, L in blocks(raw, home, away):
        name = hdr[0]
        try:
            if name in ("Исход 1X2", "Двойной шанс", "Чет/Нечет", "Обе забьют"):
                p = "ft"; i = 0
                side = hdr[1] if len(hdr) > 1 else None
                while i < len(L):
                    if L[i] in PERIODS: p = PERIODS[L[i]]; i += 1; continue
                    if re.match(r"^\d+-\d+ мин", L[i]) or L[i] in (home, away): p = None; i += 1; continue  # интервалы минут и т. п.
                    lab, k = L[i], (fnum(L[i + 1]) if i + 1 < len(L) and isnum(L[i + 1]) else None); i += 2
                    if k is None or p is None: continue
                    g = "main" if (p == "ft" and name in ("Исход 1X2", "Двойной шанс")) else ("line" if p == "ft" and name == "Обе забьют" else ("half" if p != "ft" else "exotic"))
                    if name == "Исход 1X2":
                        f = {"П1": lambda h, a: 1 if h > a else -1, "X": lambda h, a: 1 if h == a else -1, "П2": lambda h, a: 1 if a > h else -1}.get(lab)
                        if f: add(f"x12:{p}:{lab}", f"{PER_RU[p]}{lab}", k, g, (lambda f, p: lambda s: f(*per(s, p)))(f, p))
                    elif name == "Двойной шанс":
                        f = {"1X": lambda h, a: 1 if h >= a else -1, "12": lambda h, a: 1 if h != a else -1, "X2": lambda h, a: 1 if a >= h else -1}.get(lab)
                        if f: add(f"dc:{p}:{lab}", f"{PER_RU[p]}{lab}", k, g, (lambda f, p: lambda s: f(*per(s, p)))(f, p))
                    elif name == "Обе забьют":
                        if lab in ("Да", "Нет"):
                            yes = lab == "Да"
                            add(f"btts:{p}:{lab}", f"{PER_RU[p]}Обе забьют {lab.lower()}", k, g,
                                (lambda yes, p: lambda s: (1 if (min(per(s, p)) > 0) == yes else -1))(yes, p))
                    else:  # Чет/Нечет
                        if lab in ("Чет", "Нечет"):
                            ev = lab == "Чет"
                            who = {"home": 0, "away": 1}.get(side)
                            def f_oe(s, ev=ev, p=p, who=who):
                                h, a = per(s, p); n = (h + a) if who is None else (h, a)[who]
                                return 1 if (n % 2 == 0) == ev else -1
                            tl = "" if side is None else (" " + (home if side == "home" else away))
                            add(f"oe:{p}:{side or 'all'}:{lab}", f"{PER_RU[p]}{lab}{tl}", k, "exotic", f_oe)
                continue
            if name in ("Тотал (осн.время)", "1 тайм тотал", "2 тайм тотал", "ИТ"):
                if name == "ИТ": side, p = hdr[1], hdr[2]
                else: side, p = None, {"Тотал (осн.время)": "ft", "1 тайм тотал": "1h", "2 тайм тотал": "2h"}[name]
                for i in range(len(L) - 1):
                    m = re.match(r"^([бм]) (\d+(?:\.\d+)?)$", L[i])
                    if not m or not isnum(L[i + 1]): continue
                    over = m.group(1) == "б"; Ln = float(m.group(2))
                    if quarter(Ln): continue
                    who = {"home": 0, "away": 1}.get(side)
                    def f_t(s, over=over, Ln=Ln, p=p, who=who):
                        h, a = per(s, p); n = (h + a) if who is None else (h, a)[who]
                        return (n - Ln) if over else (Ln - n)
                    lab = ("ТБ" if over else "ТМ") if side is None else (("ИТ1" if side == "home" else "ИТ2") + (" Б" if over else " М"))
                    g = "half" if p != "ft" else "line"
                    add(f"tot:{p}:{side or 'all'}:{'o' if over else 'u'}:{Ln}", f"{PER_RU[p]}{lab} {Ln}", fnum(L[i + 1]), g, f_t)
                continue
            if name == "Какая команда забьет (осн.время)":
                lab = None; i = 0
                while i < len(L) - 1:
                    t = L[i]
                    if t == "Забьет только": i += 1; continue
                    if t in ("1", "2", "Обе", "Никто") and isnum(L[i + 1]):
                        k = fnum(L[i + 1])
                        f = {"1": lambda h, a: 1 if h > 0 and a == 0 else -1, "2": lambda h, a: 1 if a > 0 and h == 0 else -1,
                             "Обе": lambda h, a: 1 if h > 0 and a > 0 else -1, "Никто": lambda h, a: 1 if h == 0 and a == 0 else -1}[t]
                        nm = {"1": "Забьет только " + home, "2": "Забьет только " + away, "Обе": "Забьют обе", "Никто": "Никто не забьет"}[t]
                        add(f"whoscores:{t}", nm, k, "exotic", (lambda f: lambda s: f(*per(s, "ft")))(f)); i += 2
                    else: i += 1
                continue
            if name == "Точное кол-во голов (осн.время)":
                for i in range(0, len(L) - 1, 2):
                    if not isnum(L[i + 1]) or not re.match(r"^\d+\+?$", L[i]): continue
                    lab, k = L[i], fnum(L[i + 1])
                    if lab.endswith("+"): n0 = int(lab[:-1]); f = (lambda n0: lambda s: 1 if sum(per(s, "ft")) >= n0 else -1)(n0)
                    else: n0 = int(lab); f = (lambda n0: lambda s: 1 if sum(per(s, "ft")) == n0 else -1)(n0)
                    add(f"ngoals:{lab}", f"Голов ровно {lab}" if not lab.endswith("+") else f"Голов {lab}", k, "exotic", f)
                continue
            if name == "Кол-во голов (осн.время)":
                seen_ranges += 1
                for i in range(0, len(L) - 1, 2):
                    if L[i] in (home, away): break  # дальше голы отдельной команды
                    if not isnum(L[i + 1]): continue
                    lab, k = L[i], fnum(L[i + 1])
                    if re.match(r"^\d+\+$", lab): lo, hi = int(lab[:-1]), 99
                    elif re.match(r"^\d+-\d+$", lab): lo, hi = map(int, lab.split("-"))
                    else: continue
                    add(f"nrange:{lo}-{hi}", f"Голов {lab}", k, "exotic", (lambda lo, hi: lambda s: 1 if lo <= sum(per(s, "ft")) <= hi else -1)(lo, hi))
                continue
            if name == "Самый результативный тайм":
                for i in range(0, len(L) - 1, 2):
                    lab, k = L[i], fnum(L[i + 1])
                    f = {"1": lambda s: 1 if s[0] + s[1] > s[2] + s[3] else -1, "2": lambda s: 1 if s[2] + s[3] > s[0] + s[1] else -1,
                         "Равны": lambda s: 1 if s[0] + s[1] == s[2] + s[3] else -1}.get(lab)
                    if f: add(f"bighalf:{lab}", f"Результативнее тайм: {lab}", k, "exotic", f)
                continue
            if name == "В каком тайме забьет больше":
                side = None; i = 0
                while i < len(L):
                    if L[i] in (home, away): side = 0 if L[i] == home else 1; i += 1; continue
                    if side is not None and L[i] in ("1", "2", "Равны") and i + 1 < len(L) and isnum(L[i + 1]):
                        lab, k = L[i], fnum(L[i + 1])
                        def f_bh(s, lab=lab, w=side):
                            x1, x2 = (s[0], s[2]) if w == 0 else (s[1], s[3])
                            return 1 if ((lab == "1" and x1 > x2) or (lab == "2" and x2 > x1) or (lab == "Равны" and x1 == x2)) else -1
                        add(f"teamhalf:{side}:{lab}", f"{home if side == 0 else away}: больше забьет в тайме {lab}", k, "exotic", f_bh); i += 2
                    else: i += 1
                continue
            if name in ("Исход и тотал (осн.время)", "1 тайм исход и тотал", "2 тайм исход и тотал"):
                p = {"Исход и тотал (осн.время)": "ft", "1 тайм исход и тотал": "1h", "2 тайм исход и тотал": "2h"}[name]
                r = None
                for i in range(len(L)):
                    if team_of(L[i]): r = team_of(L[i]); continue
                    m = re.match(r"^([бм]) (\d+(?:\.\d+)?)$", L[i])
                    if r and m and i + 1 < len(L) and isnum(L[i + 1]):
                        over = m.group(1) == "б"; Ln = float(m.group(2))
                        def f_rt(s, r=r, over=over, Ln=Ln, p=p):
                            h, a = per(s, p); n = h + a
                            return 1 if res[r](h, a) > 0 and ((n > Ln) if over else (n < Ln)) else -1
                        add(f"rt:{p}:{r}:{'o' if over else 'u'}:{Ln}", f"{PER_RU[p]}{RES_RU[r]} и {'ТБ' if over else 'ТМ'} {Ln}", fnum(L[i + 1]),
                            "exotic" if p == "ft" else "half", f_rt)
                continue
            if name in ("Исход и обе забьют (осн.время)", "1 тайм исход и обе забьют", "2 тайм исход и обе забьют"):
                p = {"Исход и обе забьют (осн.время)": "ft", "1 тайм исход и обе забьют": "1h", "2 тайм исход и обе забьют": "2h"}[name]
                for i in range(len(L) - 1):
                    m = re.match(r"^(П1|X|П2)/(Да|Нет)$", L[i])
                    if m and isnum(L[i + 1]):
                        r = {"П1": "home", "X": "draw", "П2": "away"}[m.group(1)]; yes = m.group(2) == "Да"
                        def f_rb(s, r=r, yes=yes, p=p):
                            h, a = per(s, p)
                            return 1 if res[r](h, a) > 0 and ((h > 0 and a > 0) == yes) else -1
                        add(f"rb:{p}:{r}:{m.group(2)}", f"{PER_RU[p]}{m.group(1)} и обе забьют {m.group(2).lower()}", fnum(L[i + 1]),
                            "exotic" if p == "ft" else "half", f_rb)
                continue
            if name == "Двойной шанс и тотал (осн.время)":
                dc = None
                for i in range(len(L)):
                    if L[i] in ("1X", "12", "X2") and i + 1 < len(L) and re.match(r"^[бм] \d", L[i + 1]): dc = L[i]; continue
                    m = re.match(r"^([бм]) (\d+(?:\.\d+)?)$", L[i])
                    if dc and m and i + 1 < len(L) and isnum(L[i + 1]):
                        over = m.group(1) == "б"; Ln = float(m.group(2))
                        def f_dt(s, dc=dc, over=over, Ln=Ln):
                            h, a = per(s, "ft"); n = h + a
                            okdc = (h >= a) if dc == "1X" else ((h != a) if dc == "12" else (a >= h))
                            return 1 if okdc and ((n > Ln) if over else (n < Ln)) else -1
                        add(f"dct:{dc}:{'o' if over else 'u'}:{Ln}", f"{dc} и {'ТБ' if over else 'ТМ'} {Ln}", fnum(L[i + 1]), "exotic", f_dt)
                continue
            if name == "Обе забьют и тотал (осн.время)":
                ov = None; Ln = None
                for i in range(len(L) - 1):
                    m = re.match(r"^(Больше|Меньше) (\d+(?:\.\d+)?)$", L[i])
                    if m: ov = m.group(1) == "Больше"; Ln = float(m.group(2)); continue
                    if ov is not None and L[i] in ("Да", "Нет") and isnum(L[i + 1]):
                        yes = L[i] == "Да"
                        def f_bt(s, yes=yes, ov=ov, Ln=Ln):
                            h, a = per(s, "ft"); n = h + a
                            return 1 if ((h > 0 and a > 0) == yes) and ((n > Ln) if ov else (n < Ln)) else -1
                        add(f"bt:{L[i]}:{'o' if ov else 'u'}:{Ln}", f"Обе забьют {L[i].lower()} и {'ТБ' if ov else 'ТМ'} {Ln}", fnum(L[i + 1]), "exotic", f_bt)
                continue
            if name == "1 тайм/Матч (осн.время)":
                code = {"П1": "home", "Н": "draw", "П2": "away"}
                for i in range(len(L) - 1):
                    m = re.match(r"^(П1|Н|П2)/(П1|Н|П2)$", L[i])
                    if m and isnum(L[i + 1]):
                        r1, r2 = code[m.group(1)], code[m.group(2)]
                        add(f"htft:{m.group(1)}/{m.group(2)}", f"Тайм/матч {m.group(1)}/{m.group(2)}", fnum(L[i + 1]), "exotic",
                            (lambda r1, r2: lambda s: 1 if res[r1](*per(s, "1h")) > 0 and res[r2](*per(s, "ft")) > 0 else -1)(r1, r2))
                continue
            if name == "1 тайм/2 тайм обе забьют":
                for i in range(len(L) - 1):
                    m = re.match(r"^(Да|Нет)/(Да|Нет)$", L[i])
                    if m and isnum(L[i + 1]):
                        y1, y2 = m.group(1) == "Да", m.group(2) == "Да"
                        add(f"btth:{m.group(1)}/{m.group(2)}", f"Обе забьют в 1т/2т {m.group(1)}/{m.group(2)}", fnum(L[i + 1]), "exotic",
                            (lambda y1, y2: lambda s: 1 if ((s[0] > 0 and s[1] > 0) == y1) and ((s[2] > 0 and s[3] > 0) == y2) else -1)(y1, y2))
                continue
            if name in ("Фора (осн.время)", "1 тайм фора", "2 тайм фора"):
                p = {"Фора (осн.время)": "ft", "1 тайм фора": "1h", "2 тайм фора": "2h"}[name]
                side = None; i = 0
                while i < len(L):
                    if L[i] in (home, away): side = "home" if L[i] == home else "away"; i += 1; continue
                    if side and i + 1 < len(L) and isnum(L[i]) and isnum(L[i + 1]) and ("." in L[i]):
                        hv, k = fnum(L[i]), fnum(L[i + 1]); i += 2
                        if quarter(abs(hv)): continue
                        f = (lambda hv, p: lambda s: (per(s, p)[0] - per(s, p)[1]) + hv)(hv, p) if side == "home" else \
                            (lambda hv, p: lambda s: (per(s, p)[1] - per(s, p)[0]) + hv)(hv, p)
                        add(f"ah:{p}:{side}:{hv}", f"{PER_RU[p]}{'Ф1' if side == 'home' else 'Ф2'} ({hv:+.1f})", k,
                            "line" if p == "ft" else "half", f)
                        continue
                    i += 1
                continue
            if name in ("Европейский гандикап (осн.время)", "1 тайм европейский гандикап", "2 тайм европейский гандикап"):
                p = {"Европейский гандикап (осн.время)": "ft", "1 тайм европейский гандикап": "1h", "2 тайм европейский гандикап": "2h"}[name]
                hc = None
                for i in range(len(L) - 1):
                    m = re.match(r"^Гандикап (\d+):(\d+)$", L[i])
                    if m: hc = (int(m.group(1)), int(m.group(2))); continue
                    if hc and L[i] in ("П1", "X", "П2") and isnum(L[i + 1]):
                        r = {"П1": "home", "X": "draw", "П2": "away"}[L[i]]
                        add(f"eh:{p}:{hc[0]}:{hc[1]}:{L[i]}", f"{PER_RU[p]}Гандикап {hc[0]}:{hc[1]} {L[i]}", fnum(L[i + 1]),
                            "exotic" if p == "ft" else "half",
                            (lambda hc, r, p: lambda s: 1 if res[r](per(s, p)[0] + hc[0], per(s, p)[1] + hc[1]) > 0 else -1)(hc, r, p))
                continue
            if name == "Победа с разницей (осн.время)":
                side = None
                for i in range(len(L) - 1):
                    if team_of(L[i]): side = team_of(L[i]); continue
                    if side and re.match(r"^\d\+?$", L[i]) and isnum(L[i + 1]):
                        lab = L[i]; plus = lab.endswith("+"); d0 = int(lab.rstrip("+"))
                        def f_m(s, side=side, d0=d0, plus=plus):
                            h, a = per(s, "ft"); d = (h - a) if side == "home" else ((a - h) if side == "away" else -abs(h - a))
                            if side == "draw": return 1 if h == a else -1
                            return 1 if (d >= d0 if plus else d == d0) else -1
                        nm = "Ничья" if side == "draw" else f"{home if side == 'home' else away} с разницей {lab}"
                        add(f"margin:{side}:{lab}", nm if side != "draw" else "Ничья (разница 0)", fnum(L[i + 1]), "exotic", f_m)
                continue
            if name in ("Точный счет (осн.время)", "1 тайм точный счет", "2 тайм точный счет"):
                p = {"Точный счет (осн.время)": "ft", "1 тайм точный счет": "1h", "2 тайм точный счет": "2h"}[name]
                listed = []
                pairs = [(L[i], L[i + 1]) for i in range(0, len(L) - 1, 2)]
                for lab, k in pairs:
                    m = re.match(r"^(\d+):(\d+)$", lab)
                    if m: listed.append((int(m.group(1)), int(m.group(2))))
                for lab, k in pairs:
                    if not isnum(k): continue
                    m = re.match(r"^(\d+):(\d+)$", lab)
                    if m:
                        sc = (int(m.group(1)), int(m.group(2)))
                        add(f"cs:{p}:{lab}", f"{PER_RU[p]}Точный счет {lab}", fnum(k), "exotic" if p == "ft" else "half",
                            (lambda sc, p: lambda s: 1 if per(s, p) == sc else -1)(sc, p))
                    elif lab == "Другой":
                        ls = set(listed)
                        add(f"cs:{p}:other", f"{PER_RU[p]}Точный счет: другой", fnum(k), "exotic" if p == "ft" else "half",
                            (lambda ls, p: lambda s: 1 if per(s, p) not in ls else -1)(ls, p))
                continue
        except Exception as e:  # рынок не разобран, остальные идут дальше
            M.append(dict(key=f"error:{name}", label=f"ошибка разбора: {name}: {e}", odds=0, grp="error", fn=None))
    # дубли ключей (например, повтор диапазонов): оставляем лучший коэф.
    best = {}
    for m in M:
        if m["key"] not in best or m["odds"] > best[m["key"]]["odds"]: best[m["key"]] = m
    return list(best.values())

if __name__ == "__main__":
    import json, sys
    w = json.loads(json.load(open(sys.argv[1]))) if sys.argv[1].endswith(".jsonstr") else json.load(open(sys.argv[1]))
    ms = parse(w["raw"], w["home"], w["away"])
    from collections import Counter
    print(len(ms), Counter(m["grp"] for m in ms))
    for m in ms[:400]: print(f"  {m['key']:28} {m['label']:40} {m['odds']}")
