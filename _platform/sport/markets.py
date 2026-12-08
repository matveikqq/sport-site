"""Расшифровка рынка простыми словами: explain(ключ рынка, хозяева, гости) -> строка.

Ключи строит wl_parse; формулировки повторяют его правила расчета (основное время, целые линии с возвратом).
Неизвестный или сломанный ключ дает пустую строку."""
import math
import re

HALF = {"1h": "первый тайм", "2h": "второй тайм"}
IN_HALF = {"ft": "в матче", "1h": "в первом тайме", "2h": "во втором тайме"}
ONLY_2H = ": считаются только его голы"

def _plural(n, one, few, many):
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11: return one
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14): return few
    return many

def balls(n): return f"{n} {_plural(n, 'мяч', 'мяча', 'мячей')}"
def goals(n): return f"{n} {_plural(n, 'гол', 'гола', 'голов')}"
def _num(x): return f"{x:g}"
def _is_int(x): return abs(x - round(x)) < 1e-9

# Названия во множественном числе («Фарерские Острова», «Нидерланды») требуют глагола во множественном.
PLURAL_VERB = {"победит": "победят", "Победит": "Победят", "выиграет": "выиграют", "проиграет": "проиграют",
               "забьет": "забьют", "Забьет": "Забьют", "ведет": "ведут", "выигрывает": "выигрывают",
               "побеждает": "побеждают", "он": "они"}

def _many(team):
    words = re.sub(r"\(.*?\)", "", team or "").split()     # «(ж)», «(до21)» не в счет
    return bool(words) and (words[-1].endswith("ы") or words[-1] == "Острова")

def _v(team, word):
    """Глагол в нужном числе: _v("Нидерланды", "победит") -> «победят»."""
    return PLURAL_VERB.get(word, word) if _many(team) else word

def _in_half(p, s, home, away):
    """«В первом тайме: …»; после двоеточия с маленькой буквы, если фраза не начинается с названия команды."""
    if p == "ft": return s
    if not s.startswith((home, away)): s = s[:1].lower() + s[1:]
    return f"{_cap(IN_HALF[p])}: {s}"

def ge(team, k):
    """Команда закончит с разницей k и больше (со своей стороны)."""
    if k >= 2: return f"{team} {_v(team, 'выиграет')} с разницей {balls(k)} и больше"
    if k == 1: return f"{_v(team, 'Победит')} {team}"
    if k == 0: return f"{team} не {_v(team, 'проиграет')}: победа или ничья"
    return f"{team} не {_v(team, 'проиграет')} больше чем в {balls(-k)}"

def exact(home, away, d):
    """Разница ровно d со стороны хозяев."""
    if d > 0: return f"{home} {_v(home, 'выиграет')} ровно в {balls(d)}"
    if d < 0: return f"{away} {_v(away, 'выиграет')} ровно в {balls(-d)}"
    return "Ничья"

def _cap(s): return s[:1].upper() + s[1:]

def _total(over, L):
    """Хвост для комбинаций: «больше 2.5 (3 и больше)»."""
    if _is_int(L):
        L = int(round(L))
        push = f"если ровно {goals(L)}, ставку вернут"
        return f"больше {L} ({L + 1} и больше; {push})" if over else f"меньше {L} (не больше {L - 1}; {push})"
    f = math.floor(L)
    return f"больше {_num(L)} ({f + 1} и больше)" if over else f"меньше {_num(L)} (не больше {f})"

def _result(r, p, home, away):
    team = {"home": home, "away": away}.get(r)
    if p == "ft": return f"{_v(team, 'Победит')} {team}" if team else "Ничья"
    return f"{team} {_v(team, 'выиграет')} {HALF[p]}" if team else f"{_cap(HALF[p])} вничью"

def _x12(p, lab, home, away):
    team = {"П1": home, "П2": away}.get(lab)
    if p == "ft": return f"{_v(team, 'Победит')} {team}" if team else "Ничья"
    s = f"{team} {_v(team, 'выиграет')} {HALF[p]}" if team else f"{_cap(HALF[p])} закончится вничью"
    return s + (ONLY_2H if p == "2h" else "")

def _dc(p, lab, home, away):
    if p == "ft":
        return {"1X": f"{home} не {_v(home, 'проиграет')}: победа или ничья", "X2": f"{away} не {_v(away, 'проиграет')}: победа или ничья",
                "12": "Ничьей не будет: победит любая команда"}[lab]
    s = {"1X": f"{home} не {_v(home, 'проиграет')} {HALF[p]}", "X2": f"{away} не {_v(away, 'проиграет')} {HALF[p]}", "12": f"{_cap(IN_HALF[p])} ничьей не будет"}[lab]
    return s + (ONLY_2H if p == "2h" else "")

