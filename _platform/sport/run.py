"""Запуски сервиса.
  python -m sport.run tick [--dry]      снимки, которые пора делать (каждые 5 минут)
  python -m sport.run tick --closing-only  промежуточный проход только для В, без ставок
  python -m sport.run settle [--dry]    расчет завершившихся матчей и сообщение по каждому (каждые 5 минут, и ночью)
  python -m sport.run morning [--dry]   расчет вчерашних ставок, отчет, план на сегодня (10:00)
  python -m sport.run probe <url>       проверка чтения страницы матча
  python -m sport.run bot [--seconds N] принимать нажатия кнопок в Telegram (из cron раз в минуту)
  python -m sport.run botsetup          разовая настройка меню бота
  python -m sport.run chatid | testmsg  настройка Telegram
"""
import datetime, os, shutil, sys, time, traceback
from collections import Counter
from contextlib import contextmanager
from . import notify, settings, store
from .core import espn, report
from .core.settle import settle_open
from .core.snap import snap_match
from .core.windows import due, mins, last_try

LOCK_STALE_MIN = 20
MODE_RU = {"A": "А", "B": "Б", "V": "В"}
MISSED_RU = {"A": "Не страшно: главный снимок Б еще впереди.",
             "B": "Ставок по матчу не будет."}
MISSED_MANY_RU = {"A": "Не страшно: главные снимки Б еще впереди.",
                  "B": "Ставок по этим матчам не будет."}

def _closing_counts(day_key):
    """Только виртуальные банки. В picks бывают и записи без списания."""
    try:
        return Counter(str(b["n"]) for b in _bank_bets(store.load_bets()) if b["day"] == day_key)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None  # Не выдаём ошибку журнала за ноль ставок.

def _missed_alerts(missed, tag, day_key):
    """Пропущенные снимки одного круга: одно сообщение на снимок и причину, сколько бы матчей ни было.
    Пауза 30 минут между сбоями тут не действует: пропуск снимка Б значит, что ставок не будет."""
    from .markets import _plural
    groups = {}
    for x in missed: groups.setdefault((x["mode"], x["why"]), []).append(x)
    counts = _closing_counts(day_key) if any(mode == "V" for mode, _ in groups) else None
    for (mode, why), xs in groups.items():
        tries = max(x["tries"] for x in xs)
        titles = [x["title"] for x in xs]
        if mode != "V":
            tail = (MISSED_RU if len(xs) == 1 else MISSED_MANY_RU)[mode]
        elif counts is None:
            tail = "Не удалось проверить журнал виртуальных ставок. Сравнение с линией закрытия недоступно."
        else:
            numbers = [counts[str(x["n"])] for x in xs]
            if len(xs) > 1:
                titles = [f"{title} [в банках: {count}]" for title, count in zip(titles, numbers)]
            total = sum(numbers)
            tail = (f"Виртуальных ставок: {total}. Пропуск не влияет на их расчёт, но сравнения с линией закрытия не будет."
                    if total else "Виртуальных ставок нет. Сравнение с линией закрытия недоступно.")
        if len(xs) == 1:
            text = f"{tag}{titles[0]}, снимок {MODE_RU[mode]} пропущен: {why}. Попыток в окне: {tries}. {tail}"
        else:
            names = "; ".join(titles)
            text = (f"{tag}снимок {MODE_RU[mode]} пропущен у {len(xs)} {_plural(len(xs), 'матча', 'матчей', 'матчей')}: {names}. "
                    f"Причина: {why}. Попыток в окне: {tries}. {tail}")
        notify.alert(text, force=True)

# ---------- блокировка и сухой режим ----------
def _acquire(wait_s=0):
    p = store.root() / "lock"; p.parent.mkdir(parents=True, exist_ok=True); t0 = time.time()
    while True:
        if not p.exists() or time.time() - p.stat().st_mtime > LOCK_STALE_MIN * 60:
            p.write_text(str(os.getpid())); return True
        if time.time() - t0 >= wait_s: return False
        time.sleep(15)

def _release():
    try: (store.root() / "lock").unlink()
    except FileNotFoundError: pass

@contextmanager
def _mode(dry, day_key):
    """В сухом режиме все пишется в <данные>/dry, а сообщения помечаются."""
    if not dry: yield ""; return
    base = settings.data_dir(); dd = base / "dry"; dd.mkdir(parents=True, exist_ok=True)
    for name in ("config.json", "teams.json"):
        if (base / name).exists() and not (dd / name).exists(): shutil.copy(base / name, dd / name)
    src, dst = base / "days" / day_key / "day.json", dd / "days" / day_key / "day.json"
    if src.exists() and not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy(src, dst)
    old = os.environ.get("SPORT_DATA"); os.environ["SPORT_DATA"] = str(dd)
    try: yield "СУХОЙ. "
    finally:
        if old is None: os.environ.pop("SPORT_DATA", None)
        else: os.environ["SPORT_DATA"] = old

# ---------- чтение Winline ----------
def _winline_mode():
    return (os.environ.get("SPORT_WINLINE_MODE") or "auto").strip().lower()

def _has_chromium():
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except Exception:
        return False

