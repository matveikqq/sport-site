"""Отчеты: день, период, статистика по тактикам и группам рынков."""
from datetime import date, timedelta

from .. import store
from .bank import bank_state, all_books, book_short
from .why import why_lost

TACTICS = {"T1": "T1 Основа", "T2": "T2 Мягкий порог", "T3": "T3 Длинные коэф.", "T4": "T4 Движение рынка", "T5": "T5 Контроль (вне банка)",
           "В1": "В1 Вероятный исход", "В2": "В2 Надежная", "В3": "В3 Движение рынка", "С2": "С2 От прогноза"}
GROUPS = {"main": "1X2 и двойной шанс", "line": "тоталы, форы, обе забьют", "half": "рынки таймов", "exotic": "экзотика"}
NOTE = "Ставки виртуальные, это не финансовая консультация."

def fmt_money(x): return f"{x:+,.0f}".replace(",", " ")
def pct(x, nd=1): return "—" if x is None else f"{x*100:+.{nd}f}%"

def _stats(ident, name, xs):
    n = len(xs)
    if not n: return dict(id=ident, name=name, n=0, w=0, p=0, l=0, profit=0, roi=None, ev=None, clv=None, clv_n=0)
    pr = sum(b.get("paper_profit", 0) for b in xs); w = sum(b["result"] == "выигрыш" for b in xs); p = sum(b["result"] == "возврат" for b in xs)
    clv = [b["clv_fair"] for b in xs if b.get("clv_fair") is not None]
    return dict(id=ident, name=name, n=n, w=w, p=p, l=n - w - p, profit=pr, roi=pr / (1000 * n), ev=sum(b["ev"] for b in xs) / n,
                clv=(sum(clv) / len(clv)) if clv else None, clv_n=len(clv))

def tactic_stats(bets):
    has = lambda b, t: any(x == t or x.startswith(t + ":") for x in b["tactics"])   # «С2:П1» считается за С2
    return [_stats(t, nm, [b for b in bets if has(b, t) and b.get("result")]) for t, nm in TACTICS.items()]

def book_stats(bets, cfg):
    """Сравнение способов: итоги всех рассчитанных ставок способа (на 1000) плюс состояние его банка."""
    out = []
    for bk in all_books(bets, cfg):
        xs = [b for b in bets if b.get("book") == bk["id"] and b.get("result")]
        bank_n = sum(1 for b in xs if b.get("bank"))
        out.append(dict(_stats(bk["id"], bk["name"], xs), short=bk["short"], bank=bk, balance=bk["balance"],
                        bank_n=bank_n, paper_n=len(xs) - bank_n))
    return out

def bank_book_stats(bets, cfg):
    """Статистика только по реальным ставкам банка (bank=True): честный ROI = profit / stake."""
    out = []
    for bk in all_books(bets, cfg):
        xs = [b for b in bets if b.get("book") == bk["id"] and b.get("bank") and b.get("result")]
        n = len(xs)
        if not n:
            st = dict(id=bk["id"], name=bk["name"], n=0, w=0, p=0, l=0, profit=0, roi=None, ev=None, clv=None, clv_n=0)
        else:
            pr = sum(b.get("profit", 0) for b in xs)
            staked = sum(b.get("stake", 0) for b in xs)
            w = sum(b["result"] == "выигрыш" for b in xs)
            p = sum(b["result"] == "возврат" for b in xs)
            clv = [b["clv_fair"] for b in xs if b.get("clv_fair") is not None]
            st = dict(id=bk["id"], name=bk["name"], n=n, w=w, p=p, l=n - w - p, profit=pr,
                      roi=(pr / staked) if staked else None,
                      ev=sum(b["ev"] for b in xs) / n,
                      clv=(sum(clv) / len(clv)) if clv else None, clv_n=len(clv))
        out.append(dict(st, short=bk["short"], bank=bk, balance=bk["balance"]))
    return out

