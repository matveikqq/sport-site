"""Экраны бота: текст и кнопки по маршруту. Маршрут приходит из нажатия кнопки (callback_data, не длиннее 64 байт).

render(route, now) -> (текст в разметке HTML, ряды кнопок [(подпись, цель)]).
Маршруты: home, top[:стр], bad[:стр], day[:дата], m:дата:номер[:вкладка[:стр]], bets[:фильтр[:стр]], bank, tac, st, reps, rep:дата, help.
"""
import datetime, html, re
from .. import settings, store, view
from ..core.bank import bank_state, all_books, book_short
from ..core.report import tactic_stats, book_stats, bank_book_stats, fmt_money

PAGE, PAGE_ALL, PAGE_BETS, TOP_IN_MATCH = 8, 12, 8, 10
DAY_RE = re.compile(r"^\d{4}-\d\d-\d\d$")
MENU_ROW = ("☰ Меню", "home")
ICON = {"выигрыш": "✅", "проигрыш": "❌", "возврат": "↩️"}

def esc(s): return html.escape(str(s if s is not None else ""), quote=False)
def plain(x): return f"{x:,.0f}".replace(",", " ")
def pct(x): return f"{x * 100:+.1f}%"
def odds(x): return f"{x:.2f}"
def dm(day): return f"{day[8:]}.{day[5:7]}"
def dur(m): return f"{m} мин" if m < 60 else f"{m // 60} ч {m % 60} мин"

def mark(x):
    if x is None or abs(x) < 1e-9: return "⚪"
    return "🟢" if x > 0 else "🔴"

def _int(s, default=1):
    try: return int(s)
    except (TypeError, ValueError): return default

