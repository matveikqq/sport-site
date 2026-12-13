"""Какие снимки пора делать. left = минут до начала матча."""
import os

STEP_MIN = 5                                          # сборщик проверяет снимки раз в 5 минут (на Actions — 10)
WIN = {"A": (60, 300), "B": (8, 40), "V": (0, 16)}   # окно снимка: lo < left <= hi (V с 16 мин, до снятия прематча Winline)

def step_min():
    """Интервал проверки сборщика в минутах (учитывает SPORT_TICK_STEP и среду GitHub Actions)."""
    raw = os.environ.get("SPORT_TICK_STEP")
    if raw:
        try: return max(1, int(raw))
        except ValueError: pass
    return 10 if os.environ.get("GITHUB_ACTIONS") == "true" else STEP_MIN

def mins(t):
    h, m = map(int, t.split(":")); return h * 60 + m

def _in(mode, left):
    lo, hi = WIN[mode]; return lo < left <= hi

def due(day, st, now_min):
    out = {"A": [], "B": [], "V": []}
    if not day: return out
    for m in day["matches"]:
        if m.get("skip"): continue
        n, left = str(m["n"]), mins(m["time"]) - now_min
        if n not in st["A"] and n not in st["B"] and _in("A", left): out["A"].append(m["n"])
        if n not in st["B"] and _in("B", left): out["B"].append(m["n"])
        if n in st["B"] and n not in st["V"] and _in("V", left): out["V"].append(m["n"])
    return out

def last_try(mode, kickoff, now_min, step=None):
    """Следующая проверка через step минут уже вне окна снимка: эта попытка последняя."""
    if step is None:
        step = step_min()
        if mode == "V":
            # На Actions между обычными запусками есть отдельная проверка только закрытия.
            try: step = max(1, int(os.environ.get("SPORT_CLOSING_STEP", step)))
            except ValueError: pass
    return mins(kickoff) - now_min - step <= WIN[mode][0]