def _tot(p, side, ou, L, home, away):
    team = {"home": home, "away": away}.get(side)
    if team: where = f"{team} {_v(team, 'забьет')}" if p == "ft" else f"{team} {IN_HALF[p]} {_v(team, 'забьет')}"
    else: where = f"Голов {IN_HALF[p]}"
    over = ou == "o"
    if _is_int(L):
        n = int(round(L))
        push = f"если будет ровно {goals(n)}, ставку вернут"
        if over: return f"{where} больше {n}: нужно {n + 1} и больше; {push}"
        need = "нужно 0" if n == 1 else f"не больше {n - 1}"
        return f"{where} меньше {n}: {need}; {push}"
    f = math.floor(L)
    return f"{where} больше {_num(L)}: нужно {f + 1} и больше" if over else f"{where} меньше {_num(L)}: не больше {f}"

def _btts(p, yes):
    s = "Обе команды забьют хотя бы по голу" if yes else "Хотя бы одна команда не забьет"
    return s + ("" if p == "ft" else " " + IN_HALF[p])

def _oe(p, side, lab, home, away):
    team = {"home": home, "away": away}.get(side)
    even = lab == "Чет"
    if team: head, zero = f"Число голов {team}" + ("" if p == "ft" else " " + IN_HALF[p]), " (0 тоже считается четным)"
    elif p == "ft": head, zero = "Общее число голов", " (0:0 тоже считается четным)"
    else: head, zero = f"Число голов {IN_HALF[p]}", " (0:0 тоже считается четным)"
    return f"{head} четное{zero}" if even else f"{head} нечетное"

def _htft(a, b, home, away):
    t = {"П1": home, "П2": away}
    if a == "Н" and b == "Н": return "Ничья и после первого тайма, и в матче"
    if a == "Н": return f"Первый тайм вничью, матч {_v(t[b], 'выигрывает')} {t[b]}"
    lead = f"После первого тайма {_v(t[a], 'ведет')} {t[a]}"
    if a == b: return f"{lead}, и {_v(t[a], 'он')} же {_v(t[a], 'побеждает')}"
    if b == "Н": return f"{lead}, а матч заканчивается вничью"
    return f"{lead}, а матч {_v(t[b], 'выигрывает')} {t[b]}"

def _btth(y1, y2):
    return {("Да", "Да"): "Обе забьют и в первом, и во втором тайме",
            ("Да", "Нет"): "Обе забьют в первом тайме; во втором хотя бы одна не забьет",
            ("Нет", "Да"): "В первом тайме хотя бы одна не забьет; во втором забьют обе",
            ("Нет", "Нет"): "Ни в одном тайме обе команды не забивают"}[(y1, y2)]

def _ah(p, side, hv, home, away):
    team = home if side == "home" else away
    if _is_int(hv):
        n = int(round(hv)); d = -n                       # разница со стороны команды, при которой возврат
        if d == 0: push = "если будет ничья" if p == "ft" else "если тайм закончится вничью"
        elif d > 0: push = f"если {team} {_v(team, 'выиграет')} ровно в {balls(d)}"
        else: push = f"если {team} {_v(team, 'проиграет')} ровно в {balls(-d)}"
        s = f"{ge(team, d + 1)}; {push}, ставку вернут"
    else:
        s = ge(team, math.floor(-hv) + 1)
    return _in_half(p, s, home, away)

def _eh(p, h0, h1, lab, home, away):
    if lab == "П1": s = ge(home, h1 - h0 + 1)
    elif lab == "П2": s = ge(away, h0 - h1 + 1)
    else: s = exact(home, away, h1 - h0)
    return _in_half(p, s, home, away)

def _cs(p, rest, home, away):
    if rest == ["other"]:
        return "Любой счет, которого нет в списке Winline" if p == "ft" else f"{_cap(IN_HALF[p])} любой счет, которого нет в списке Winline"
    sc = f"{int(rest[0])}:{int(rest[1])}"
    if p == "ft": return f"Матч закончится со счетом {sc} ({home} – {away})"
    return f"{_cap(HALF[p])} закончится со счетом {sc}" + (" (считаются только его голы)" if p == "2h" else "")