def books_line(bets, cfg, day_key=None, as_of_day=None):
    """«С1: день +1 100, банк 11 100; С2: …» — для отчетов и утреннего сообщения.
    Если задан as_of_day, остатки банков считаются по матчам до этой даты включительно."""
    src = [b for b in bets if (b.get("day") or "") <= as_of_day] if as_of_day else bets
    out = []
    for bk in all_books(src, cfg):
        day = sum(b.get("profit", 0) for b in src if b.get("book") == bk["id"] and b.get("bank") and b.get("result") and b["day"] == day_key)
        out.append((f"{bk['short']}: день {fmt_money(day)}, " if day_key else f"{bk['short']}: ") + f"банк {bk['balance']:,.0f}".replace(",", " "))
    return "; ".join(out)

def group_stats(bets):
    return [_stats(g, nm, [b for b in bets if b["grp"] == g and b.get("result") and not b.get("control")]) for g, nm in GROUPS.items()]

def calibration_stats(bets):
    """Оценка качества прогнозов: ожидаемые вероятности vs фактические исходы раздельно по выборкам и видам спорта."""
    def _sp(b): return "nba" if b.get("sport") == "nba" or str(b.get("espn", "")).startswith("nba:") else "football"
    groups = [
        ("bank", "Банковские ставки", lambda b: bool(b.get("bank"))),
        ("clean", "К0 Контроль (разрешенные рынки)", lambda b: b.get("control_kind") == "clean" or "К0" in (b.get("tactics") or [])),
        ("t5", "T5 Контроль (все рынки)", lambda b: bool(b.get("control")) and b.get("control_kind") != "clean" and "К0" not in (b.get("tactics") or [])),
    ]
    out = []
    for gid, gname, pred in groups:
        for sp, sp_name in (("football", "Футбол"), ("nba", "НБА")):
            all_xs = [b for b in bets if pred(b) and _sp(b) == sp and b.get("source") != "manual_restore" and b.get("push") is not None]
            done = [b for b in all_xs if b.get("result")]
            open_n = len(all_xs) - len(done)
            if not done and not open_n: continue
            n = len(done)
            exp_w = sum(b.get("p") or 0 for b in done)
            exp_p = sum(b.get("push") or 0 for b in done)
            exp_l = sum(max(0.0, 1.0 - (b.get("p") or 0) - (b.get("push") or 0)) for b in done)
            act_w = sum(1 for b in done if b["result"] == "выигрыш")
            act_p = sum(1 for b in done if b["result"] == "возврат")
            act_l = sum(1 for b in done if b["result"] == "проигрыш")
            out.append(dict(
                group=gid, group_name=gname, sport=sp, sport_name=sp_name,
                n=n, open=open_n,
                exp_w=round(exp_w, 2), exp_p=round(exp_p, 2), exp_l=round(exp_l, 2),
                act_w=act_w, act_p=act_p, act_l=act_l,
                avg_p=(exp_w / n) if n else None,
                act_rate=(act_w / n) if n else None,
            ))
    return out

def _tactic_table(bets):
    out = ["| Тактика | Ставок | Выигр./возвр./проигр. | Прибыль на 1000 | ROI | Ср. перевес | Ср. обгон закрытия |", "|---|---|---|---|---|---|---|"]
    stats = tactic_stats(bets)
    clean = [b for b in bets if b.get("control_kind") == "clean" or "К0" in (b.get("tactics") or [])]
    if clean:
        stats.append(_stats("К0", "К0 Контроль (разрешенные рынки, вне банка)", [b for b in clean if b.get("result")]))
    for s in stats:
        if not s["n"]: out.append(f"| {s['name']} | 0 | — | — | — | — | — |"); continue
        out.append(f"| {s['name']} | {s['n']} | {s['w']}/{s['p']}/{s['l']} | {fmt_money(s['profit'])} | {pct(s['roi'])} | {pct(s['ev'])} | {pct(s['clv'])} ({s['clv_n']}) |")
    return out

def _group_table(bets):
    out = ["| Группа рынков | Ставок | Прибыль на 1000 | Ср. обгон закрытия |", "|---|---|---|---|"]
    for s in group_stats(bets):
        if s["n"]: out.append(f"| {s['name']} | {s['n']} | {fmt_money(s['profit'])} | {pct(s['clv'])} ({s['clv_n']}) |")
    return out