def _alert_protocol_change(err, fallback_used=False):
    tail = (
        "Временно переключился на браузер, нужно обновить winline_ws.py."
        if fallback_used
        else "Снимки без браузера остановлены, чтобы не записать битые кэфы. Нужно обновить winline_ws.py или включить резерв на Mac."
    )
    notify.alert(f"Бинарный протокол Winline изменился ({err}). {tail}"[:350])

@contextmanager
def browser_reader():
    mode = _winline_mode()
    if mode != "browser":
        from .collector.winline_ws import WinlineWSClient, ProtocolError
        try:
            with WinlineWSClient() as cl:
                cl.ensure_loaded()
                def read_ws(url):
                    try:
                        return cl.read_match(url)
                    except ProtocolError as e:
                        _alert_protocol_change(e, fallback_used=False)
                        raise
                yield read_ws
                return
        except ProtocolError as e:
            if mode == "auto" and _has_chromium():
                _alert_protocol_change(e, fallback_used=True)
            else:
                _alert_protocol_change(e, fallback_used=False)
                raise
    from .collector.browser import open_browser
    from .collector.winline import read_match
    with open_browser() as page:
        n = [0]
        def read(url):
            if n[0]: page.wait_for_timeout(2500)
            n[0] += 1
            return read_match(page, url)
        yield read

def browser_plan(day_key, espn_list, now_time=None):
    from .matching.plan import build_day
    cfg = store.load_cfg()
    allow_empty = _morning_fails_count(day_key) >= MORNING_ALERT_AFTER - 1
    mode = _winline_mode()
    if mode != "browser":
        from .collector.winline_ws import WinlineWSClient, canonical_url, ProtocolError
        try:
            with WinlineWSClient() as cl:
                cards = cl.list_all()
                if any(e.get("sport") == "nba" for e in espn_list):
                    try:
                        cards = cards + cl.list_nba()
                    except Exception as e:
                        store.log_run("plan_warn", {"day": day_key, "stage": "list_nba", "error": f"{type(e).__name__}: {e}"[:200]})
                return build_day(day_key, espn_list, cards,
                                 url_fn=lambda slug, i: canonical_url(i),
                                 limit=cfg.get("plan_limit", 10), leagues=cfg.get("top_only", False),
                                 allow_empty=allow_empty, now_time=now_time)
        except ProtocolError as e:
            if mode == "auto" and _has_chromium():
                _alert_protocol_change(e, fallback_used=True)
            else:
                _alert_protocol_change(e, fallback_used=False)
                raise
    from .collector.browser import open_browser
    from .collector.winline import list_all, list_nba, match_url, ROOT, ROOT_NBA
    with open_browser() as page:
        cards = list_all(page)
        nba_ids = set()
        if any(e.get("sport") == "nba" for e in espn_list):
            try:
                nc = list_nba(page)
                nba_ids = {c["id"] for c in nc}
                cards = cards + nc
            except Exception:
                pass
        # На первых двух попытках не сохраняем пустой план, если на Winline вообще ничего не нашлось:
        # при старте Mac линия могла еще не подгрузиться, повтор через 5 минут соберет матчи.
        return build_day(day_key, espn_list, cards,
                         url_fn=lambda slug, i: match_url(page, i, root=ROOT_NBA if i in nba_ids else ROOT),
                         limit=cfg.get("plan_limit", 10), leagues=cfg.get("top_only", False),
                         allow_empty=allow_empty, now_time=now_time)

def browser_plan_nba(day_key, espn_list):
    from .matching.plan import build_day
    cfg = store.load_cfg()
    mode = _winline_mode()
    if mode != "browser":
        from .collector.winline_ws import WinlineWSClient, canonical_url, ProtocolError
        try:
            with WinlineWSClient() as cl:
                cards = cl.list_nba()
                return build_day(day_key, espn_list, cards, url_fn=lambda slug, i: canonical_url(i),
                                 limit=cfg.get("nba_limit", 8), leagues=True, hmin="00:00", hmax="08:30", nba_only=True)
        except ProtocolError as e:
            if mode == "auto" and _has_chromium():
                _alert_protocol_change(e, fallback_used=True)
            else:
                _alert_protocol_change(e, fallback_used=False)
                raise
    from .collector.browser import open_browser
    from .collector.winline import list_nba, match_url, ROOT_NBA
    with open_browser() as page:
        cards = list_nba(page)
        return build_day(day_key, espn_list, cards, url_fn=lambda slug, i: match_url(page, i, root=ROOT_NBA),
                         limit=cfg.get("nba_limit", 8), leagues=True, hmin="00:00", hmax="08:30", nba_only=True)

# ---------- снимки ----------
def _read_closing(m, day_key, read, clock):
    # Очередь матчей и само чтение могут пересечь старт. Проверяем обе границы по МСК.
    def before(at):
        return at.strftime("%Y-%m-%d") == day_key and mins(at.strftime("%H:%M")) < mins(m["time"])
    at = clock()
    if before(at):
        wl = read(m["url"])
        at = clock()
        if before(at): return wl, at
    return {"ok": False, "error": "прематчевое окно закрылось до завершения чтения"}, at

