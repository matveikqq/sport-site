"""Чтение Winline: список футбольных матчей, полный адрес матча, текст страницы матча.
Только чтение: без входа в аккаунт, без ввода, без нажатий на коэффициенты (клик только по ссылке матча в списке)."""
import random, re, time

ROOT = "https://winline.ru/stavki/sport/futbol"
ROOT_NBA = "https://winline.ru/stavki/sport/basketbol/ssha/nba"
SKIP_HEAD = {"Сегодня", "Завтра", "Трансляция", "Видео", "Статистика", "В", "Н", "П"}

CARDS_JS = """() => { const out = [];
  for (const card of document.querySelectorAll('[id^="eventId-"]')) {
    const id = card.id.replace('eventId-', '');
    const names = [...card.querySelectorAll('.name')].filter(e => e.childElementCount === 0).map(e => e.innerText.trim()).filter(Boolean);
    const txt = card.innerText.split('\\n').map(s => s.trim());
    const when = txt.find(s => /^(Сегодня|Завтра|\\d\\d\\.\\d\\d\\.\\d\\d) \\d{1,2}:\\d\\d$/.test(s)) || null;
    const blk = card.closest('.block-tournament');
    const tour = blk ? (blk.querySelector('.block-tournament-header__title') || {}).innerText : null;
    out.push({ id, tour: tour ? tour.trim() : null, home: names[0] || null, away: names[1] || null, when });
  } return out; }"""
SCROLL_JS = """() => { const c = document.querySelectorAll('[id^="eventId-"]'); if (c.length) c[c.length - 1].scrollIntoView(); }"""

def parse_match_text(url, t):
    """Разбор текста страницы матча (document.body.innerText). Перенос winline_collect.js."""
    t = t or ""
    out = {"url": url, "ok": "Назад |" in t, "live": False, "home": None, "away": None, "time": None, "day": None, "raw": ""}
    m = re.search(r"Назад \|\n[\s\S]{0,300}?Популярные на матч", t)
    head = m.group(0) if m else ""
    hl = head.split("\n")
    ti = next((i for i, s in enumerate(hl) if re.match(r"^\d{1,2}:\d{2}$", s) or re.match(r"^\d\d\.\d\d\.\d\d \d{1,2}:\d{2}$", s)), -1)
    if ti > 0:
        h, mi = hl[ti][-5:].strip().split(":"); out["time"] = f"{int(h):02d}:{mi}"
        out["day"] = hl[ti].split(" ")[0] if " " in hl[ti] else hl[ti - 1]
        out["away"] = next((x for x in hl[ti + 1:] if x not in SKIP_HEAD and x != "Популярные на матч"), None)
    out["live"] = bool(re.search(r"\d[ТTЧ] \d+'|Пер\.|\d-я четв", head))
    tour = next((i for i, s in enumerate(hl) if s.startswith("Тур ")), -1)
    idx = (tour if tour >= 0 else 3) + 1
    if len(hl) > idx: out["home"] = hl[idx]
    tn = re.findall(r"\nТотал \(осн\.время\) ([^\n]+)\n", t)
    if len(tn) >= 2: out["home"], out["away"] = tn[0], tn[1]
    i = t.find("\nВсе\n")
    if i >= 0:
        j = t.find("\nWINLINE\n", i)
        out["raw"] = t[i + 5: j if j > 0 else len(t)]
    out["ok"] = out["ok"] and len(out["raw"]) > 200
    return out

def _pause(page, pause):
    ms = int((random.uniform(2, 4) if pause is None else pause) * 1000)
    if ms: page.wait_for_timeout(ms)

def read_match(page, url, pause=None, deadline=60, tries=3):
    """Текст страницы матча. Никогда не бросает исключений: при неудаче ok=False и поле error."""
    t0 = time.monotonic(); res = {"url": url, "ok": False, "raw": "", "error": "не прочитан"}
    for k in range(tries):
        try:
            page.goto(url, wait_until="domcontentloaded")
            try: page.wait_for_function("document.body && document.body.innerText.includes('Назад |')", timeout=15000)
            except Exception: pass
            page.wait_for_timeout(2500)   # рынки дорисовываются после заголовка
            res = parse_match_text(url, page.evaluate("document.body.innerText"))
            if res["ok"]: return res
            res["error"] = "на странице нет рынков"
        except Exception as e:
            res = {"url": url, "ok": False, "raw": "", "error": f"{type(e).__name__}: {e}"[:200]}
        if time.monotonic() - t0 >= deadline: break
        if k < tries - 1: _pause(page, pause)
    return res

def cards_in_dom(page):
    return page.evaluate(CARDS_JS)

LIST_TIMEOUT_MS, LIST_TRIES = 45000, 3

def _open_list(page, tries=LIST_TRIES, root=ROOT):
    """Страница списка тяжелая (скрипты ~6 МБ): бывает, не грузится за 20 секунд. Три попытки по 45 секунд."""
    for k in range(tries):
        try:
            page.goto(root, wait_until="domcontentloaded", timeout=LIST_TIMEOUT_MS)
            page.wait_for_selector('[id^="eventId-"]', timeout=30000)
            return
        except Exception:
            if k == tries - 1: raise
            page.wait_for_timeout(3000)

def list_all(page, max_steps=120, root=ROOT):
    """Все матчи линии по адресу root: [{id, tour, home, away, when}]. Список подгружается по мере прокрутки.
    Иногда при первом открытии Winline отдает только LIVE-блок без прематча (when=None): тогда повторяем загрузку."""
    seen = {}
    for attempt in range(2):
        _open_list(page, root=root)
        if attempt:
            page.wait_for_timeout(3000)
        seen, same = {}, 0
        for _ in range(max_steps):
            n = len(seen)
            for c in cards_in_dom(page): seen[c["id"]] = c
            same = same + 1 if len(seen) == n else 0
            if same >= 6: break
            page.evaluate(SCROLL_JS); page.wait_for_timeout(900)
        if any(c.get("when") for c in seen.values()):
            break
    return list(seen.values())

def list_nba(page):
    """Матчи НБА с прямой страницы турнира (без прокрутки всех баскетбольных лиг)."""
    return list_all(page, max_steps=10, root=ROOT_NBA)

def match_url(page, match_id, max_steps=120, tries=3, root=ROOT):
    """Полный адрес страницы матча (короткий /stavki/event/<id> не открывается): клик по ссылке матча в списке."""
    sel = f"#eventId-{match_id} a[href]"
    for _ in range(tries):
        try:
            if page.url.rstrip("/") != root:
                _open_list(page, tries=1, root=root)
                page.wait_for_timeout(1500)   # список перерисовывается после загрузки
            loc = page.locator(sel).first
            for _ in range(max_steps):
                if loc.count(): break
                page.evaluate(SCROLL_JS); page.wait_for_timeout(600)
            else:
                return None
            loc.evaluate("el => el.scrollIntoView({block: 'center'})")
            try:
                loc.click(timeout=8000)   # locator сам находит элемент заново, если список перерисовался
            except Exception:
                loc.evaluate("el => el.click()")
            page.wait_for_url(re.compile(rf"/{match_id}/?$"), timeout=15000)
            return page.url
        except Exception:
            try: page.goto("about:blank")
            except Exception: pass
    return None