def _write(name, lines):
    md = "\n".join(lines) + "\n"
    p = store.root() / "reports" / f"{name}.md"; p.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(p) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: f.write(md)
    import os; os.replace(tmp, p)
    return md

def day_summary(day_key, bets=None, cfg=None):
    bets = store.load_bets() if bets is None else bets; cfg = cfg or store.load_cfg()
    real = [b for b in bets if b["day"] == day_key and b.get("bank")]
    return dict(profit=sum(b.get("profit", 0) for b in real if b.get("result")), n=len(real),
                open=len([b for b in real if not b.get("result")]), bank=bank_state(bets, cfg))

def day_report(day_key):
    day, st = store.load_day(day_key); bets = store.load_bets(); cfg = store.load_cfg()
    day = day or {"title": day_key, "matches": []}
    bs = [b for b in bets if b["day"] == day_key]
    real = [b for b in bs if b.get("bank")]; paper = [b for b in bs if not b.get("bank") and not b.get("control")]
    sm = day_summary(day_key, bets, cfg); bank = sm["bank"]
    L = [f"# Отчет за {day['title']}", "",
         f"Матчей в плане: {len(day['matches'])}; снимков Б: {len(st['B'])}; закрытий В: {len(st['V'])}.",
         f"**Итог дня по банку: {fmt_money(sm['profit'])}** (ставок из банка {len(real)}, по {cfg['stake']}). Банк: {bank['balance']:.0f} "
         f"(старт {bank['start']}" + (f", пополнения {bank['topups']}" if bank["topups"] else "") + f"), в игре {bank['open_stakes']}.", ""]
    score = {}
    for b in bs:
        if b.get("score"): score[b["n"]] = b["score"]
    L += ["## Матчи", "", "| # | Матч | Начало | Счет (1т / итог) | Ставок |", "|---|---|---|---|---|"]
    for m in day["matches"]:
        L.append(f"| {m['n']} | {m['match']} ({m['league']}) | {m['time']} | {score.get(m['n'], '—')} | {len([b for b in real if b['n'] == m['n']])} |")
    L += ["", "## Ставки из банка", "", "| Матч | Рынок | Коэф. | Перевес | Тактики | Закрытие Winline | Обгон закрытия | Исход | Прибыль |", "|---|---|---|---|---|---|---|---|---|"]
    for b in real:
        L.append(f"| {b['match']} | {b['label']} | {b['odds']} | {pct(b['ev'])} | {', '.join(b['tactics'])} | {b.get('close_odds', '—')} | "
                 f"{pct(b.get('clv_fair'))} | {b.get('result') or 'не рассчитана'} | {fmt_money(b.get('profit', 0)) if b.get('result') else '—'} |")
    if not real: L.append("| — | ставок не было | | | | | | | |")
    lost = [(b, why_lost(b)) for b in real if b.get("result") == "проигрыш"]
    if lost:
        L += ["", "## Почему не зашли", "",
              "Обгон закрытия: насколько наш коэффициент лучше того, что дал Winline перед самым началом матча. "
              "Плюс значит, что рынок к старту согласился с нами, минус значит, что рынок оценил исход ниже нас."]
        for b, w in lost:
            sh = book_short(b.get("book"), cfg)
            book = f"{sh}, " if sh else ""
            L += ["", f"**{b['match']}: {b['label']} за {b['odds']}** ({book}{fmt_money(b.get('profit', 0))})"]
            if w:
                if w["need"]: L.append(f"Что нужно было: {w['need']}.")
                L += [f"Что случилось: {w['fact']}"] + ([f"Почему: {w['why']}"] if w["why"] else []) + [f"**Вывод: {w['verdict']}**"]
    if cfg.get("books"):   # с двумя способами итог старого банка ничего не говорит о дне
        done_n = len([b for b in real if b.get("result")])
        open_note = f", еще {sm['open']} ждут расчета" if sm["open"] else ""
        L[3] = (f"**Итог дня: {fmt_money(sm['profit'])}** (рассчитано {done_n} из {len(real)}{open_note}, по {cfg['stake']}). "
                f"По способам на конец дня: {books_line(bets, cfg, day_key, as_of_day=day_key)}.")
    if paper:
        L += ["", f"Бумажные (банк закончился или лимит дня): {len(paper)}, результат на 1000: {fmt_money(sum(b.get('paper_profit', 0) for b in paper if b.get('result')))}."]
    from .. import view
    fn = view.day_funnel(day_key)
    if fn:
        L += ["", "## Путь от расписания до ставки", "", "| Спорт | ESPN | На Winline | Лиги | В плане | Есть Б | Без Б | С меткой | В банк |", "|---|---|---|---|---|---|---|---|---|"]
        for r in fn:
            fmt = lambda v: "—" if v is None else str(v)
            L.append(f"| {r['label']} | {fmt(r['espn'])} | {fmt(r['matched'])} | {fmt(r['allowed'])} | {r['planned']} | {r['b_done']} | {r['b_missed']} | {r['candidates']} | {r['bank_bets']} |")
    L += ["", "## Тактики (за день, на 1000 за ставку)", ""] + _tactic_table(bs) + ["", "## Группы рынков", ""] + _group_table(bs)
    if sm["open"]:
        no_b = [b for b in real if not b.get("result") and str(b["n"]) not in (st.get("B") or {})]
        if no_b:
            L += ["", f"Не рассчитано: {sm['open']} ставок (у {len(no_b)} отсутствует снимок Б — требуется проверка/резервный расчет)."]
        else:
            L += ["", f"Не рассчитано: {sm['open']} ставок (ждем подтвержденный счет ESPN)."]
    L += ["", NOTE]
    return _write(day_key, L)