def _check_missed_b_windows(day_key, now, tag):
    """Проверяет закрытые окна Б за сегодня и вчера: если Б пропущен целиком, шлет одно предупреждение."""
    from .core.windows import WIN
    now_min = mins(now.strftime("%H:%M"))
    yday = (now.date() - datetime.timedelta(days=1)).isoformat()
    bets_by_dn = {}
    for b in store.load_bets():
        if b.get("bank"):
            bets_by_dn.setdefault((b.get("day"), str(b.get("n"))), []).append(b)
    newly_missed = []
    for dk, is_today in ((yday, False), (day_key, True)):
        plan, st = store.load_day(dk)
        if not plan or not plan.get("matches"): continue
        fails_p = store.day_dir(dk) / "fails.json"
        fails = store.jload(fails_p, {})
        changed = False
        for m in plan["matches"]:
            if m.get("skip"): continue
            n = str(m["n"])
            if n in (st.get("B") or {}): continue
            if is_today and mins(m["time"]) - now_min > WIN["B"][0]: continue
            wk = f"B{n}_closed_warned"
            if fails.get(wk) or fails.get(f"B{n}_warned"): continue
            fails[wk] = 1
            changed = True
            has_bet = bool(bets_by_dn.get((dk, n)))
            note = "есть запись в банке без снимка Б" if has_bet else "окно Б закрылось без снимка"
            newly_missed.append(dict(day=dk, n=m["n"], title=f"{m['match']} ({m['time']})", note=note))
        if changed:
            store.jsave(fails_p, fails)
    if newly_missed:
        store.log_run("missed_b", {"items": newly_missed})
        lines = [f"• {x['day']} {x['title']} — {x['note']}" for x in newly_missed]
        notify.alert(f"{tag}пропущено окно Б ({len(newly_missed)}):\n" + "\n".join(lines), now=now, force=True)
    return newly_missed

def tick(now=None, dry=False, read_factory=None, ref_fn=None, closing_only=False):
    from .core.windows import WIN
    clock = settings.now_msk if now is None else lambda: now
    now = now or clock(); day_key, tm = now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
    with _mode(dry, day_key) as tag:
        day, st = store.load_day(day_key)
        d = due(day, st, mins(tm))
        if closing_only:
            if not d["V"]: return
            d["A"] = []; d["B"] = []
        else:
            store.root().mkdir(parents=True, exist_ok=True)
            (store.root() / "heartbeat").write_text(now.strftime("%Y-%m-%d %H:%M:%S"))
            if not any(d.values()):
                _check_missed_b_windows(day_key, now, tag)
                store.log_run("tick", {"idle": True})
                return
        if not _acquire(): return
        results = []; missed = []
        try:
            by_n = {m["n"]: m for m in day["matches"]}
            fails_p = store.day_dir(day_key) / "fails.json"; fails = store.jload(fails_p, {})
            with (read_factory or browser_reader)() as read:
                for mode in "VBA":
                    for n in d[mode]:
                        m = by_n[n]
                        wl = None; at = now
                        try:
                            if mode == "V":
                                wl, at = _read_closing(m, day_key, read, clock)
                                esp = (ref_fn or espn.ref)([m["espn"]]).get(m["espn"]) if (wl and wl.get("ok") and not wl.get("live")) else None
                                r = snap_match(mode, day_key, m, wl, esp, at.strftime("%H:%M"))
                            else:
                                wl = read(m["url"])
                                at = clock()
                                if mode == "B" and (at.strftime("%Y-%m-%d") != day_key or mins(m["time"]) - mins(at.strftime("%H:%M")) <= WIN["B"][0]):
                                    r = dict(status="unread", note=f"окно Б закрылось до завершения чтения ({at:%H:%M})", placed=[])
                                else:
                                    esp = (ref_fn or espn.ref)([m["espn"]]).get(m["espn"])
                                    r = snap_match(mode, day_key, m, wl, esp, at.strftime("%H:%M"))
                        except Exception as e:
                            r = dict(status="error", note=f"{type(e).__name__}: {e}"[:200], placed=[])
                        res = {"n": n, "mode": mode, "status": r["status"], "note": r["note"]}
                        if mode == "V":
                            res.update(checked_at=at.strftime("%Y-%m-%d %H:%M:%S"), kickoff=m["time"])
                        if mode == "B" and r["status"] == "ok": res["bets"] = len(r["placed"])
                        if r["status"] == "unread" and (wl or {}).get("error"): res["error"] = wl["error"][:400]
                        results.append(res)
                        k = f"{mode}{n}"; title = f"{m['match']} ({m['time']}), снимок {MODE_RU[mode]}"
                        if r["status"] == "unread" or (mode == "V" and r["status"] == "live"):
                            fails[k] = fails.get(k, 0) + 1
                            final = at.date() != now.date() or last_try(mode, m["time"], mins(at.strftime("%H:%M")))
                            if final and (mode != "V" or not fails.get(k + "_warned")):
                                why = r["note"]
                                if mode == "V":
                                    fails[k + "_warned"] = 1
                                    why = f"{at:%H:%M} МСК, " + why.removesuffix(" (возможно, уже начался)")
                                elif mode == "B":
                                    fails[k + "_warned"] = 1
                                missed.append(dict(mode=mode, n=n, title=f"{m['match']} ({m['time']})", tries=fails[k],
                                                   why=why))
                        else:
                            fails.pop(k, None)
                            if mode == "V" and r["status"] == "ok": fails.pop(k + "_warned", None)
                            if r["status"] in ("suspect", "error"): notify.alert(f"{tag}{title}: {r['note']}", now=now)
                        if r["placed"]:
                            notify.send(f"{tag}Б {at:%H:%M}\n" + "\n".join(notify.bet_line(b) for b in r["placed"]),
                                        buttons=[[("⚽ Матч", f"x:m:{day_key}:{n}"), ("🎯 Мои ставки", "x:bets")]])
            store.jsave(fails_p, fails)
            store.log_run("tick", {"results": results})
            _missed_alerts(missed, tag, day_key)
            if not closing_only:
                _check_missed_b_windows(day_key, clock(), tag)
            if not closing_only and results and not missed and all(r["status"] not in ("unread", "suspect", "error") for r in results):
                notify.clear_alerts()
            has_err = any(r["status"] == "error" for r in results) or any(x["mode"] == "B" for x in missed)
            return not has_err
        except Exception as e:
            store.log_run("tick", {"results": results, "error": traceback.format_exc()[-1500:]})
            notify.alert(f"{tag}запуск снимков упал: {type(e).__name__}: {e}"[:300], now=now)
            return False
        finally:
            _release()