def _page(items, page, size):
    pages = max((len(items) + size - 1) // size, 1); page = min(max(page, 1), pages)
    return items[(page - 1) * size: page * size], page, pages

def _pager(prefix, page, pages):
    if pages <= 1: return []
    row = []
    if page > 1: row.append(("‹", prefix if page - 1 == 1 else f"{prefix}:{page - 1}"))
    row.append((f"{page}/{pages}", "noop"))
    if page < pages: row.append(("›", f"{prefix}:{page + 1}"))
    return [row]

def _today(now): return now.strftime("%Y-%m-%d")

def _next_line(v):
    nx = view.next_snapshot(v)
    if not nx: return None
    when = "окно открыто, ждем проверки" if nx["wait"] == 0 else "окно откроется через " + dur(nx["wait"])
    return f"Следующий снимок: {nx['mode_ru']}, {esc(nx['match'])}, {when}."

def _row(r, fair=False):
    price = f"{odds(r['odds'])}, цена {odds(r['fair'])}" if fair else odds(r["odds"])
    return f"{mark(r['ev'])} <b>{pct(r['ev'])}</b>  {price}  {esc(r['label'])}" + ("  ✅ ставка" if r.get("picked") else "")

def _bet_state(b):
    """Как ставка выглядит сейчас: по цене закрытия, если она уже снята, иначе по последнему снимку."""
    if b.get("clv_fair") is not None: return f"к закрытию {mark(b['clv_fair'])} {pct(b['clv_fair'])}"
    cur = view.bet_now(b)
    return f"сейчас {mark(cur)} {pct(cur)}" if cur is not None else "сейчас нет данных"

# ---------- главный экран ----------
def home(now, args):
    v = view.day_view(_today(now), now)
    L = ["<b>Линия Winline</b>"]
    if not v["plan"]:
        L.append("Плана на сегодня пока нет, он составляется в 10:00 по Москве.")
    else:
        s = view.summary(v)
        L.append(f"{esc(v['plan'].get('title', v['day']))}: матчей {s['matches']}, снимков {s['snaps_done']} из {s['snaps_total']}, ставок {s['bets']}.")
        L.append(f"Рынков с перевесом сейчас: {len(view.value_rows(v))}.")
        nl = _next_line(v)
        if nl: L.append(nl)
    L.append(_banks_line(store.load_bets(), store.load_cfg()))
    kb = [[("🟢 Выгодные сейчас", "top"), ("🔴 Невыгодные", "bad")], [("⚽ Матчи дня", "day"), ("🎯 Мои ставки", "bets")],
          [("💰 Банк", "bank"), ("📊 Тактики", "tac")], [("🗓 Отчеты", "reps"), ("⚙️ Состояние", "st")]]
    if settings.site_url(): kb.append([("🌐 Открыть сайт", settings.site_url())])
    return "\n".join(L), kb

def help_(now, args):
    L = ["<b>Что умеет бот</b>",
         "🟢 Выгодные: рынки, где цена Winline выше справедливой.", "🔴 Невыгодные: основные рынки, где маржа букмекера работает против ставки.",
         "⚽ Матчи: матчи дня, по каждому вкладки «Выгодные», «Основные» и «Все».", "🎯 Ставки: открытые с текущей оценкой и рассчитанные с прибылью.",
         "💰 Банк, 📊 Тактики, 🗓 Отчеты и ⚙️ Состояние сервиса.", "",
         "Экран обновляется на месте кнопкой «Обновить». Ставки виртуальные, это не финансовая консультация."]
    return "\n".join(L), [[MENU_ROW]]

# ---------- выгодные и невыгодные ----------
def _why_empty(v, none_text):
    if not v["plan"]: return "Плана на сегодня пока нет, он составляется в 10:00 по Москве."
    upcoming = [it for it in v["matches"] if not it["started"]]
    if not upcoming: return "Все матчи дня уже начались, новые цены появятся завтра после 10:00."
    if not any(it["ev"] for it in upcoming):
        nl = _next_line(v)
        return "Снимков пока нет: первый делается за 1–5 часов до начала матча." + ("\n" + nl if nl else "")
    return none_text

def _list_screen(now, args, name, title, lead, rows_fn, none_text, other):
    v = view.day_view(_today(now), now); rows = rows_fn(v)
    L = [f"<b>{title}</b>", lead]
    items, page, pages = _page(rows, _int(args[0]) if args else 1, PAGE)
    if not rows:
        L += ["", _why_empty(v, none_text)]
    for r in items:
        L += ["", _row(r), f"<i>{r['time']} {esc(r['match'])}</i>"]
    if pages > 1:
        a = (page - 1) * PAGE + 1
        L += ["", f"Показаны {a}–{a + len(items) - 1} из {len(rows)}."]
    kb = _pager(name, page, pages) + [[other, ("⚽ Матчи", "day")], [("🔄 Обновить", f"{name}:{page}" if page > 1 else name), MENU_ROW]]
    return "\n".join(L), kb

def top(now, args):
    return _list_screen(now, args, "top", "Выгодные сейчас", "Рынки, где цена Winline выше справедливой, по матчам, которые еще не начались.",
                        view.value_rows, "Сейчас рынков с перевесом нет.", ("🔴 Невыгодные", "bad"))

def bad(now, args):
    return _list_screen(now, args, "bad", "Невыгодные сейчас", "Основные рынки, где цена Winline ниже справедливой: маржа букмекера работает против ставки.",
                        view.bad_rows, "Сейчас основных рынков с минусом нет.", ("🟢 Выгодные", "top"))

# ---------- матчи ----------
def day(now, args):
    today = _today(now); d = args[0] if args and DAY_RE.match(args[0]) else today
    v = view.day_view(d, now)
    L = [f"<b>Матчи, {esc((v['plan'] or {}).get('title', dm(d)))}</b>"]
    if not v["matches"]:
        un = (v["plan"] or {}).get("unmatched", [])
        why = view.empty_plan_text(un, un) if un else ""
        L += ["", f"Матчей нет. {why}" if why else
              "Матчей на этот день нет." + (" План составляется в 10:00 по Москве." if d == today and not v["plan"] else "")]
    counts = {}
    for b in store.load_bets():
        if b["day"] == d and b.get("bank"): counts[b["n"]] = counts.get(b["n"], 0) + 1
    kb = []
    for i, it in enumerate(v["matches"], 1):
        bits = [it["kick_text"]] if it["kick_text"] else []
        done = [name for name, dn, _ in it["snaps"] if dn]
        bits.append("снимки " + " ".join(done) if done else "снимков нет")
        if it["rows"] and it["rows"][0]["ev"] > 0: bits.append(f"лучший перевес {pct(it['rows'][0]['ev'])}")
        if counts.get(it["n"]): bits.append(f"ставок {counts[it['n']]}")
        L += ["", f"{i}. <b>{it['m']['time']}</b> {esc(it['m']['match'])}", ", ".join(bits)]
        kb.append([(f"{it['m']['time']} {it['m']['match']}"[:48], f"m:{d}:{it['n']}")])
    days = store.list_days()[-7:]
    if d not in days and d in store.list_days():
        days = sorted(set(days) | {d})
    prev = max((x for x in days if x < d), default=None); nxt = min((x for x in days if x > d), default=None)
    nav = ([(f"‹ {dm(prev)}", f"day:{prev}")] if prev else []) + ([(f"{dm(nxt)} ›", f"day:{nxt}")] if nxt else [])
    if nav: kb.append(nav)
    kb.append([("🔄 Обновить", f"day:{d}"), MENU_ROW])
    return "\n".join(L), kb

def _key_order(key):
    p = key.split(":")
    if p[0] == "ml": return (0, ["П1", "П2"].index(p[-1]) if p[-1] in ("П1", "П2") else 9, "")
    if p[0] == "x12": return (0, ["П1", "X", "П2"].index(p[-1]) if p[-1] in ("П1", "X", "П2") else 9, "")
    if p[0] == "dc": return (1, ["1X", "12", "X2"].index(p[-1]) if p[-1] in ("1X", "12", "X2") else 9, "")
    if p[0] == "tot": return (2, float(p[-1]), p[-2])
    return (3, 0, p[-1])

def match(now, args):
    today = _today(now)
    d = args[0] if args and DAY_RE.match(args[0]) else None
    n = _int(args[1], 0) if len(args) > 1 else 0
    tab = args[2] if len(args) > 2 and args[2] in ("v", "k", "a") else "v"
    page = _int(args[3]) if len(args) > 3 else 1
    v = view.day_view(d, now) if d else None
    it = next((x for x in v["matches"] if x["n"] == n), None) if v else None
    if not it:
        return "Матч не найден: план дня мог измениться.", [[("‹ Матчи", f"day:{d or today}"), MENU_ROW]]
    m, ev = it["m"], it["ev"]
    L = [f"<b>{esc(m['match'])}</b>", f"{esc(m.get('league', ''))}, {m['time']}" + (f", {it['kick_text']}" if it["kick_text"] else "")]
    can_wait = d == today and it["left"] is not None and it["left"] > -5
    snaps = [f"{view.MODE_RU[x]} {it['snap_times'][x] or 'есть'}" if it["snaps"][i][1] else f"{view.MODE_RU[x]} {'ждет' if can_wait else 'нет'}"
             for i, x in enumerate("ABV")]
    L.append("Снимки: " + ", ".join(snaps))
    if m.get("weak"): L.append(f"⚠️ Пара с ESPN под вопросом: {esc(m.get('espn_names', ''))}")
    if ev:
        L.append(f"Последний: {it['mode']} в {ev['time']}" + (f" ({it['age']})" if it["age"] else "") + f", ориентир {ev.get('ref_kind', '')}"
                 + (f", маржа Winline {ev['wl_margin'] * 100:.1f}%" if ev.get("wl_margin") is not None else "") + f", рынков {ev.get('n_markets', len(it['rows']))}")
    else:
        L.append("Снимков пока нет: первый делается за 1–5 часов до начала.")
    for b in store.load_bets():
        if b["day"] == d and b["n"] == n and not b.get("control"):
            state = f"{b['result']}, {fmt_money(b.get('profit', 0) if b.get('bank') else b.get('paper_profit', 0))}" if b.get("result") else _bet_state(b)
            L.append(f"🎯 {esc(b['label'])} за {odds(b['odds'])}: {state}")
    pager = []
    if ev:
        L.append("")
        if tab == "v":
            good = [r for r in it["rows"] if r["ev"] > 0]
            L.append(f"<b>Выгодные</b> ({len(good)})")
            L += [_row(r, fair=True) for r in good[:TOP_IN_MATCH]] or ["Рынков с перевесом нет."]
            if len(good) > TOP_IN_MATCH: L.append(f"И еще {len(good) - TOP_IN_MATCH}: вкладка «Все».")
        elif tab == "k":
            keys = sorted((r for r in it["rows"] if view.is_key_market(r["key"])), key=lambda r: _key_order(r["key"]))
            L.append("<b>Основные рынки</b>")
            L += [_row(r, fair=True) for r in keys] or ["Основных рынков в снимке нет."]
        else:
            items, page, pages = _page(it["rows"], page, PAGE_ALL)
            L.append(f"<b>Все рынки</b> ({len(it['rows'])})")
            L += [_row(r, fair=True) for r in items]
            pager = _pager(f"m:{d}:{n}:a", page, pages)
    tabs = [(("• " if tab == t else "") + name, f"m:{d}:{n}" if t == "v" else f"m:{d}:{n}:{t}") for t, name in (("v", "Выгодные"), ("k", "Основные"), ("a", "Все"))]
    refresh = f"m:{d}:{n}:a:{page}" if tab == "a" and page > 1 else (f"m:{d}:{n}" if tab == "v" else f"m:{d}:{n}:{tab}")
    act = [("🔄 Обновить", refresh)]
    if str(m.get("url", "")).startswith("http"): act.append(("Winline", m["url"]))
    return "\n".join(L), [tabs] + pager + [act, [("‹ Матчи", f"day:{d}"), MENU_ROW]]

# ---------- ставки, банк, тактики ----------
def _banks_line(allb, cfg):
    """«Банки: С1 10 000 (+0), С2 9 000 (−1 000).» или прежняя строка одного банка."""
    bks = all_books(allb, cfg)
    if not bks:
        b = bank_state(allb, cfg); return f"Банк {plain(b['balance'])} ({fmt_money(b['settled_profit'])})."
    return "Банки: " + ", ".join(f"{k['short']} {plain(k['balance'])} ({fmt_money(k['settled_profit'])})" for k in bks) + "."

def _who(b, cfg=None):
    sh = book_short(b.get("book"), cfg)
    return f"{sh} · " if sh else ""

def bets(now, args):
    allb = store.load_bets(); cfg = store.load_cfg(); bank = bank_state(allb, cfg)
    real = [b for b in allb if b.get("bank")]
    order = lambda b: (b["day"], b.get("kickoff", ""))
    open_ = sorted((b for b in real if not b.get("result")), key=order)
    done = sorted((b for b in real if b.get("result")), key=order, reverse=True)
    f = args[0] if args and args[0] in ("o", "a", "w", "l") else ("o" if open_ else "a")
    L = ["<b>Мои ставки</b>"]
    if not real:
        L.append("Ставок пока нет. Они появляются после снимка Б, за 8–40 минут до начала матча.")
        return "\n".join(L), [[("⚽ Матчи", "day"), MENU_ROW]]
    w = sum(b["result"] == "выигрыш" for b in done); l = sum(b["result"] == "проигрыш" for b in done)
    L.append(_banks_line(allb, cfg) if cfg.get("books") else f"Банк {plain(bank['balance'])} ({fmt_money(bank['settled_profit'])}), в игре {plain(bank['open_stakes'])}.")
    L.append(f"Открытых {len(open_)}. Рассчитано {len(done)}: выигрышей {w}, проигрышей {l}, возвратов {len(done) - w - l}.")
    src = open_ if f == "o" else [b for b in done if f == "a" or (f == "w" and b["result"] == "выигрыш") or (f == "l" and b["result"] == "проигрыш")]
    items, page, pages = _page(src, _int(args[1]) if len(args) > 1 else 1, PAGE_BETS)
    if not src:
        L += ["", {"o": "Открытых ставок нет. Новые появляются после снимка Б.", "a": "Рассчитанных ставок пока нет. Для расчета нужен итоговый счет ESPN.",
                   "w": "Выигрышей пока нет.", "l": "Проигрышей пока нет."}[f]]
    for b in items:
        where = f"{esc(b['match'])}, {dm(b['day'])}"
        if not b.get("result"):
            L += ["", f"⏳ {_who(b, cfg)}<b>{esc(b['label'])}</b> за {odds(b['odds'])}", f"<i>{where} {b.get('kickoff', '')}</i>", f"при ставке {pct(b['ev'])}, {_bet_state(b)}"]
        else:
            L += ["", f"{ICON.get(b['result'], '•')} <b>{fmt_money(b.get('profit', 0))}</b>  {_who(b, cfg)}{esc(b['label'])} за {odds(b['odds'])}",
                  f"<i>{where}" + (f", счет {esc(b['score'])}" if b.get("score") else "") + "</i>"]
            if b.get("clv_fair") is not None: L.append(f"обгон закрытия {mark(b['clv_fair'])} {pct(b['clv_fair'])}")
    on = lambda key, name: (("• " if f == key else "") + name, f"bets:{key}")
    kb = [[on("o", "⏳ Открытые"), on("a", "Все")], [on("w", "✅ Выигрыши"), on("l", "❌ Проигрыши")]] + _pager(f"bets:{f}", page, pages)
    kb.append([("🔄 Обновить", f"bets:{f}:{page}" if page > 1 else f"bets:{f}"), MENU_ROW])
    return "\n".join(L), kb

def bank(now, args):
    allb = store.load_bets(); cfg = store.load_cfg()
    if cfg.get("books"): return _bank_books(allb, cfg)
    b = bank_state(allb, cfg)
    done = [x for x in allb if x.get("bank") and x.get("result")]
    L = ["<b>Банк</b>", f"Сейчас <b>{plain(b['balance'])}</b>, старт {plain(b['start'])}" + (f", пополнения {plain(b['topups'])}" if b["topups"] else ""),
         f"Прибыль {fmt_money(b['settled_profit'])}", f"В игре {plain(b['open_stakes'])}, свободно {plain(b['available'])}"]
    if done:
        w = sum(x["result"] == "выигрыш" for x in done); staked = sum(x["stake"] for x in done) or 1
        L += ["", f"Рассчитано ставок {len(done)}, выигрышей {w} ({w / len(done):.0%}), ROI {pct(sum(x['profit'] for x in done) / staked)}"]
        clv = [x["clv_fair"] for x in done if x.get("clv_fair") is not None]
        if clv:
            avg = sum(clv) / len(clv)
            L.append(f"Средний обгон закрытия {mark(avg)} {pct(avg)} по {len(clv)} ставкам: "
                     + ("цены брались лучше рынка." if avg > 0 else "цены брались хуже рынка."))
        else:
            L.append("Обгон закрытия пока не посчитан: нет снимков В.")
        L += ["", "<b>По дням</b>"]
        for d in sorted({x["day"] for x in done})[-7:]:
            xs = [x for x in done if x["day"] == d]; pr = sum(x["profit"] for x in xs)
            L.append(f"{mark(pr)} {dm(d)}  {fmt_money(pr)}  (ставок {len(xs)})")
    else:
        L += ["", "Рассчитанных ставок пока нет. Для расчета нужен итоговый счет ESPN."]
    return "\n".join(L), [[("🎯 Мои ставки", "bets"), ("📊 Тактики", "tac")], [("🔄 Обновить", "bank"), MENU_ROW]]

def _bank_books(allb, cfg):
    L = ["<b>Банки</b>", "Способы отбора идут параллельно, у каждого свой виртуальный банк."]
    for k in bank_book_stats(allb, cfg):
        bk = k["bank"]
        L += ["", f"{mark(bk['settled_profit']) if k['n'] else '⚪'} <b>{esc(k['name'])}</b>",
              f"Сейчас <b>{plain(bk['balance'])}</b>, старт {plain(bk['start'])}, прибыль {fmt_money(bk['settled_profit'])}",
              f"В игре {plain(bk['open_stakes'])}, свободно {plain(bk['available'])}"]
        if k["n"]:
            L.append(f"Рассчитано {k['n']}, выигрышей {k['w']} ({k['w'] / k['n']:.0%}), ROI {pct(k['roi'])}"
                     + (f", обгон закрытия {pct(k['clv'])}" if k["clv"] is not None else ""))
        else:
            L.append("Рассчитанных ставок пока нет.")
    old = bank_state(allb, cfg)
    if any(b.get("bank") and not b.get("book") for b in allb):
        L += ["", f"Старый банк до 16.11: {plain(old['balance'])} ({fmt_money(old['settled_profit'])})."]
    return "\n".join(L), [[("🎯 Мои ставки", "bets"), ("📊 Тактики", "tac")], [("🔄 Обновить", "bank"), MENU_ROW]]

def tactics(now, args):
    cfg = store.load_cfg(); allb = store.load_bets()
    L = ["<b>Тактики</b>", "Главный показатель: обгон закрытия. Выше нуля значит, что цены брались лучше рынка."]
    for k in book_stats(allb, cfg):
        L += ["", f"{mark(k['clv']) if k['n'] else '⚪'} <b>{esc(k['name'])}</b>, банк {plain(k['balance'])}"]
        if not k["n"]:
            L.append("ставок нет")
        else:
            split_txt = f" ({k['bank_n']} из банка, {k['paper_n']} бумажных)" if k.get("paper_n") else ""
            L.append(f"ставок {k['n']}{split_txt}, прибыль {fmt_money(k['profit'])}, ROI {pct(k['roi'])}"
                     + (f", обгон {pct(k['clv'])}" if k["clv"] is not None else ""))
    for s in tactic_stats(allb):
        if cfg.get("books") and s["id"] not in ("В1", "В2", "В3", "С2", "T5") and not s["n"]: continue
        off = s["id"] != "T5" and not ((cfg.get("tactics") or {}).get(s["id"]) or {}).get("on", True)
        L += ["", f"{mark(s['clv']) if s['n'] else '⚪'} <b>{esc(s['name'])}</b>" + (" (выключена)" if off else "")]
        L.append("ставок нет" if not s["n"] else f"ставок {s['n']}, прибыль {fmt_money(s['profit'])}, ROI {pct(s['roi'])}"
                 + (f", обгон {pct(s['clv'])}" if s["clv"] is not None else ""))
    return "\n".join(L), [[("💰 Банк", "bank"), ("🎯 Мои ставки", "bets")], [("🔄 Обновить", "tac"), MENU_ROW]]

# ---------- состояние и отчеты ----------
def status(now, args):
    today = _today(now); v = view.day_view(today, now)
    hb_p = store.root() / "heartbeat"; hb = hb_p.read_text().strip() if hb_p.exists() else ""
    L = ["<b>Состояние</b>"]
    if not hb:
        L.append("⚪ Сервис еще не запускался.")
    else:
        state = view.service_state(hb, now)
        if state == "morning":
            L.append(f"☀️ Доброе утро! Сайт обновлен в {hb[11:16]}, план на сегодня составится в 10:00.")
        elif state == "night":
            L.append(f"🌙 Тихий час до 10:00 (ночной НБА идет с 00:00 до 08:30, дневной план в 10:00). Последняя проверка была {dm(hb[:10])} в {hb[11:16]}.")
        elif state == "stale":
            L.append(f"🔴 Сервис не выходил на связь с {hb[11:16]} ({dm(hb[:10])}): расписание на сервере не срабатывает.")
        else:
            L.append(f"🟢 Сервис на связи, проверка в {hb[11:16]}.")
    if v["plan"]:
        L.append(view.plan_summary(v["plan"]))
        nl = _next_line(v)
        if nl: L.append(nl)
    else:
        L.append("Плана на сегодня пока нет, он составляется в 10:00 по Москве.")
    L += ["", f"<b>Расчеты по матчам {dm(today)}</b>", *view.day_activity(today, store.load_bets())]
    bh = store.jload(store.root() / "bot_health.json", None)
    if bh and bh.get("ok_at"):
        L.append(f"Кнопки бота: нет связи с Telegram с {bh['ok_at'][11:16]}, сервис пробует снова каждую минуту." if bh.get("error")
                 else f"Кнопки бота: на связи, последний опрос в {bh['ok_at'][11:16]}.")
    runs = [r for r in store.last_runs(30) if r.get("kind") in ("tick", "morning", "alert", "settle")][:6]
    if runs: L += ["", "<b>Последние запуски</b>"]
    for r in runs:
        t = f"{dm(r['ts'][:10])} {r['ts'][11:16]}"
        if r["kind"] == "tick":
            if r.get("idle"):
                L.append(f"{t} Снимки: задач нет")
                continue
            parts = [f"{view.MODE_RU.get(x.get('mode'), '')}{x.get('n', '')} {'готов' if x.get('status') == 'ok' else x.get('note') or x.get('status')}"
                     + (f", ставок {x['bets']}" if x.get("bets") is not None else "") for x in r.get("results", [])]
            L.append(f"{t} Снимки: {esc('; '.join(parts))}" + (" (сбой запуска)" if r.get("error") else ""))
        elif r["kind"] == "settle":
            L.append(f"{t} {esc(view.settlement_text(r))}")
        elif r["kind"] == "morning":
            L.append(f"{t} Утро: рассчитано записей {r.get('settled', 0)}, в плане матчей {r.get('planned', 0)}" + (" (сбой запуска)" if r.get("error") else ""))
        else:
            L.append(f"{t} Сбой: {esc(str(r.get('text', ''))[:160])}")
    kb = [[("⚽ Матчи дня", "day")], [("🔄 Обновить", "st"), MENU_ROW]]
    if settings.site_url(): kb.insert(1, [("Подробности на сайте", settings.site_url() + "/status")])
    return "\n".join(L), kb

def _day_title(d): return (store.load_day(d)[0] or {}).get("title", dm(d))

def reports(now, args):
    real = [b for b in store.load_bets() if b.get("bank")]
    rd = store.root() / "reports"
    days = {b["day"] for b in real} | ({p.stem for p in rd.glob("*.md") if DAY_RE.match(p.stem)} if rd.exists() else set())
    kb = []
    for d in sorted(days, reverse=True)[:10]:
        pr = sum(b.get("profit", 0) for b in real if b["day"] == d and b.get("result"))
        kb.append([(f"{mark(pr)} {_day_title(d)}  {fmt_money(pr)}", f"rep:{d}")])
    text = "<b>Отчеты</b>\n" + ("Выбери день: в подписи итог по банку." if kb else "Отчетов пока нет. Первый появится в 10:00 на следующий день после первых ставок.")
    return text, kb + [[("💰 Банк", "bank"), MENU_ROW]]

def report(now, args):
    d = args[0] if args and DAY_RE.match(args[0]) else ""
    real = [b for b in store.load_bets() if b["day"] == d and b.get("bank")]
    back = [[("‹ Отчеты", "reps"), MENU_ROW]]
    if not d or (not real and store.load_day(d)[0] is None):
        return "Отчета за этот день нет.", back
    done = [b for b in real if b.get("result")]
    L = [f"<b>Отчет за {esc(_day_title(d))}</b>",
         f"Итог дня: {fmt_money(sum(b.get('profit', 0) for b in done))}, ставок {len(real)}, выигрышей {sum(b['result'] == 'выигрыш' for b in done)}."]
    if len(real) > len(done): L.append(f"Не рассчитано: {len(real) - len(done)}, ждем подтвержденный результат ESPN.")
    for b in real[:15]:
        head = f"{ICON.get(b['result'], '•')} <b>{fmt_money(b.get('profit', 0))}</b>" if b.get("result") else "⏳"
        L += ["", f"{head}  {esc(b['label'])} за {odds(b['odds'])}", f"<i>{esc(b['match'])}" + (f", счет {esc(b['score'])}" if b.get("score") else "") + "</i>"]
    if len(real) > 15: L += ["", f"И еще {len(real) - 15}: полный список на сайте."]
    kb = []
    if settings.site_url() and (store.root() / "reports" / f"{d}.md").exists():
        kb.append([("Полный отчет на сайте", f"{settings.site_url()}/reports/{d}")])
    return "\n".join(L), kb + back

SCREENS = {"home": home, "help": help_, "top": top, "bad": bad, "day": day, "m": match, "bets": bets, "bank": bank, "tac": tactics, "st": status,
           "reps": reports, "rep": report}

def render(route, now=None):
    now = now or settings.now_msk()
    parts = (route or "home").split(":")
    text, kb = SCREENS.get(parts[0], home)(now, parts[1:])
    return f"{text}\n\n<i>Обновлено в {now:%H:%M:%S}</i>", kb