def _calendar_row(day_key, entries):
    """Покрытие плана независимо от наличия ставок. В прибыль входят только расчеты банков."""
    plan, state = store.load_day(day_key)
    title = (plan or {}).get("title") or day_key
    matches = (plan or {}).get("matches") or []
    planned = {str(m["n"]) for m in matches if not m.get("skip")}
    snapshots = state.get("B") or {}
    captured = planned.intersection(snapshots)
    bank = [b for b in entries if b.get("bank")]
    done = [b for b in bank if b.get("result")]
    waiting = len(bank) - len(done)
    notes = []
    if plan is None:
        notes.append("Нет файла плана")
    elif not matches:
        notes.append("План пуст" if not plan.get("retry") else "План не получен")
    elif not planned:
        notes.append("Все матчи исключены")
    elif not captured:
        notes.append("Нет снимков Б")
    elif len(captured) < len(planned):
        notes.append("Не все снимки Б")
    if waiting:
        notes.append(f"Ждут расчета: {waiting}")
    if not bank and captured:
        if any(not b.get("control") for b in entries):
            notes.append("Отбор вне банка")
        elif any((snapshots[n] or {}).get("picks") for n in captured):
            notes.append("Нет записей по отбору")
        else:
            notes.append("Отбор не пройден")
    status = "; ".join(notes) or "Рассчитано"
    coverage = f"{len(captured)}/{len(planned)}" if planned else "—"
    wins = sum(b["result"] == "выигрыш" for b in done)
    profit = fmt_money(sum(b["profit"] for b in done)) if done else "—"
    return f"| {title} | {status} | {coverage} | {len(done)} | {wins} | {profit} |"

def _distance_table(all_bets, cfg, target=100):
    """Статус дистанции по 4 банкам: закрыто ставок, средний CLV модели и Winline, хватает ли выборки."""
    bks = all_books(all_bets, cfg)
    if not bks: return []
    out = ["", "## Статус дистанции (вся история банков)", "",
           f"| Банк | Закрыто / цель {target} | Ср. CLV модели | Ср. CLV Winline | Выборка |",
           "|---|---|---|---|---|"]
    for bk in bks:
        xs = [b for b in all_bets if b.get("book") == bk["id"] and b.get("bank") and b.get("result")]
        n = len(xs)
        cf = [b["clv_fair"] for b in xs if b.get("clv_fair") is not None]
        cw = [b["clv_wl"] for b in xs if b.get("clv_wl") is not None]
        cf_s = f"{pct(sum(cf) / len(cf))} ({len(cf)})" if cf else "—"
        cw_s = f"{pct(sum(cw) / len(cw))} ({len(cw)})" if cw else "—"
        stage = f"достаточно ({target}+)" if n >= target else ("предварительно (50+)" if n >= 50 else "копим дистанцию")
        out.append(f"| {bk['name']} | {n} / {target} | {cf_s} | {cw_s} | {stage} |")
    return out