# ---------- расчет сразу после матча ----------
def _bank_bets(bets): return [b for b in bets if b.get("bank") and not b.get("control")]

def _settlement_info(r):
    """Записи расчета, не число матчей. Контроль не относится к банку."""
    n_bank = len(_bank_bets(r["bets"]))
    n_control = sum(1 for b in r["bets"] if b.get("control"))
    return dict(settled=r["settled"], missing=r["missing"], settled_bank=n_bank,
                settled_control=n_control, settled_paper=r["settled"] - n_bank - n_control)

def settle(now=None, dry=False, score_fn=None):
    """Рассчитывает матчи, которые уже закончились, и шлет по сообщению на каждый матч с настоящими ставками."""
    now = now or settings.now_msk()
    with _mode(dry, now.strftime("%Y-%m-%d")) as tag:
        if not _acquire(wait_s=60): return
        info = {}
        try:
            r = settle_open(score_fn=score_fn, now=now)
            info = _settlement_info(r)
            if not r["settled"]:
                if r["missing"]: store.log_run("settle", info)
                return
            from .core.bank import all_books
            books = all_books(store.load_bets(), store.load_cfg())
            for g in notify._by_match(_bank_bets(r["bets"])):
                notify.send(tag + notify.match_result(g, books),
                            buttons=[[("⚽ Матч", f"x:m:{g[0]['day']}:{g[0]['n']}"), ("🎯 Мои ставки", "x:bets")]])
            store.log_run("settle", info)
            return True
        except Exception as e:
            store.log_run("settle", dict(info, error=traceback.format_exc()[-1500:]))
            notify.alert(f"{tag}расчет ставок упал: {type(e).__name__}: {e}"[:300], now=now)
            return False
        finally:
            _release()

# ---------- утро ----------
from .view import plural as _plural, empty_plan_text as _empty_plan_text

def _d(day_key): return datetime.date.fromisoformat(day_key)
def _span(a, b):
    M = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
    da, db = _d(a), _d(b)
    return f"{da.day}–{db.day} {M[db.month - 1]}" if da.month == db.month else f"{da.day} {M[da.month - 1]} – {db.day} {M[db.month - 1]}"

