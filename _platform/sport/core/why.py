"""Почему ставка не зашла: why_lost(ставка) -> {need, fact, why, verdict} или None.

need    — что требовалось для выигрыша (та же расшифровка рынка, что на сайте);
fact    — что случилось по счету и сколько не хватило;
why     — наша вероятность и куда ушел рынок к началу матча (обгон закрытия);
verdict — вывод одной фразой: ошибка оценки, невезение или обычный разброс.
Порог сдвига рынка 2%: меньше — это шум линии, а не сигнал."""
import math
from ..markets import explain, balls, goals, _num

MARKET_SIGNAL = 0.02
PERIOD_RU = {"1h": "Первый тайм", "2h": "Второй тайм"}

def _scores(s):
    """«1:0 / 2:2» -> {"1h": (1, 0), "ft": (2, 2), "2h": (1, 2)}"""
    half, full = [tuple(map(int, x.strip().split(":"))) for x in s.split("/")]
    return {"1h": half, "ft": full, "2h": (full[0] - half[0], full[1] - half[1])}

def _gen(n, one, many):
    """Родительный падеж после «не хватило»: 1 гола, 2 голов, 21 гола."""
    return f"{n} {one if n % 10 == 1 and n % 100 != 11 else many}"

def _lead(h, a, home, away):
    if h == a: return f"ничья {h}:{a}"
    return f"{h}:{a}, {home if h > a else away} сильнее на {balls(abs(h - a))}"

def _head(p, text):
    return text if p == "ft" else f"{PERIOD_RU[p]}: {text}"

def _fact(key, sc, home, away):
    """(текст, сколько мячей не хватило или None)."""
    k = key.split(":"); fam = k[0]
    if fam in ("x12", "dc", "ah", "tot", "btts", "eh"):
        p = k[1]; h, a = sc[p]; d = h - a
    if fam in ("x12", "dc"):
        need = {"П1": 1 - d, "X": abs(d), "П2": 1 + d, "1X": -d, "X2": d, "12": 1}[k[2]]
        return _head(p, f"{_lead(h, a, home, away)}."), need
    if fam == "ah":
        side, hv = k[2], float(k[3]); dd = d if side == "home" else -d; adj = dd + hv
        miss = math.floor(-adj) + 1
        return _head(p, f"{_lead(h, a, home, away)}. С форой {hv:+g} не хватило {_gen(miss, 'мяча', 'мячей')} до выигрыша."), miss
    if fam == "tot":
        side, over, L = k[2], k[3] == "o", float(k[4])
        g = {"all": h + a, "home": h, "away": a}[side]
        who = "всего забили" if side == "all" else f"у {home if side == 'home' else away}"
        if over:
            miss = math.floor(L) + 1 - g
            return _head(p, f"{who} {goals(g)} ({h}:{a}), нужно было больше {_num(L)}: не хватило {_gen(miss, 'гола', 'голов')}."), miss
        extra = g - math.floor(L)
        return _head(p, f"{who} {goals(g)} ({h}:{a}): это на {goals(extra)} больше, чем нужно для меньше {_num(L)}."), extra
    if fam == "btts":
        if k[2] == "Нет": return _head(p, f"забили обе команды, {h}:{a}."), min(h, a)
        zero = [t for t, x in ((home, h), (away, a)) if x == 0]
        text = "никто не забил, 0:0" if len(zero) == 2 else f"у {zero[0]} ни одного гола, {h}:{a}"
        return _head(p, text + "."), len(zero)
    if fam == "eh":
        h0, h1 = int(k[2]), int(k[3])
        return _head(p, f"{h}:{a}, с гандикапом {h0}:{h1} считается как {h + h0}:{a + h1}."), None
    if fam == "bt":
        h, a = sc["ft"]; g = h + a; yes, over, L = k[1] == "Да", k[2] == "o", float(k[3])
        both = h > 0 and a > 0
        ok_b = both == yes; ok_t = g > L if over else g < L
        part = lambda ok: "сыграло" if ok else "не сыграло"
        return (f"Счет {h}:{a}. Обе забьют {'да' if yes else 'нет'}: {part(ok_b)}; голов {g} при "
                f"{'ТБ' if over else 'ТМ'} {_num(L)}: {part(ok_t)}."), None
    h, a = sc["ft"]; h1, a1 = sc["1h"]
    return f"Итог {h}:{a} (1-й тайм {h1}:{a1}), рынок не сыграл.", None

def _pct(x): return f"{x * 100:+.1f}%"

def why_lost(b):
    if b.get("result") != "проигрыш" or not b.get("score"): return None
    home, away = ((b.get("match") or "").split(" – ", 1) + [""])[:2]
    try:
        fact, miss = _fact(b["key"], _scores(b["score"]), home, away)
    except (KeyError, ValueError, IndexError, TypeError):
        fact, miss = f"Счет {b['score']} (1-й тайм / итог), рынок не сыграл.", None
    fact = fact[:1].upper() + fact[1:]
    p = b.get("p"); push = b.get("push"); clv = b.get("clv_fair")
    odds = b.get("odds"); close_odds = b.get("close_odds")
    why = []
    if p is not None:
        if push is not None:
            lose = max(0.0, 1.0 - p - push)
            if push > 0.004:
                why.append(f"По нашей оценке: победа {p * 100:.0f}%, возврат {push * 100:.0f}%, проигрыш {lose * 100:.0f}%.")
            else:
                why.append(f"По нашей оценке шанс был {p * 100:.0f}%, то есть примерно в {round(lose * 100)} случаях из 100 такая ставка проигрывает.")
        else:
            why.append(f"По нашей оценке шанс победы был {p * 100:.0f}%.")
    if odds and close_odds:
        if abs(close_odds - odds) < 1e-6:
            move_txt = f"Коэффициент Winline к началу не изменился ({odds} → {close_odds})"
        elif close_odds < odds:
            move_txt = f"Коэффициент Winline к началу упал ({odds} → {close_odds})"
        else:
            move_txt = f"Коэффициент Winline к началу вырос ({odds} → {close_odds})"
        if clv is not None:
            why.append(f"{move_txt}, CLV модели {_pct(clv)}.")
        else:
            why.append(f"{move_txt}.")
    elif clv is not None:
        why.append(f"CLV модели к закрытию: {_pct(clv)}.")
    else:
        why.append("Данных по закрытию линии нет.")
    if clv is not None and clv <= -MARKET_SIGNAL:
        verdict = "К закрытию оценка рынка была ниже нашей; по одному матчу вывод не делают, но стоит следить за серией."
    elif clv is not None and clv >= MARKET_SIGNAL:
        verdict = "Цена была лучше закрытия, но исход не сыграл — обычный разброс на одном матче."
    elif miss == 1:
        verdict = "Исход решил один мяч — обычный разброс на одном матче."
    elif p and p < 0.5:
        verdict = "Шанс был меньше половины: такие ставки проигрывают чаще и оцениваются на дистанции."
    else:
        verdict = "Обычный разброс: даже вероятный исход регулярно не заходит на отдельном матче."
    return dict(need=explain(b.get("key"), home, away), fact=fact, why=" ".join(why), verdict=verdict)