def check_integrity(day_keys=None):
    """Сверка целостности журнала ставок и планов за выбранные дни (по умолчанию последние 3 дня)."""
    bets = store.load_bets()
    issues = []
    seen_ids = set()
    for b in bets:
        bid = b.get("id")
        if bid in seen_ids:
            issues.append(f"дубль ID ставки: {bid}")
        seen_ids.add(bid)
    days = list(day_keys) if day_keys is not None else store.list_days()[-3:]
    for dk in days:
        plan, st = store.load_day(dk)
        by_n = {str(m["n"]): m for m in (plan or {}).get("matches") or []}
        b_snaps = st.get("B") or {}
        for b in bets:
            if b.get("day") != dk or not b.get("bank"): continue
            n = str(b.get("n"))
            m = by_n.get(n)
            if not m:
                issues.append(f"{dk} #{n}: банковская ставка без матча в day.json ({b.get('id')})")
                continue
            if b.get("espn") and m.get("espn") and b["espn"] != m["espn"]:
                issues.append(f"{dk} #{n}: не совпадает ESPN ID ({b['espn']} != {m['espn']})")
            if n not in b_snaps and b.get("source") != "manual_restore":
                issues.append(f"{dk} #{n}: нет снимка Б и нет пометки manual_restore ({b.get('id')})")
    return {"ok": not issues, "issues": issues, "checked_days": days}


def period_report(start, end, title, name):
    """Итог за дни от start до end включительно (ключи ГГГГ-ММ-ДД)."""
    all_bets = store.load_bets(); cfg = store.load_cfg()
    bets = [b for b in all_bets if start <= b["day"] <= end]
    as_of_bets = [b for b in all_bets if b["day"] <= end]
    real = [b for b in bets if b.get("bank") and b.get("result")]
    total = sum(b["profit"] for b in real); bank = bank_state(as_of_bets, cfg)
    if cfg.get("books"):
        has_arch = any(b.get("bank") and not b.get("book") for b in as_of_bets)
        arch = f" Архив до 16 ноября: {bank['balance']:.0f}." if has_arch else ""
        period_books = books_line(all_bets, cfg, as_of_day=end)
        now_books = books_line(all_bets, cfg)
        now_tail = f" Сейчас: {now_books}." if now_books != period_books else ""
        head = f"**Прибыль за период: {fmt_money(total)}** (ставок из банков {len(real)}). По способам на конец периода ({end}): {period_books}.{now_tail}{arch}"
    else:
        head = f"**Прибыль за период: {fmt_money(total)}** (ставок из банка {len(real)}). Банк на конец периода: {bank['balance']:.0f} (старт {bank['start']}, пополнения {bank['topups']})."
    L = [f"# {title}", "", head, "", "## По дням", "",
         "Б / план — матчи со снимком Б из всех запланированных. Контрольные записи не меняют банки.",
         "", "| День | Статус | Б / план | Рассчитано из банка | Выигрышей | Прибыль |", "|---|---|---|---|---|---|"]
    by_day = {}
    for bet in bets:
        by_day.setdefault(bet["day"], []).append(bet)
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    for offset in range((last - first).days + 1):
        key = (first + timedelta(days=offset)).isoformat()
        L.append(_calendar_row(key, by_day.get(key, [])))
    L += ["", "## Тактики", ""] + _tactic_table(bets) + ["", "## Группы рынков", ""] + _group_table(bets)
    L += _distance_table(all_bets, cfg)
    L += ["", "Небольшая выборка: прибыль за неделю во многом случайна, надежнее смотреть на обгон закрытия.", "", NOTE]
    return _write(name, L)