def morning(now=None, dry=False, scan_fn=None, plan_fn=None, score_fn=None):
    now = now or settings.now_msk(); today = now.date(); day_key = today.isoformat()
    yday = (today - datetime.timedelta(days=1)).isoformat()
    with _mode(dry, day_key) as tag:
        if not _acquire(wait_s=600):
            notify.alert(f"{tag}утренний запуск не дождался блокировки.", now=now); return
        info = {}
        try:
            cfg = store.load_cfg(); rep, plan, blocks = [], [], []
            st = settle_open(score_fn=score_fn); info.update(_settlement_info(st))
            from .core.bank import bank_state, all_books
            missed = _bank_bets(st["bets"])
            if missed:   # Mac спал, когда матчи закончились: включаем в общее утреннее сообщение
                blocks.append(notify.missed_summary(missed, all_books(store.load_bets(), cfg)))
            has_rep = store.load_day(yday)[0] is not None
            if has_rep:
                report.day_report(yday); sm = report.day_summary(yday)
                chk = report.check_integrity([yday])
                if not chk["ok"]:
                    store.log_run("integrity_warn", chk)
                    notify.alert(f"{tag}сверка журнала за {yday} нашла расхождения ({len(chk['issues'])}): " + "; ".join(chk["issues"][:3]), now=now)
                title = store.load_day(yday)[0].get("title", yday)
                if cfg.get("books"):
                    rep.append(f"Отчет за {title}: {report.books_line(store.load_bets(), cfg, yday)}"
                               + (f" (не рассчитано: {sm['open']})" if sm["open"] else "") + ".")
                else:
                    rep.append(f"Отчет за {title}: день {report.fmt_money(sm['profit'])}, банк {sm['bank']['balance']:.0f}"
                               + (f" (не рассчитано: {sm['open']})" if sm["open"] else "") + ".")
            if today.weekday() == 0:
                a, b = (today - datetime.timedelta(days=7)).isoformat(), yday
                report.period_report(a, b, f"Итог недели {_span(a, b)}", f"week-{a}")
            lw = cfg.get("learning_week")
            if lw and yday == lw[1]:
                report.period_report(lw[0], lw[1], f"Итог недели обучения {_span(lw[0], lw[1])}", "learning-week")
                rep.append("Готов итог недели обучения.")
            prev_day = store.load_day(day_key)[0]
            was_retry = bool(prev_day and prev_day.get("retry"))
            espn_list = (scan_fn or espn.scan)(today.strftime("%Y%m%d"))
            if scan_fn is None and cfg.get("nba"):
                espn_list = espn_list + espn.scan_nba(today.strftime("%Y%m%d"), hmin=12, hmax=23)
            if plan_fn is not None:
                day = plan_fn(day_key, espn_list)
            else:
                day = browser_plan(day_key, espn_list, now_time=now.strftime("%H:%M"))
            ms = day["matches"]; info["planned"] = len(ms); info["unmatched"] = len(day.get("unmatched", []))
            if was_retry and day.get("retry"):
                store.log_run("morning", dict(info, retry=True))
                return
            plan_alert = False
            if ms:
                plan.append(f"План на сегодня: {_plural(len(ms))}, первый в {ms[0]['time']}.")
            elif espn_list:
                un = day.get("unmatched", [])
                if not any(u.get("reason") == "турнир вне списка" for u in un):   # на Winline не нашлось вообще ничего — это сбой
                    plan_alert = True
                    alert_txt = f"{tag}план пуст, хотя у ESPN есть матчи ({len(espn_list)}): ни один не найден на Winline."
                    store.log_run("alert", {"text": alert_txt})
                    plan.append(f"План на сегодня: матчей нет. Причина: у ESPN {_plural(len(espn_list))}, "
                                "но ни один не найден на Winline (возможно, не прогрузилась линия или мешает VPN).")
                else:
                    plan.append("План на сегодня: матчей нет.")
                    why = _empty_plan_text(espn_list, un)
                    if why: plan.append(why)
            else:
                plan.append("План на сегодня: матчей нет.")
            low = ""
            if cfg.get("books"):
                short = [bk["short"] for bk in all_books(store.load_bets(), cfg) if bk["available"] < cfg["stake"]]
                if short: low = f"Нужно пополнение виртуального банка: {', '.join(short)}."
            elif bank_state(store.load_bets(), cfg)["available"] < cfg["stake"]: low = "Нужно пополнение виртуального банка."
            if low: (rep if rep else plan).append(low)
            if rep: blocks.append(" ".join(rep))
            blocks.append(" ".join(plan))
            btns_row1 = []
            if rep: btns_row1.append(("🗓 Отчет за вчера", f"x:rep:{yday}"))
            btns_row1.append(("⚽ Матчи дня", "x:day"))
            buttons = [btns_row1]
            btns_row2 = []
            if missed: btns_row2.append(("🎯 Мои ставки", "x:bets"))
            if plan_alert: btns_row2.append(("⚙️ Состояние", "x:st"))
            if btns_row2: buttons.append(btns_row2)
            notify.send(tag + "\n\n".join(blocks), buttons=buttons)
            if not plan_alert:
                notify.clear_alerts()
            store.log_run("morning", info)
            _morning_fails(day_key, False)
            (store.root() / ".wakeup_err").unlink(missing_ok=True)
            return True
        except Exception as e:
            store.log_run("morning", dict(info, error=traceback.format_exc()[-1500:]))
            n = _morning_fails(day_key, True)
            from .core.snap import reason
            why = reason(f"{type(e).__name__}: {e}") or f"{type(e).__name__}"
            if os.environ.get("SPORT_WAKEUP") == "1":
                (store.root() / ".wakeup_err").write_text(why, encoding="utf-8")
            elif n >= MORNING_ALERT_AFTER:
                notify.alert(f"{tag}план на сегодня пока не составлен: {why}. Попыток: {n}, пробую каждые 5 минут.", now=now)
            return False
        finally:
            _release()

MORNING_ALERT_AFTER = 3     # Mac повторяет утренний запуск каждые 5 минут: сообщаем с третьей неудачи (около 10:10)

def _morning_fails_count(day_key):
    st = store.jload(store.root() / "morning_fails.json", {})
    return int(st.get(day_key, 0) or 0)

def _morning_fails(day_key, inc):
    """Счетчик неудачных утренних запусков за день: inc=True прибавить, False сбросить."""
    p = store.root() / "morning_fails.json"; st = store.jload(p, {})
    n = st.get(day_key, 0) + 1 if inc else 0
    store.jsave(p, {day_key: n} if n else {})
    return n

# ---------- единая сводка при включении или пробуждении Mac ----------
def _pack_buttons(rows_list):
    """Собрать уникальные кнопки из списка клавиатур в аккуратные ряды по 2 (максимум 2 ряда)."""
    seen, flat = set(), []
    for rows in rows_list:
        for row in rows or []:
            for b in row:
                pair = (b[0], b[1])
                if pair[1] not in seen:
                    seen.add(pair[1]); flat.append(pair)
    out = []
    for i in range(0, min(len(flat), 4), 2):
        out.append(flat[i:i + 2])
    return out

