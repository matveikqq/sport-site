"""Сайт: читает файлы данных и показывает их. Пароль проверяет веб-сервер; приложение слушает только 127.0.0.1."""
import datetime, html, re
from pathlib import Path
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import json
from .. import store, settings, view
from ..markets import explain
from ..core.bank import bank_state, all_books, book_short
from ..core.why import why_lost
from ..core.report import tactic_stats, group_stats, book_stats, bank_book_stats, calibration_stats, GROUPS, NOTE

HERE = Path(__file__).resolve().parent
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
tpl = Jinja2Templates(directory=str(HERE / "templates"))
MODE_RU = {"A": "А", "B": "Б", "V": "В"}
DAY_RE = re.compile(r"^\d{4}-\d\d-\d\d$"); NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,40}$")
BAR_FULL = 0.15   # перевес, при котором полоса заполнена целиком
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
GROUP_SHORT = {"main": "Исходы", "line": "Тоталы и форы", "half": "Таймы", "exotic": "Экзотика"}

def now_msk(): return settings.now_msk()
def money(x): return f"{x:+,.0f}".replace(",", " ")
def plain(x): return f"{x:,.0f}".replace(",", " ")
def pct(x): return "—" if x is None else f"{x*100:+.1f}%"

def badge(name):
    """Значок команды: две буквы и оттенок, постоянные для названия."""
    base = re.sub(r"\(.*?\)", "", name or "").strip()
    words = [w for w in re.split(r"[\s\-]+", base) if w]
    ini = (words[0][0] + words[1][0]) if len(words) > 1 else base[:2]
    return {"ini": ini.upper(), "hue": sum(ord(c) * (i + 7) for i, c in enumerate(base)) % 360}

tpl.env.filters.update(money=money, plain=plain, pct=pct, badge=badge)

def _ai_book_summary(ai):
    """Сводка по третьему способу (ИИ-банк) в формате стандартного счета сайта."""
    if not isinstance(ai, dict):
        return None
    start = float(ai.get("start_bank", 10000))
    bets_list = ai.get("bets") or []
    done = [b for b in bets_list if b.get("result")]
    opened = [b for b in bets_list if not b.get("result")]
    settled_profit = round(sum(float(b.get("profit", 0) or 0) for b in done), 2)
    open_stakes = round(sum(float(b.get("stake", 0) or 0) for b in opened), 2)
    balance = round(start + settled_profit, 2)
    available = round(balance - open_stakes, 2)
    staked = sum(float(b.get("stake", 0) or 0) for b in done)
    wins = sum(1 for b in done if b.get("result") == "выигрыш")
    pushes = sum(1 for b in done if b.get("result") == "возврат")
    n = len(done)
    sr = ai.get("stake_range") or [300, 1500]
    note = f"свободная стратегия · {sr[0]}–{sr[1]}" if len(sr) == 2 else "свободная стратегия"
    bk = dict(start=start, topups=0, settled_profit=settled_profit, balance=balance,
              open_stakes=open_stakes, available=available)
    clvs = []
    for b in done:
        if b.get("clv") is not None:
            clvs.append(float(b["clv"]))
        elif b.get("close_odds") and b.get("odds"):
            co = float(b["close_odds"])
            if co > 0:
                clvs.append(float(b["odds"]) / co - 1.0)
    avg_clv = (sum(clvs) / len(clvs)) if clvs else None
    return dict(
        id="ai", name="Способ 3 · ИИ-банк", short="С3 ИИ",
        bank=bk, balance=balance, settled_profit=settled_profit,
        n=n, w=wins, p=pushes, l=n - wins - pushes, profit=settled_profit,
        roi=(settled_profit / staked) if staked else None, ev=None, clv=avg_clv, clv_n=len(clvs),
        note=note, full_width=True,
    )

def _ai_bets_rows(ai):
    """Ставки ИИ-банка в формате строк страницы /bets."""
    if not isinstance(ai, dict):
        return []
    out = []
    for b in ai.get("bets") or []:
        odds = float(b.get("odds", 0) or 0)
        stake = float(b.get("stake", 0) or 0)
        league = b.get("league") or ""
        tact = [f"ИИ · {plain(stake)}"] + ([league] if league else [])
        out.append(dict(
            id=b.get("id") or "",
            day=b.get("day") or "",
            kickoff=b.get("kickoff") or "",
            match=b.get("match") or "",
            label=b.get("label") or "",
            odds=odds,
            stake=stake,
            ev=None,
            result=b.get("result"),
            score=b.get("score"),
            profit=float(b.get("profit", 0) or 0),
            tactics=tact,
            ex=b.get("reason") or "",
            why=None,
            book_short="С3 ИИ",
        ))
    return out