def explain(key, home, away):
    try:
        k = (key or "").split(":"); fam = k[0]
        if fam == "ml" and k[1] == "ot":
            team = home if k[2] == "П1" else away
            return f"{_v(team, 'Победит')} {team} (с учетом овертайма)"
        if fam == "hcp" and k[1] == "ot":
            team = home if k[2] == "home" else away
            L = float(k[3]); sL = f"+{_num(L)}" if L > 0 else _num(L)
            return f"{team} с форой {sL} (с учетом овертайма)"
        if fam == "tot" and k[1] == "ot":
            L = float(k[4]); word = "больше" if k[3] == "o" else "меньше"
            return f"Всего очков в матче {word} {_num(L)} (с учетом овертайма)"
        if fam == "x12": return _x12(k[1], k[2], home, away)
        if fam == "dc": return _dc(k[1], k[2], home, away)
        if fam == "tot": return _tot(k[1], k[2], k[3], float(k[4]), home, away)
        if fam == "btts": return _btts(k[1], k[2] == "Да")
        if fam == "whoscores":
            return {"1": f"{_v(home, 'Забьет')} только {home}, {away} не {_v(away, 'забьет')}",
                    "2": f"{_v(away, 'Забьет')} только {away}, {home} не {_v(home, 'забьет')}",
                    "Обе": "Обе команды забьют хотя бы по голу", "Никто": "Никто не забьет: 0:0"}[k[1]]
        if fam == "ngoals":
            if k[1] == "0": return "Голов не будет: 0:0"
            if k[1].endswith("+"): return f"Всего {goals(int(k[1][:-1]))} и больше"
            return f"Всего ровно {goals(int(k[1]))}"
        if fam == "nrange":
            lo, hi = map(int, k[1].split("-"))
            return f"Всего {goals(lo)} и больше" if hi >= 99 else f"Всего от {lo} до {hi} голов"
        if fam == "oe": return _oe(k[1], k[2], k[3], home, away)
        if fam == "bighalf":
            return {"1": "В первом тайме забьют больше голов, чем во втором", "2": "Во втором тайме забьют больше голов, чем в первом",
                    "Равны": "В обоих таймах забьют поровну голов"}[k[1]]
        if fam == "teamhalf":
            team = home if k[1] == "0" else away
            w = _v(team, "забьет")
            return {"1": f"{team} {w} в первом тайме больше, чем во втором", "2": f"{team} {w} во втором тайме больше, чем в первом",
                    "Равны": f"{team} {w} поровну в обоих таймах"}[k[2]]
        if fam == "rt":
            p, r, ou, L = k[1], k[2], k[3], float(k[4])
            return f"{_result(r, p, home, away)}, и голов{'' if p == 'ft' else ' в нем'} будет {_total(ou == 'o', L)}"
        if fam == "rb":
            p, r, yes = k[1], k[2], k[3] == "Да"
            tail = "обе команды забьют" if yes else "хотя бы одна команда не забьет"
            return f"{_result(r, p, home, away)}, и {tail}" + ("" if p == "ft" else " " + IN_HALF[p])
        if fam == "dct":
            head = {"1X": f"{home} не {_v(home, 'проиграет')}", "X2": f"{away} не {_v(away, 'проиграет')}", "12": "Ничьей не будет"}[k[1]]
            return f"{head}, и голов будет {_total(k[2] == 'o', float(k[3]))}"
        if fam == "bt":
            head = "Обе команды забьют" if k[1] == "Да" else "Хотя бы одна команда не забьет"
            return f"{head}, и голов будет {_total(k[2] == 'o', float(k[3]))}"
        if fam == "htft":
            a, b = k[1].split("/"); return _htft(a, b, home, away)
        if fam == "btth":
            a, b = k[1].split("/"); return _btth(a, b)
        if fam == "ah": return _ah(k[1], k[2], float(k[3]), home, away)
        if fam == "eh": return _eh(k[1], int(k[2]), int(k[3]), k[4], home, away)
        if fam == "margin":
            if k[1] == "draw": return "Ничья"
            team = home if k[1] == "home" else away
            w = _v(team, "выиграет")
            if k[2].endswith("+"): return f"{team} {w} с разницей {balls(int(k[2][:-1]))} и больше"
            return f"{team} {w} ровно в {balls(int(k[2]))}"
        if fam == "cs": return _cs(k[1], k[2:], home, away)
    except (IndexError, KeyError, ValueError, TypeError):
        return ""
    return ""