def _compact_texts(texts):
    """Убрать дубликаты сообщений и повторяющиеся строки 'Банки: ...' при склейке нескольких расчетов."""
    uniq, seen = [], set()
    for t in texts:
        t = (t or "").strip()
        if not t or t in seen: continue
        seen.add(t); uniq.append(t)
    # Если несколько блоков заканчиваются одинаковой строкой 'Банки: ...', оставляем ее только у последнего
    bank_lines = [i for i, t in enumerate(uniq) if "\nБанки: " in t]
    if len(bank_lines) > 1:
        for idx in bank_lines[:-1]:
            uniq[idx] = "\n".join(l for l in uniq[idx].splitlines() if not l.startswith("Банки: "))
    return uniq

def wakeup_digest(now=None):
    """Собрать в ОДНО сообщение все, что накопилось за круг включения/пробуждения Mac:
    причину простоя (выключен/спал/сеть/VPN), отчет, рассчитанные ставки, план дня и сбои."""
    import json
    from . import view
    now = now or settings.now_msk(); day_key, tm = now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
    out_path = os.environ.get("SPORT_OUTBOX")
    if not out_path: return False
    root = store.root()
    note_p = root / "link_note.txt"
    note = note_p.read_text(encoding="utf-8").strip() if note_p.exists() else ""
    err_p = root / ".wakeup_err"
    werr = err_p.read_text(encoding="utf-8").strip() if err_p.exists() else ""
    recs = []
    extra_clear = set()
    if os.path.exists(out_path):
        with open(out_path, encoding="utf-8") as f:
            for line in f:
                try: r = json.loads(line)
                except ValueError: continue
                if not isinstance(r, dict): continue
                for k in r.get("clear") or []:
                    extra_clear.add(k)
                if r.get("text"):
                    # если прошлый круг включения не ушел из-за обрыва сети, сохраняем содержимое, но обновляем шапку
                    if r["text"].startswith("💻 Mac на связи"):
                        body_rest = r["text"].split("\n\n", 1)[1].strip() if "\n\n" in r["text"] else ""
                        if body_rest:
                            recs.append(dict(r, text=body_rest))
                        continue
                    recs.append(r)
    head = f"💻 Mac на связи ({tm})"
    if note: head += f"\n{note}"
    parts = [head]
    texts = _compact_texts([r["text"] for r in recs])
    parts.extend(texts)
    joined = "\n\n".join(texts)
    has_plan_info = ("План на сегодня:" in joined) or ("Ночной НБА:" in joined)
    btn_sources = [r.get("buttons") for r in recs if r.get("buttons")]
    if not has_plan_info:
        v = view.day_view(day_key, now)
        if werr:
            parts.append(f"⚠️ План на сегодня пока не составлен: {werr}. Повторю через 5 минут.")
            btn_sources.append([[("⚙️ Состояние", "x:st")]])
        elif v["plan"] is not None:
            ms = v["matches"]
            if ms:
                s = view.summary(v)
                line = f"План на сегодня: {_plural(len(ms))}, снимков {s['snaps_done']} из {s['snaps_total']}."
                nx = view.next_snapshot(v)
                if nx:
                    wait_txt = "в ближайшие 5 минут" if nx["wait"] == 0 else (f"через {nx['wait']} мин" if nx["wait"] < 60 else f"через {nx['wait'] // 60} ч {nx['wait'] % 60} мин")
                    line += f" Следующий снимок: {nx['mode_ru']}, {nx['match']}, {wait_txt}."
                else:
                    line += " На сегодня снимков больше не осталось."
                missed_b = [it["m"]["match"] for it in ms if it["started"] and str(it["n"]) not in v["state"]["B"]]
                if missed_b:
                    shown = ", ".join(missed_b[:3]) + (f" и еще {len(missed_b) - 3}" if len(missed_b) > 3 else "")
                    line += f"\nПропущено за время простоя (без снимка Б): {len(missed_b)} ({shown})."
                parts.append(line)
            else:
                un = v["plan"].get("unmatched") or []
                why = _empty_plan_text(un, un) if un else ""
                parts.append("План на сегодня: матчей нет." + (f" {why}" if why else ""))
            btn_sources.append([[("⚽ Матчи дня", "x:day"), ("⚙️ Состояние", "x:st")]])
        elif now.hour < 10:
            parts.append("План на сегодня составится в 10:00.")
            btn_sources.append([[("⚙️ Состояние", "x:st")]])
        else:
            parts.append("Плана на сегодня пока нет.")
            btn_sources.append([[("⚙️ Состояние", "x:st")]])
    if not btn_sources:
        btn_sources.append([[("⚽ Матчи дня", "x:day"), ("⚙️ Состояние", "x:st")]])
    buttons = _pack_buttons(btn_sources)
    body = "\n\n".join(parts)[:3900]
    if "Сбой:" not in body and "⚠️" not in body:
        extra_clear.add("alert")
    rec = {"text": body, "buttons": buttons, "clear_watch": True}
    if extra_clear:
        rec["clear"] = sorted(extra_clear)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    note_p.unlink(missing_ok=True)
    err_p.unlink(missing_ok=True)
    return True

# ---------- сторож на сервере ----------
SILENT_MIN, OPEN_FOLLOWUP_MIN, PLAN_GRACE, WATCH_CLEAN_MIN = 20, 30, "10:20", 30
ASK_KB = [[("💤 Да, закрыт", "w:closed"), ("💻 Нет, открыт", "w:open")]]

def _watch_paths():
    return store.root() / "watch_state.json", store.root() / "heartbeat"

def _heartbeat():
    hb_p = _watch_paths()[1]
    return hb_p.read_text().strip() if hb_p.exists() else ""