def shell():
    """Общее для всех страниц: банк, связь с сервисом, время."""
    n = now_msk(); cfg = store.load_cfg()
    hb_p = store.root() / "heartbeat"; hb = hb_p.read_text().strip() if hb_p.exists() else ""
    hb_iso = f"{hb[:10]}T{hb[11:19]}+03:00" if len(hb) >= 19 else ""
    state = view.service_state(hb, n)
    bets = store.load_bets() if cfg else []
    books = all_books(bets, cfg) if cfg else []
    ai_bk = _ai_book_summary(store.load_ai_bank())
    if ai_bk:
        books.append(ai_bk)
    return dict(bank=bank_state(bets, cfg) if cfg else None, books=books, hb=hb, hb_iso=hb_iso, hb_state=state,
                built=n.strftime("%Y-%m-%dT%H:%M:%S+03:00"))

def asset_ver():
    """Метка версии стилей и скрипта: браузер и веб-сервер не отдадут старую копию после выкладки."""
    return str(int(max(p.stat().st_mtime for p in (HERE / "static").iterdir())))

def page(request, name, **ctx):
    return tpl.TemplateResponse(request, name, dict(shell(), **ctx, note=NOTE, path=request.url.path, ver=asset_ver()))

def _dur(m): return f"{m} мин" if m < 60 else f"{m // 60} ч {m % 60} мин"

def archive_example(days, today):
    """Offer one actual archived match only when today's card list is empty."""
    fallback = None
    for day in reversed(days[-14:]):
        if day >= today:
            continue
        plan, _ = store.load_day(day)
        for match in (plan or {}).get("matches") or []:
            title = str(match.get("match") or "").strip()
            parts = title.split(" – ", 1)
            if len(parts) != 2 or not all(parts):
                continue
            number = str(match.get("n", ""))
            card = dict(day=day, match_id="m" + number if number.isascii() and number.isdigit() else "",
                        time=match.get("time", ""), match=title,
                        home=parts[0], away=parts[1], league=match.get("league", ""),
                        has_analysis=False)
            if fallback is None:
                fallback = card
            if match.get("n") is not None:
                _, latest, _ = view.latest_eval(day, match["n"])
                if any(r.get("ev", 0) > 0 for r in (latest or {}).get("rows", [])):
                    return dict(card, has_analysis=True)
    return fallback

@app.get("/", response_class=HTMLResponse)
def now(request: Request, day: str = "", min_: str = Query("0", alias="min"), grp: str = ""):
    n = now_msk(); today = n.strftime("%Y-%m-%d")
    day = day if DAY_RE.match(day or "") else today
    try: min_ev = max(float(min_), 0) / 100
    except ValueError: min_ev = 0
    grp = grp if grp in GROUPS else ""
    v = view.day_view(day, n)
    bar = lambda r: dict(r, bar=round(min(max(r["ev"], 0) / BAR_FULL, 1) * 100))
    day_bets = {}
    for b in store.load_bets():
        if b.get("day") == day and b.get("bank"):
            day_bets.setdefault(b["n"], {})[b["key"]] = b
    matches = []
    for it in v["matches"]:
        mb = day_bets.get(it["n"]) or {}
        picked_rows, other_rows, seen_k = [], [], set()
        for r in it["rows"]:
            if r["key"] in mb:
                seen_k.add(r["key"])
                rr = dict(r, picked=True)
                if not grp or rr["grp"] == grp:
                    picked_rows.append(bar(rr))
            elif r["ev"] > min_ev and (not grp or r["grp"] == grp):
                other_rows.append(bar(r))
        for k, b in mb.items():
            if k in seen_k: continue
            if grp and b.get("grp") != grp: continue
            picked_rows.append(bar(dict(
                key=k, label=b["label"], grp=b.get("grp", "line"), odds=b["odds"], fair=b.get("fair", b["odds"]),
                p=b.get("p", 0), ev=b.get("ev", 0), tactics=b.get("tactics") or [], picked=True, prev=None, move=None,
                ex=explain(k, it["home"], it["away"]),
            )))
        rows = picked_rows + other_rows[:max(0, 40 - len(picked_rows))]
        matches.append(dict(it, rows=rows))
    top = [bar(r) for r in view.value_rows(v, min_ev, grp)[:6]]
    nxt = view.next_snapshot(v)
    if nxt:
        nxt = dict(nxt, until=(n + datetime.timedelta(minutes=nxt["wait"])).strftime("%Y-%m-%dT%H:%M:00+03:00"),
                   text="вот-вот" if nxt["wait"] == 0 else "через " + _dur(nxt["wait"]))
    days = store.list_days(); i = days.index(day) if day in days else -1
    s = view.summary(v)
    return page(request, "now.html", day=day, today=today, plan=v["plan"], matches=matches, top=top, min=int(min_ev * 100), grp=grp, groups=GROUP_SHORT,
                weekday=WEEKDAYS[datetime.date.fromisoformat(day).weekday()], prev_day=days[i - 1] if i > 0 else None,
                next_day=days[i + 1] if 0 <= i < len(days) - 1 else None, snaps_done=s["snaps_done"], bets_today=s["bets"], nxt=nxt,
                value_count=len(view.value_rows(v)) if day == today else 0, days=days[-7:][::-1],
                recent_archive=archive_example(days, today) if day == today and not matches else None)