def watch(now=None):
    """Запуск на сервере каждые 5 минут: если сборщик (сейчас Mac) замолчал, а снимки еще нужны, один вопрос в Telegram:
    «крышка закрыта?» с кнопками. Без повторов каждый час. Ответ «открыт» — одно напоминание через 30 минут, если данных так и нет.
    Когда связь вернулась, одно сообщение об этом с тем, что Mac сам выяснил о причине."""
    from . import view
    now = now or settings.now_msk(); day_key, tm = now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
    p, _ = _watch_paths(); st = store.jload(p, {}); hb = _heartbeat()
    try: silent = (now.replace(tzinfo=None) - datetime.datetime.strptime(hb, "%Y-%m-%d %H:%M:%S")).total_seconds() / 60
    except ValueError: silent = 10 ** 6
    note_p = store.root() / "link_note.txt"       # Mac сам пишет, что было: спал, сидел без интернета, не пускал VPN или завис
    if silent <= SILENT_MIN:
        note = note_p.read_text().strip() if note_p.exists() else ""
        if st.get("alerted_at"):
            notify.send("Mac снова на связи, снимки идут." + (f" {note}" if note else ""), replace="watch")
            store.jsave(p, {"recovered_at": now.timestamp()})
        elif st.get("recovered_at") and now.timestamp() - st["recovered_at"] >= WATCH_CLEAN_MIN * 60:
            try: notify.clear("watch")
            except Exception: pass
            store.jsave(p, {})
        note_p.unlink(missing_ok=True)
        return
    if tm < "10:00" or tm > "23:55": return
    since = hb[11:16] if hb else "—"
    if st.get("alerted_at"):                      # вопрос уже задан: молчим, кроме одного напоминания после ответа «открыт»
        if st.get("answer") == "open" and not st.get("followup") and now.timestamp() - st.get("answered_at", 0) >= OPEN_FOLLOWUP_MIN * 60:
            notify.send(f"Крышка открыта, а данных с Mac все нет (с {since}). Это уже не короткий обрыв сети. "
                        "Скорее всего, сборщик остановился или завис. Напиши Claude «Mac открыт, данных нет»: он проверит журнал "
                        "сборщика на Mac и перезапустит его.", buttons=[[("🔄 Проверить снова", "w:check"), ("⚙️ Состояние", "x:st")]], replace="watch")
            st["followup"] = now.timestamp(); store.jsave(p, st)
        return
    v = view.day_view(day_key, now)
    if v["plan"] is None:
        if tm < PLAN_GRACE: return
        text = (f"Плана на сегодня нет: с Mac не приходят данные с {since}. Крышка закрыта?")
    elif view.next_snapshot(v) is None:
        return
    else:
        text = f"С Mac не приходят данные с {since}, снимки пропускаются. Крышка закрыта?"
    notify.send(text, buttons=ASK_KB, replace="watch")
    store.jsave(p, {"alerted_at": now.timestamp(), "since": since})

def watch_answer(kind, now=None):
    """Ответ на вопрос сторожа из бота: closed, open или check. Возвращает (текст, кнопки)."""
    now = now or settings.now_msk()
    p, _ = _watch_paths(); st = store.jload(p, {}); hb = _heartbeat()
    try: silent = (now.replace(tzinfo=None) - datetime.datetime.strptime(hb, "%Y-%m-%d %H:%M:%S")).total_seconds() / 60
    except ValueError: silent = 10 ** 6
    since = hb[11:16] if hb else "—"
    if silent <= SILENT_MIN:
        return f"Mac уже на связи: последние данные в {since}, снимки идут.", [[("⚙️ Состояние", "x:st")]]
    if kind == "closed":
        if st.get("alerted_at"): st.update(answer="closed", answered_at=now.timestamp()); store.jsave(p, st)
        return ("Понял, Mac спит. Больше не напоминаю. Открой крышку, и сборщик продолжит сам, "
                "а я напишу, когда данные снова пойдут."), None
    if kind == "open":
        if st.get("alerted_at"): st.update(answer="open", answered_at=now.timestamp()); store.jsave(p, st)
        return (f"Значит, Mac не спит, но данные до хостинга не доходят с {since}. Что бывает чаще всего:\n"
                "1. Обрыв сети: раздача с iPhone отключилась или VPN переподключается. Открой любой сайт на Mac.\n"
                "2. VPN не пускает к хостингу, хотя сайты открываются. Выключи и включи VPN.\n"
                "3. Завис или остановился сборщик.\n"
                "Mac сам проверяет, что из этого случилось, и напишет причину, когда связь вернется. "
                f"Если данных не будет еще {OPEN_FOLLOWUP_MIN} минут, я напомню."), [[("🔄 Проверить снова", "w:check")]]
    return f"Данных с Mac все еще нет, последние были в {since}.", [[("🔄 Проверить снова", "w:check"), ("⚙️ Состояние", "x:st")]]

# ---------- утро ----------
def night_nba(now=None, dry=False, scan_fn=None, plan_fn=None):
    """Ночной план НБА (00:00–08:30 МСК): создает day.json с nba_only=True, утром morning допишет футбол."""
    now = now or settings.now_msk(); today = now.date(); day_key = today.isoformat()
    with _mode(dry, day_key) as tag:
        cfg = store.load_cfg()
        if not cfg.get("nba"): return
        old_day = store.load_day(day_key)[0]
        if old_day is not None and not old_day.get("retry_nba"): return
        if not _acquire(wait_s=60): return
        try:
            espn_list = (scan_fn or (lambda d: espn.scan_nba(d, hmin=0, hmax=8)))(today.strftime("%Y%m%d"))
            if not espn_list: return
            day = (plan_fn or browser_plan_nba)(day_key, espn_list)
            ms = day.get("matches") or []
            store.log_run("night_nba", {"planned": len(ms)})
            if ms:
                notify.send(f"{tag}Ночной НБА: {_plural(len(ms))}, первый в {ms[0]['time']}.",
                            buttons=[[("🏀 Матчи дня", "x:day")]])
            return True
        except Exception as e:
            store.log_run("night_nba", {"error": traceback.format_exc()[-1500:]})
            return False
        finally:
            _release()

def wake(now=None):
    """9:00: Mac отмечается «на связи» перед обновлением сайта. Сайт покажет «Доброе утро!», план по-прежнему в 10:00."""
    now = now or settings.now_msk()
    store.root().mkdir(parents=True, exist_ok=True)
    (store.root() / "heartbeat").write_text(now.strftime("%Y-%m-%d %H:%M:%S"))

# ---------- служебное ----------
def probe(url):
    from .core.wl_parse import parse
    with browser_reader() as read:
        r = read(url)
    n = len([m for m in parse(r["raw"], r.get("home"), r.get("away")) if m["grp"] != "error"]) if r.get("raw") else 0
    print(f"ok={r['ok']} текст={len(r.get('raw') or '')} рынков={n} {r.get('home')} – {r.get('away')} {r.get('day')} {r.get('time')} {r.get('error', '')}")
    return r["ok"] and n > 50

def main(argv):
    cmd = argv[0] if argv else ""; dry = "--dry" in argv
    if os.environ.get("SPORT_FLAGS", "").strip() == "--dry": dry = True
    if cmd == "tick": return 0 if tick(dry=dry, closing_only="--closing-only" in argv) is not False else 1
    elif cmd == "settle": return 0 if settle(dry=dry) is not False else 1
    elif cmd == "morning": return 0 if morning(dry=dry) is not False else 1
    elif cmd == "night_nba": return 0 if night_nba(dry=dry) is not False else 1
    elif cmd == "probe": return 0 if probe(argv[1]) else 1
    elif cmd == "wscheck":
        import json
        from .collector.winline_ws import check_protocol
        print(json.dumps(check_protocol(), ensure_ascii=False, indent=2))
    elif cmd == "bot":
        from .bot import handler
        secs = int(argv[argv.index("--seconds") + 1]) if "--seconds" in argv else 57
        res = handler.poll(seconds=secs)
        if res == "conflict": store.log_run("bot", {"error": "сообщения этого бота забирает другая программа (getUpdates 409)"})
    elif cmd == "botsetup":
        from .bot import handler
        print("меню бота настроено, пропущено старых сообщений:", handler.setup())
    elif cmd == "watch": watch()
    elif cmd == "wake": wake()
    elif cmd == "wakeup_digest": wakeup_digest()
    elif cmd == "relay":
        # переслать в Telegram сообщения, накопленные сборщиком без токена: по строке JSON {"text", "buttons"} на входе
        import json
        failed_out = "--failed-stdout" in argv
        ok = True
        seen = set()
        failed = []
        for raw_line in sys.stdin:
            try: m = json.loads(raw_line)
            except ValueError: continue
            if not isinstance(m, dict): continue
            if not m.get("text"):
                # служебная команда очистки старых сообщений в чате (например, решенных сбоев)
                for k in m.get("clear") or []:
                    try:
                        if k == "watch":
                            p, _ = _watch_paths(); store.jsave(p, {})
                            (store.root() / "link_note.txt").unlink(missing_ok=True)
                        notify.clear(k)
                    except Exception:
                        pass
                continue
            dedup_key = (m["text"], m.get("replace"))
            if dedup_key in seen: continue
            seen.add(dedup_key)
            btn = [[tuple(b) for b in row] for row in m["buttons"]] if m.get("buttons") else None
            kw = {"replace": m["replace"]} if m.get("replace") else {}
            sent = notify.send(m["text"], buttons=btn, **kw)
            if sent:
                clear_keys = list(m.get("clear") or [])
                if m.get("clear_watch") and "watch" not in clear_keys:
                    clear_keys.append("watch")
                for k in clear_keys:
                    try:
                        if k == "watch":
                            p, _ = _watch_paths()
                            store.jsave(p, {})
                            (store.root() / "link_note.txt").unlink(missing_ok=True)
                        notify.clear(k)
                    except Exception:
                        pass
            else:
                ok = False
                failed.append(json.dumps(m, ensure_ascii=False))
        if failed_out and failed:
            for line in failed:
                print(line)
            return 3
        return 0 if ok else 1
    elif cmd == "chatid": print(notify.chat_ids() or "Чатов нет: напиши боту /start и повтори.")
    elif cmd == "testmsg": print("отправлено" if notify.send("Проверка связи: сервис снимков на месте.") else "НЕ отправлено: проверь TG_TOKEN и TG_CHAT")
    else:
        print(__doc__); return 2
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