def equity(real_done, cfg):
    """Кривая банка по рассчитанным ставкам: точки для SVG 600x160."""
    start = cfg.get("bank_start", 0) + sum(t["amount"] for t in cfg.get("topups", []))
    vals = [start]; tips = [f"Старт: {plain(start)}"]
    for b in sorted(real_done, key=lambda b: (b["day"], b.get("kickoff", ""), b["id"])):
        vals.append(vals[-1] + b.get("profit", 0))
        tips.append(f"{b['label']}, {b['match']}: {money(b.get('profit', 0))}, банк {plain(vals[-1])}")
    lo, hi = min(vals), max(vals); span = (hi - lo) or 1
    W, H, pad = 600, 160, 12
    xs = [pad + (W - 2 * pad) * (i / max(len(vals) - 1, 1)) for i in range(len(vals))]
    ys = [H - pad - (H - 2 * pad) * ((v - lo) / span) for v in vals]
    line = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(zip(xs, ys)))
    base_y = H - pad - (H - 2 * pad) * ((start - lo) / span)
    return dict(line=line, area=f"{line} L{xs[-1]:.1f},{H} L{xs[0]:.1f},{H} Z", base_y=round(base_y, 1), lo=lo, hi=hi, last=vals[-1], start=start,
                end=(round(xs[-1] / W * 100, 2), round(ys[-1] / H * 100, 2)), n=len(vals) - 1, up=vals[-1] >= start,
                points=json.dumps([{"v": v, "t": t} for v, t in zip(vals, tips)], ensure_ascii=False))

@app.get("/bets", response_class=HTMLResponse)
def bets(request: Request):
    allb = store.load_bets(); cfg = store.load_cfg()
    def with_ex(b):
        names = (b.get("match") or "").split(" – ", 1) + [""]
        return dict(b, ex=explain(b.get("key"), names[0], names[1]), why=why_lost(b), book_short=book_short(b.get("book"), cfg))
    real = [with_ex(b) for b in allb if b.get("bank")]; done = [b for b in real if b.get("result")]
    wins = sum(b["result"] == "выигрыш" for b in done); staked = sum(b["stake"] for b in done)
    clv = [b["clv_fair"] for b in done if b.get("clv_fair") is not None]
    stats = dict(n=len(done), win=(wins / len(done)) if done else None, roi=(sum(b["profit"] for b in done) / staked) if staked else None,
                 clv=(sum(clv) / len(clv)) if clv else None)
    split = bool(cfg and cfg.get("books"))
    old_done = [b for b in done if not b.get("book")]
    book_rows = bank_book_stats(allb, cfg) if split else []
    ai = store.load_ai_bank()
    ai_bk = _ai_book_summary(ai)
    if ai_bk and split:
        book_rows.append(ai_bk)
    ai_rows = _ai_bets_rows(ai)
    open_list = [b for b in real if not b.get("result")] + [b for b in ai_rows if not b.get("result")]
    done_list = done + [b for b in ai_rows if b.get("result")]
    open_list.sort(key=lambda b: (b.get("day", ""), b.get("kickoff", ""), str(b.get("id", ""))), reverse=True)
    done_list.sort(key=lambda b: (b.get("day", ""), b.get("kickoff", ""), str(b.get("id", ""))), reverse=True)
    return page(request, "bets.html", open=open_list, done=done_list[:300], stats=stats,
                curve=equity(done, cfg) if cfg and done and not split else None, paper=len([b for b in allb if not b.get("bank") and not b.get("control")]),
                book_rows=book_rows, old_bank=bank_state(allb, cfg) if split and old_done else None)

def rule_text(pk):
    """Правила способов словами из настроек: «вероятность от 40%, цена не хуже честной больше чем на 2%»."""
    if not pk: return ""
    def price(t):
        if t < 0: return f"цена не хуже честной больше чем на {abs(t) * 100:g}%"
        return "цена не хуже честной" if t == 0 else f"цена лучше честной от {t * 100:g}%"
    th = pk["thr"]
    tail = price(th["main"]) if th["main"] == th["line"] else f"исходы: {price(th['main'])}, тоталы и форы: {price(th['line'])}"
    return f"вероятность от {pk['p_min'] * 100:g}%, {tail}"

@app.get("/tactics", response_class=HTMLResponse)
def tactics(request: Request):
    allb = store.load_bets(); cfg = store.load_cfg()
    ts = tactic_stats(allb)
    for s in ts:
        t = (cfg.get("tactics") or {}).get(s["id"]) or {}
        s["on"] = t.get("on", True) if s["id"] != "T5" else True
        s["odds"] = t.get("odds"); s["thr"] = t.get("thr"); s["move"] = t.get("move")
        s["clv_bar"] = None if s["clv"] is None else max(-1, min(1, s["clv"] / 0.06))
    gs = group_stats(allb)
    for s in gs: s["clv_bar"] = None if s["clv"] is None else max(-1, min(1, s["clv"] / 0.06))
    bks = book_stats(allb, cfg) if cfg.get("books") else []
    for s in bks: s["clv_bar"] = None if s["clv"] is None else max(-1, min(1, s["clv"] / 0.06))
    if bks:   # при двух способах старые тактики T1–T4 показываем только если по ним были ставки
        ts = [s for s in ts if s["id"] in ("В1", "В2", "В3", "С2", "T5") or s["n"]]
    return page(request, "tactics.html", tactics=ts, groups=gs, books=bks, cal=calibration_stats(allb), rule=rule_text(cfg.get("picks")), changelog=(cfg.get("changelog") or [])[-6:][::-1])

def md_html(md):
    """Маленький разбор markdown отчетов: заголовки, таблицы, абзацы, жирный. Весь текст экранируется."""
    out, table = [], []
    def inline(s): return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html.escape(s))
    def flush():
        if not table: return
        head, body = table[0], [r for r in table[1:] if not re.match(r"^\|[\s:|-]+\|$", r)]
        cells = lambda r: [c.strip() for c in r.strip().strip("|").split("|")]
        out.append('<div class="scroll"><table><thead><tr>' + "".join(f"<th>{inline(c)}</th>" for c in cells(head)) + "</tr></thead><tbody>"
                   + "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in cells(r)) + "</tr>" for r in body) + "</tbody></table></div>")
        table.clear()
    for line in md.split("\n"):
        if line.startswith("|"): table.append(line); continue
        flush()
        if line.startswith("## "): out.append(f"<h2>{inline(line[3:])}</h2>")
        elif line.startswith("# "): out.append(f"<h1>{inline(line[2:])}</h1>")
        elif line.strip(): out.append(f"<p>{inline(line)}</p>")
    flush()
    return "\n".join(out)

@app.get("/reports", response_class=HTMLResponse)
def reports(request: Request):
    d = store.root() / "reports"; allb = store.load_bets()
    names = sorted((p.stem for p in d.glob("*.md")), reverse=True) if d.exists() else []
    def title(nm):
        if DAY_RE.match(nm): return (store.load_day(nm)[0] or {}).get("title", nm)
        if nm.startswith("week-"): return "Итог недели с " + nm[5:]
        return "Итог недели обучения" if nm == "learning-week" else nm
    def day_item(nm):
        real = [b for b in allb if b["day"] == nm and b.get("bank")]
        return dict(name=nm, title=title(nm), year=nm[:4], n=len(real), profit=sum(b.get("profit", 0) for b in real if b.get("result")),
                    weekday=WEEKDAYS[datetime.date.fromisoformat(nm).weekday()])
    return page(request, "reports.html", days=[day_item(n) for n in names if DAY_RE.match(n)], totals=[(n, title(n)) for n in names if not DAY_RE.match(n)])

@app.get("/reports/{name}", response_class=HTMLResponse)
def report(request: Request, name: str):
    p = store.root() / "reports" / f"{name}.md"
    if not NAME_RE.match(name) or not p.exists(): raise HTTPException(404, "Такого отчета нет")
    return page(request, "report.html", body=md_html(p.read_text(encoding="utf-8")))

@app.get("/status", response_class=HTMLResponse)
def status(request: Request):
    n = now_msk(); today = n.strftime("%Y-%m-%d")
    plan, _ = store.load_day(today); sh = shell()
    return page(request, "status.html", stale=sh["hb_state"] == "stale", runs=store.last_runs(40), unmatched=(plan or {}).get("unmatched", []),
                weak=[m for m in (plan or {}).get("matches", []) if m.get("weak")], mode_ru=MODE_RU, funnel=view.day_funnel(today, n),
                plan_summary=view.plan_summary(plan) if plan else "",
                activity=view.day_activity(today, store.load_bets()), activity_day=n.strftime("%d.%m"), settlement_text=view.settlement_text)
