/* Интерфейс dreamwinwin: тема, время, фильтры, раскрытие строк, горячие клавиши, палитра команд,
   тихое автообновление с подсветкой изменений и уведомлениями. Работает и на статической копии сайта. */
(() => {
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const root = document.documentElement;
  const motionPreference = matchMedia("(prefers-reduced-motion: reduce)");
  const reduced = () => motionPreference.matches;
  const effects = new WeakMap();
  function reveal(node) {
    if (!node || reduced() || !node.animate) return;
    effects.get(node)?.cancel();
    const a = node.animate([{ opacity: .48, transform: "translateY(3px)" }, { opacity: 1, transform: "translateY(0)" }],
      { duration: 180, easing: "cubic-bezier(.22,.74,.28,1)" });
    effects.set(node, a);
  }
  const mem = {
    get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} },
  };
  const MINS = [0, 2, 4, 6, 10], GROUPS = ["", "main", "line", "half", "exotic"], SHOWN = 8;
  const state = { min: 0, grp: "", q: "", only: false };
  let baseTitle = document.title;
  let vtCount = 0, lastOk = Date.now();

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const dur = m => m < 60 ? m + " мин" : Math.floor(m / 60) + " ч " + (m % 60) + " мин";
  const fmtInt = n => String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, " ");

  // ---------- плавные изменения внутри страницы ----------
  // Карточки матчей получают имена только на время перехода, поэтому меняют размер и место плавно.
  function smooth(fn, fallback) {
    if (reduced() || !document.startViewTransition) { fn(); if (fallback) reveal(fallback); return; }
    vtCount++; root.classList.add("vt");
    const done = () => { if (--vtCount <= 0) { vtCount = 0; root.classList.remove("vt"); } };
    try {
      const t = document.startViewTransition(fn);
      t.ready.catch(() => {});                              // переход могли прервать следующим: это не ошибка
      t.finished.then(done, done);
    } catch (e) { done(); fn(); }
  }

  // ---------- тема ----------
  function isDark() { return root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches; }
  function syncThemeColor() {
    const m = $('meta[name="theme-color"]'), c = getComputedStyle(root).getPropertyValue("--bg").trim();
    if (m && c) m.content = c;
  }
  function toggleTheme(origin) {
    const next = isDark() ? "light" : "dark";
    const apply = () => {
      if (window.ArenaThemeClock) window.ArenaThemeClock.choose(next);
      else root.dataset.theme = next;
      syncThemeColor();
    };
    if (reduced() || !document.startViewTransition) { apply(); return; }
    const btn = origin && origin.getBoundingClientRect ? origin : $$('[data-act="theme"]').find(b => b.offsetParent);
    const r = btn ? btn.getBoundingClientRect() : null;
    const x = r && r.width ? r.left + r.width / 2 : innerWidth - 36, y = r && r.width ? r.top + r.height / 2 : 26;
    const rad = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    root.classList.add("theme-vt");                       // новая тема раскрывается кругом от кнопки
    const done = () => root.classList.remove("theme-vt");
    try {
      const t = document.startViewTransition(apply);
      t.ready.then(() => root.animate({ clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${rad}px at ${x}px ${y}px)`] },
        { duration: 320, easing: "cubic-bezier(.4,0,.2,1)", pseudoElement: "::view-transition-new(root)" })).catch(() => {});
      t.finished.then(done, done);
    } catch (e) { done(); apply(); }
  }

  // ---------- время ----------
  const fmtClock = new Intl.DateTimeFormat("ru-RU", { timeZone: "Europe/Moscow", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  function kickText(sec) {
    const min = Math.ceil(sec / 60);
    if (sec > 0 && sec <= 300) return "через " + Math.floor(sec / 60) + ":" + String(sec % 60).padStart(2, "0");   // последние пять минут по секундам
    if (min > 0) return "через " + dur(min);
    return min > -115 ? "идет" : "завершен";
  }
  function setText(node, t) { if (node.textContent !== t) node.textContent = t; }
  const STALE_MIN = 20; // совпадает с текущим порогом сервиса
  const fmtHour = new Intl.DateTimeFormat("ru-RU", { timeZone: "Europe/Moscow", hour: "2-digit", hourCycle: "h23" });
  const fmtStamp = new Intl.DateTimeFormat("ru-RU", { timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  // Страница — сохраненная копия. Проверяем свежесть по времени последней проверки (heartbeat), с запасом на built.
  function checkStale(now) {
    const box = $("#stale"), stamp = Date.parse(document.body.dataset.hb || document.body.dataset.built || "");
    if (!box || !isFinite(stamp)) return;
    const age = Math.floor((now - stamp) / 60000), stale = age >= STALE_MIN, h = +fmtHour.format(now), quiet = h === 8 || h === 9;
    if (box.hidden === stale) box.hidden = !stale;
    if (!stale) return;
    box.classList.toggle("night", quiet);
    setText($("b", box), "Последняя отметка запуска: " + fmtStamp.format(stamp).replace(",", " в") + " МСК.");
    setText($("span", box), quiet
      ? "Сейчас тихий час. Отметка запуска не заменяет время снимков."
      : ($(".archive-tag") ? "Показаны архивные значения." : "Недавней отметки запуска нет. Проверь снимки в разделе «Состояние»."));
  }
  let startedSig = "";
  function tickTime() {
    const now = Date.now(), c = $("#clock");
    if (c) setText(c, fmtClock.format(now));
    checkStale(now);
    // матч начался по часам — убираем его из выгодных, даже если страница с прошлого снимка
    let sig = "";
    $$(".top .row[data-ko]").forEach(li => { const on = Date.parse(li.dataset.ko) <= now; if (li.classList.contains("gone") !== on) li.classList.toggle("gone", on); sig += on ? 1 : 0; });
    $$("[data-kick]").forEach(node => {
      const sec = Math.round((Date.parse(node.dataset.kick) - now) / 1000);
      setText(node, kickText(sec));
      const card = node.closest(".match");
      if (card) {
        const st = sec <= 0 ? (sec > -115 * 60 ? "live" : "done") : (sec <= 900 ? "soon" : "");
        if ((card.dataset.state || "") !== st) card.dataset.state = st;
        if (sec <= 0 && !card.classList.contains("started")) card.classList.add("started");
        sig += sec <= 0 ? 1 : 0;
      }
    });
    if (sig !== startedSig) { startedSig = sig; applyFilter(); }
    $$("[data-until]").forEach(node => {
      const m = Math.ceil((Date.parse(node.dataset.until) - now) / 60000);
      setText(node, (node.dataset.prefix || "") + (m > 0 ? "через " + dur(m) : m > -15 ? "вот-вот" : "пропущен"));
    });
    $$("[data-snap]").forEach(node => {
      const m = Math.floor((now - Date.parse(node.dataset.snap)) / 60000);
      if (m >= 0) setText(node, m < 60 ? m + " мин назад" : Math.floor(m / 60) + " ч " + (m % 60) + " мин назад");
    });
  }

  // ---------- числа набегают при загрузке ----------
  function countUp(onlyKeyed) {
    $$("[data-count]").forEach(node => {
      const to = parseFloat(node.dataset.count), key = node.dataset.countKey;
      if (!isFinite(to) || (onlyKeyed && !key)) return;
      let from = 0;
      if (key) {                                           // банк в шапке: едет от прошлого значения, а не от нуля
        let prev = NaN;
        try { prev = parseFloat(sessionStorage.getItem("cnt:" + key)); sessionStorage.setItem("cnt:" + key, String(to)); } catch (e) {}
        if (!isFinite(prev) || prev === to) return;
        from = prev;
      }
      if (reduced() || to === from) return;
      const t0 = performance.now(), ms = 270;
      const step = t => {
        const k = Math.min((t - t0) / ms, 1);
        node.textContent = fmtInt(from + (to - from) * (1 - Math.pow(1 - k, 3)));
        if (k < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
      setTimeout(() => { node.textContent = fmtInt(to); }, ms + 500);   // страховка, если вкладка в фоне и кадры не идут
    });
  }

  // ---------- фильтры страницы «Сейчас» ----------
  function loadState() {
    if (!$("#filter")) return;
    const p = new URLSearchParams(location.search), saved = mem.get("filter", {});
    state.min = p.has("min") ? +p.get("min") || 0 : (saved.min || 0);
    state.grp = p.has("grp") ? p.get("grp") : (saved.grp || "");
    state.only = !!saved.only;
    if (!MINS.includes(state.min)) state.min = 0;
    if (!GROUPS.includes(state.grp)) state.grp = "";
  }
  function passes(li, title, q) {
    return parseFloat(li.dataset.ev) > state.min && (!state.grp || li.dataset.grp === state.grp)
      && (!state.only || li.classList.contains("picked")) && (!q || (title + " " + li.textContent).toLowerCase().includes(q));
  }
  function applyFilter() {
    const f = $("#filter"); if (!f) return;
    $$("button[data-min]", f).forEach(b => b.setAttribute("aria-pressed", String(+b.dataset.min === state.min)));
    $$("button[data-grp]", f).forEach(b => b.setAttribute("aria-pressed", String(b.dataset.grp === state.grp)));
    const only = $("[data-only]", f); if (only) only.setAttribute("aria-pressed", String(state.only));
    const reset = $("[data-reset]", f); if (reset) reset.hidden = !(state.min || state.grp || state.only || state.q);
    const q = state.q.trim().toLowerCase();
    let topN = 0, valueN = 0, anyMatch = false, matchN = 0, marketN = 0;
    $$(".top .row").forEach(li => { const v = passes(li, "", q) && !li.classList.contains("gone"); li.hidden = !v; if (v) topN++; });
    const top = $(".top"); if (top) top.hidden = !topN;
    $$(".match").forEach(m => {
      const rows = $$(".row", m), title = m.dataset.match || ""; let n = 0;
      rows.forEach(li => { const v = passes(li, title, q); if (v) n++; li.hidden = !v || (!m.classList.contains("open") && n > SHOWN); });
      const more = $(".more", m), none = $(".none", m);
      if (more) {
        more.hidden = n <= SHOWN;
        more.setAttribute("aria-expanded", String(m.classList.contains("open")));
        more.textContent = m.classList.contains("open") ? "Свернуть" : "Показать еще " + (n - SHOWN);
      }
      if (none && rows.length) none.hidden = n > 0;
      m.hidden = !!q && n === 0 && !title.toLowerCase().includes(q);
      if (m.hidden) m.classList.remove("sel");
      else { anyMatch = true; if (n) { matchN++; marketN += n; } }
      if (!m.classList.contains("started")) valueN += n;
    });
    const nm = $("#nomatch"); if (nm) nm.hidden = anyMatch || !q;
    const summary = $("#filter-summary");
    if (summary) {
      const text = marketN ? "Матчей с результатами: " + matchN + " · Рынков: " + marketN
        : "Под фильтр не попало ни одного рынка.";
      if (summary.textContent !== text) { setText(summary, text); reveal(summary); }
    }
    mem.set("filter", { min: state.min, grp: state.grp, only: state.only });
    document.title = (valueN && !$(".archive-tag") ? "(" + valueN + ") " : "") + baseTitle;     // во вкладке видно, сколько сейчас выгодных рынков
  }
  function setFilter(patch) { Object.assign(state, patch); smooth(applyFilter, $(".top:not([hidden])") || $(".match:not([hidden])")); }
  function resetFilters() { const q = $("#q"); if (q) q.value = ""; setFilter({ min: 0, grp: "", only: false, q: "" }); }
  function toggleMatch(m) { if (m) smooth(() => { m.classList.toggle("open"); applyFilter(); }, m); }

  // ---------- раскрытие строки: откуда берется перевес ----------
  function buildDetail(li) {
    const d = li.dataset, odds = +d.odds, p = +d.p, fair = +d.fair, ev = parseFloat(d.ev) / 100;
    const wrap = el("div", "detail"), box = el("div"), inner = el("div", "d-in");
    const line = (cls, name, val) => {
      const r = el("div", cls), t = el("span", "t"), i = el("i");
      i.style.setProperty("--w", Math.min(val * 100, 100).toFixed(1) + "%"); t.append(i);
      r.append(el("span", "", name), t, el("b", "", (val * 100).toFixed(1) + "%")); return r;
    };
    const cmp = el("div", "cmp"); cmp.append(line("", "По модели", p), line("imp", "По цене Winline", 1 / odds));
    const par = (...parts) => { const pEl = el("p"); parts.forEach(x => pEl.append(x)); return pEl; };
    const b = t => el("b", "", t), money = Math.round(ev * 1000);
    const txt = el("div");
    txt.append(par("Winline платит ", b(odds.toFixed(2)), ", справедливая цена ", b(fair.toFixed(2)), "."),
               par("Оценка модели на 1 000 виртуальных единиц: ", b((money > 0 ? "+" : "") + money), ". Это не гарантия результата."));
    if (d.prev && +d.prev !== odds) txt.append(par("На прошлом снимке было ", b((+d.prev).toFixed(2)), odds > +d.prev ? ": цена выросла." : ": цена упала."));
    txt.append(d.tact ? par("Проходит пороги тактик: ", b(d.tact.split(",").join(", ")), ".") : par("Пороги тактик не пройдены."));
    inner.append(cmp, txt); box.append(inner); wrap.append(box);
    return wrap;
  }
  function toggleRow(li, instant) {
    let dt = $(".detail", li);
    if (!dt) { dt = buildDetail(li); li.append(dt); if (!instant) dt.getBoundingClientRect(); }   // расчет раскладки, чтобы раскрытие было плавным
    const open = li.classList.toggle("open"), toggle = $(".row-toggle", li);
    if (toggle) {
      dt.id = toggle.id + "-detail";
      toggle.setAttribute("aria-expanded", String(open));
      toggle.setAttribute("aria-controls", dt.id);
    }
    dt.setAttribute("aria-hidden", String(!open));
    dt.toggleAttribute("inert", !open);
  }
  // Нативная кнопка оставляет ссылку на матч независимой и работает по Enter/пробелу.
  function bindRows() {
    $$(".row[data-p]").forEach((li, index) => {
      const label = $(".label > b", li);
      if (!label || $(".row-toggle", label)) return;
      const button = el("button", "row-toggle", label.textContent);
      button.id = "market-toggle-" + index;
      button.type = "button";
      button.setAttribute("aria-expanded", "false");
      button.onclick = () => toggleRow(li);
      label.replaceChildren(button);
    });
  }
  const rowId = li => {
    const m = li.closest(".match"), from = $(".from", li);
    return (m ? m.id : "top" + (from ? from.getAttribute("href") : "")) + "|" + li.dataset.key;
  };

  // ---------- выбор матча ----------
  function matches() { return $$(".match").filter(m => !m.hidden); }
  function select(i, quiet) {
    const ms = matches(); if (!ms.length) return;
    const sel = Math.max(0, Math.min(ms.length - 1, i));
    $$(".match.sel").forEach(m => m.classList.remove("sel"));
    ms[sel].classList.add("sel");
    if (!quiet) ms[sel].scrollIntoView({ block: "nearest", behavior: reduced() ? "auto" : "smooth" });
  }
  const selected = () => $(".match.sel");

  // ---------- уведомления на странице ----------
  function toast(text, targetId, kind, life) {
    const box = $("#toasts"); if (!box) return;
    const t = el("button", "toast" + (kind ? " " + kind : ""), text); t.type = "button";
    t.style.setProperty("--life", (life || 8000) + "ms");
    let gone = false;
    const close = () => { if (gone) return; gone = true; t.classList.add("out"); setTimeout(() => t.remove(), 320); };
    t.onclick = () => {
      const m = targetId && document.getElementById(targetId);
      if (m) { m.scrollIntoView({ block: "center", behavior: reduced() ? "auto" : "smooth" }); select(matches().indexOf(m), true); }
      close();
    };
    box.append(t);
    while (box.children.length > 4) box.firstElementChild.remove();
    setTimeout(close, life || 8000);
  }

  // ---------- палитра команд ----------
  const pal = $("#palette"), palQ = $("#pal-q"), palList = $("#pal-list"); let palItems = [], palSel = 0;
  function commands() {
    const out = $$(".side nav a").map(a => ({ t: a.querySelector("span").textContent, h: "раздел", run: () => { location.href = a.href; } }));
    $$(".match").forEach(m => out.push({ t: m.dataset.match, h: "матч " + (($("time", m) || {}).textContent || ""), run: () => { select(matches().indexOf(m)); } }));
    $$("[data-day-link]").forEach(a => out.push({ t: "День " + a.textContent, h: "снимки дня", run: () => { location.href = a.href; } }));
    if ($("#filter")) {
      MINS.forEach(v => out.push({ t: "Перевес от " + v + "%", h: "фильтр", run: () => setFilter({ min: v }) }));
      out.push({ t: "Только рынки со ставками", h: "E", run: () => setFilter({ only: !state.only }) }, { t: "Сбросить фильтры", h: "0", run: resetFilters });
    }
    out.push({ t: "Сменить тему", h: "T", run: () => toggleTheme() }, { t: "Обновить данные", h: "R", run: () => refresh(true) },
             { t: "Горячие клавиши", h: "?", run: () => $("#keys").showModal() });
    return out;
  }
  function renderPal() {
    const q = palQ.value.trim().toLowerCase();
    palItems = commands().filter(c => !q || c.t.toLowerCase().includes(q) || c.h.toLowerCase().includes(q)).slice(0, 30);
    palSel = Math.min(palSel, Math.max(palItems.length - 1, 0));
    palList.replaceChildren(...palItems.map((c, i) => {
      const li = el("li", "", c.t); li.append(el("small", "", c.h));
      li.setAttribute("role", "option"); li.setAttribute("aria-selected", String(i === palSel));
      li.onclick = () => { pal.close(); c.run(); };
      return li;
    }));
    if (!palItems.length) { const li = el("li", "", "Ничего не найдено. Матчи ищутся на странице «Сейчас»."); li.style.color = "var(--muted)"; palList.append(li); }
    const cur = palList.children[palSel]; if (cur) cur.scrollIntoView({ block: "nearest" });
  }
  function openPal() { if (!pal || pal.open) return; palQ.value = ""; palSel = 0; pal.showModal(); renderPal(); palQ.focus(); }
  if (palQ) {
    palQ.addEventListener("input", () => { palSel = 0; renderPal(); });
    palQ.addEventListener("keydown", e => {
      if (e.key === "ArrowDown") { palSel = Math.min(palSel + 1, palItems.length - 1); renderPal(); e.preventDefault(); }
      else if (e.key === "ArrowUp") { palSel = Math.max(palSel - 1, 0); renderPal(); e.preventDefault(); }
      else if (e.key === "Enter" && palItems[palSel]) { const c = palItems[palSel]; pal.close(); c.run(); e.preventDefault(); }
    });
  }
  $$("dialog").forEach(d => d.addEventListener("click", e => { if (e.target === d) d.close(); }));

  // ---------- автообновление: что изменилось с прошлого раза ----------
  const ring = () => $(".ring");
  function ringRestart() { const r = ring(); if (!r) return; r.classList.remove("run", "busy"); void r.offsetWidth; r.classList.add("run"); }
  function ringFlash(cls) { const r = ring(); if (!r) return; r.classList.add(cls); setTimeout(() => r.classList.remove(cls), 1600); }
  function capture() {
    const odds = new Map(), marks = new Map(), picked = new Set();
    $$(".match").forEach(m => {
      marks.set(m.id, $$(".track li.done", m).length);
      $$(".row", m).forEach(li => { odds.set(rowId(li), li.dataset.odds); if (li.classList.contains("picked")) picked.add(rowId(li)); });
    });
    $$(".top .row").forEach(li => odds.set(rowId(li), li.dataset.odds));
    return { odds, marks, picked };
  }
  function diff(before) {
    let changed = 0;
    $$(".match").forEach(m => {
      const name = m.dataset.match || "", was = before.marks.get(m.id), done = $$(".track li.done", m);
      if (was !== undefined && done.length > was) {
        const last = done[done.length - 1]; last.classList.add("fresh"); changed++;
        toast("Новый снимок " + last.textContent.trim() + ": " + name, m.id);
      }
      $$(".row", m).forEach(li => {
        const id = rowId(li), old = before.odds.get(id);
        if (old !== undefined && old !== li.dataset.odds) { const o = $(".odds", li); if (o) o.classList.add(+li.dataset.odds > +old ? "up" : "down"); changed++; }
        if (was !== undefined && li.classList.contains("picked") && !before.picked.has(id)) {
          changed++; toast("Ставка: " + ($(".label b", li) || {}).textContent + " за " + (+li.dataset.odds).toFixed(2) + ", " + name, m.id, "good");
        }
      });
    });
    $$(".top .row").forEach(li => {                       // в «Лучшее сейчас» те же вспышки
      const old = before.odds.get(rowId(li));
      if (old !== undefined && old !== li.dataset.odds) { const o = $(".odds", li); if (o) o.classList.add(+li.dataset.odds > +old ? "up" : "down"); }
    });
    return changed;
  }
  // Обновляются все виртуальные банки, включая добавленные и исчезнувшие.
  // Сравниваем исходные числа, а не промежуточный текст анимированного счетчика.
  function updateHeader(doc) {
    const key = bar => $$(".bank", bar).map(a => {
      const balance = $("[data-count]", a);
      return [balance?.dataset.countKey, balance?.dataset.count, $("small", a)?.textContent,
              $("em", a)?.textContent, a.getAttribute("title"), a.getAttribute("href")];
    });
    let changes = 0;
    const a = $(".bar-right"), b = $(".bar-right", doc);
    if (a && b && JSON.stringify(key(a)) !== JSON.stringify(key(b))) {
      const focus = document.activeElement;
      const focused = a.contains(focus) ? $("[data-count]", focus)?.dataset.countKey : null;
      const focusTheme = focus?.matches(".tbtn");
      $$(".bank", a).forEach(item => item.remove());
      a.prepend(...$$(".bank", b));
      if (focused && !focusTheme) {
        const match = $$("[data-count-key]", a).find(x => x.dataset.countKey === focused);
        (match?.closest(".bank") || $(".bank", a))?.focus({ preventScroll: true });
      }
      changes++;
    }
    const live = $(".bar .live"), next = $(".bar .live", doc);
    if (live && next) live.replaceWith(next);
    return changes;
  }
  let refreshing = false;
  async function refresh(manual) {
    if (refreshing || (!manual && (document.hidden || $("dialog[open]")))) return;
    refreshing = true;
    const r = ring(); if (r) { r.classList.remove("run"); r.classList.add("busy"); }
    try {
      const res = await fetch(location.href, { cache: "no-store", signal: window.AbortSignal?.timeout?.(20000) });
      if (!res.ok) throw new Error(String(res.status));
      const doc = new DOMParser().parseFromString(await res.text(), "text/html"), fresh = $("#main", doc);
      if (!fresh) throw new Error("no main");
      let changed = 0;
      if (doc.body.dataset.built !== document.body.dataset.built || doc.body.dataset.hb !== document.body.dataset.hb) {
        const before = capture(), y = scrollY, open = $$(".match.open").map(m => m.id), openRows = $$(".row.open").map(rowId),
              s = selected() && selected().id, q = $("#q") && $("#q").value;
        document.body.classList.add("no-anim");
        $("#main").replaceChildren(...fresh.childNodes);
        changed += updateHeader(doc);
        baseTitle = doc.title;
        document.body.dataset.built = doc.body.dataset.built;
        document.body.dataset.hb = doc.body.dataset.hb || "";
        open.forEach(id => { const m = document.getElementById(id); if (m) m.classList.add("open"); });
        if (s && document.getElementById(s)) document.getElementById(s).classList.add("sel");
        if (q && $("#q")) $("#q").value = q;
        bind();
        $$(".row").forEach(li => { if (openRows.includes(rowId(li))) toggleRow(li, true); });
        scrollTo({ top: y, behavior: "instant" });
        changed += diff(before);
        countUp(true);
      }
      lastOk = Date.now(); ringRestart();
      tickTime();
      const old = $("#stale") && !$("#stale").hidden;
      if (manual) {
        ringFlash("ok");
        if (old) toast("Свежей отметки запуска пока нет. Время снимков можно проверить отдельно.", null, "bad", 4500);
        else toast(changed ? "Данные обновлены" : "Версия страницы проверена, изменений нет", null, "good", 2600);
      }
    } catch (e) {
      ringRestart(); ringFlash("fail");
      if (manual) toast("Не удалось получить новую версию страницы. Показаны прежние данные.", null, "bad", 4000);
    } finally { refreshing = false; }
  }

  // ---------- кривая банка: значение под курсором ----------
  function bindCurve() {
    const fig = $(".curve[data-points]"); if (!fig) return;
    let pts; try { pts = JSON.parse(fig.dataset.points); } catch (e) { return; }
    if (!Array.isArray(pts) || pts.length < 2) return;
    const plot = $(".plot", fig), tip = $(".tip", fig), cross = $(".cross", fig), pin = $(".pin.hover", fig);
    const W = 600, H = 160, pad = 12, vals = pts.map(p => p.v), lo = Math.min(...vals), hi = Math.max(...vals), span = (hi - lo) || 1;
    const X = i => pad + (W - 2 * pad) * (i / (pts.length - 1)), Y = v => H - pad - (H - 2 * pad) * ((v - lo) / span);
    const show = e => {
      const r = plot.getBoundingClientRect(), x = (e.clientX - r.left) / r.width * W;
      const i = Math.max(0, Math.min(pts.length - 1, Math.round((x - pad) / (W - 2 * pad) * (pts.length - 1))));
      cross.setAttribute("x1", X(i)); cross.setAttribute("x2", X(i));
      pin.style.left = X(i) / W * 100 + "%"; pin.style.top = Y(pts[i].v) / H * 100 + "%";
      tip.textContent = pts[i].t; tip.style.left = Math.max(18, Math.min(82, X(i) / W * 100)) + "%";
      fig.classList.add("hovering");
    };
    plot.onpointermove = show; plot.onpointerdown = show;
    plot.onpointerleave = () => fig.classList.remove("hovering");
  }

  // ---------- привязка к странице (повторяется после автообновления) ----------
  function bind() {
    bindRows();
    // Совместимость с более ранними статическими выгрузками без пометки «Архив».
    const day = $(".head[data-day]")?.dataset.day || $(".days [aria-current]")?.dataset.dayLink ||
      location.pathname.match(/[/]day[/](\d{4}-\d{2}-\d{2})/)?.[1];
    if (day && day < (document.body.dataset.built || "").slice(0, 10)) {
      const over = $(".head .over");
      if (over && !$(".archive-tag", over)) over.append(" · ", el("span", "archive-tag", "Архив"));
      if ($("#top-h") && !$(".arena-board")) {
        setText($("#top-h"), "Снимки за " + day.slice(8) + "." + day.slice(5, 7));
        const subtitle = $(".top .sec-h p");
        if (subtitle) setText(subtitle, "Исторические значения по последнему снимку каждого матча.");
      }
      baseTitle = "Архив · " + day.split("-").reverse().join(".") + " — dreamwinwin";
      document.title = baseTitle;
    }
    const f = $("#filter");
    if (f) {
      if (!$("#filter-summary")) {
        const summary = el("p", "filter-summary");
        summary.id = "filter-summary";
        summary.setAttribute("role", "status");
        summary.setAttribute("aria-atomic", "true");
        f.after(summary);
      }
      f.onsubmit = e => e.preventDefault();
      $$("button[data-min]", f).forEach(b => { b.onclick = () => setFilter({ min: +b.dataset.min }); });
      $$("button[data-grp]", f).forEach(b => { b.onclick = () => setFilter({ grp: b.dataset.grp }); });
      const only = $("[data-only]", f); if (only) only.onclick = () => setFilter({ only: !state.only });
      const reset = $("[data-reset]", f); if (reset) reset.onclick = resetFilters;
      const q = $("#q"); if (q) q.oninput = () => { state.q = q.value; applyFilter(); };
    }
    $$(".match").forEach(m => {
      const more = $(".more", m); if (more) more.onclick = () => toggleMatch(m);
      m.onpointerdown = () => { $$(".match.sel").forEach(x => x.classList.remove("sel")); m.classList.add("sel"); };
    });
    const rf = $("#resfilter");
    if (rf) $$("button", rf).forEach(b => { b.onclick = () => smooth(() => {
      $$("button", rf).forEach(x => x.setAttribute("aria-pressed", String(x === b)));
      $$("#done .bet").forEach(li => { li.hidden = !!b.dataset.res && li.dataset.res !== b.dataset.res; });
    }, $("#done")); });
    $$("[data-act]").forEach(b => { b.onclick = () => ({ theme: () => toggleTheme(b), keys: () => $("#keys").showModal(), palette: openPal, refresh: () => refresh(true) })[b.dataset.act](); });
    bindCurve(); applyFilter(); tickTime();
  }

  // Щелчок по строке рынка раскрывает расчет; ссылки и кнопки внутри строки работают как обычно.
  document.addEventListener("click", e => {
    const li = e.target.closest && e.target.closest(".row");
    if (!li || !li.dataset.p || e.target.closest("a, button, .detail")) return;
    toggleRow(li);
  });
  addEventListener("hashchange", () => {
    const m = document.getElementById(location.hash.slice(1));
    if (m && m.classList.contains("match")) select(matches().indexOf(m), true);
  });
  const onScroll = () => root.classList.toggle("scrolled", scrollY > 4);
  addEventListener("scroll", onScroll, { passive: true });

  // ---------- горячие клавиши (по физической клавише: работают в любой раскладке) ----------
  document.addEventListener("keydown", e => {
    if ((e.metaKey || e.ctrlKey) && (e.code === "KeyK" || e.key === "k" || e.key === "л")) { e.preventDefault(); openPal(); return; }
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName);
    if (e.key === "Escape") {
      if (typing && !$("dialog[open]")) { e.target.blur(); if (e.target.id === "q" && e.target.value) { e.target.value = ""; state.q = ""; applyFilter(); } }
      return;
    }
    if (typing || $("dialog[open]")) return;
    if (e.key === "Enter" && e.target.closest("button, a[href], summary")) return;
    // у части клавиатур и эмуляторов e.code пустой: тогда берем символ
    const FALLBACK = { "]": "BracketRight", "[": "BracketLeft", "/": "Slash", "?": "Slash" };
    const code = e.code || FALLBACK[e.key] || (/^[0-9]$/.test(e.key) ? "Digit" + e.key : /^[a-z]$/i.test(e.key) ? "Key" + e.key.toUpperCase() : e.key);
    const shift = e.shiftKey || e.key === "?";
    const digit = /^(Digit|Numpad)([0-9])$/.exec(code);
    if (digit && digit[2] !== "0") { const nav = $('[data-nav="' + digit[2] + '"]'); if (nav) { location.href = nav.href; return; } }
    const step = (arr, cur, d) => arr[Math.max(0, Math.min(arr.length - 1, arr.indexOf(cur) + d))];
    const hasFilter = !!$("#filter");
    if ((code === "Enter" || code === "NumpadEnter") && e.target.closest?.("a[href], button, summary")) return;
    switch (code) {
      case "Slash": if (shift) $("#keys").showModal(); else if ($("#q")) $("#q").focus(); e.preventDefault(); break;
      case "KeyJ": case "ArrowDown": if ($(".match")) { select(matches().indexOf(selected()) + 1); e.preventDefault(); } break;
      case "KeyK": case "ArrowUp": if ($(".match")) { select(matches().indexOf(selected()) - 1); e.preventDefault(); } break;
      case "Enter": case "KeyO": if (selected()) { toggleMatch(selected()); e.preventDefault(); } break;
      case "KeyW": if (selected() && selected().dataset.url) window.open(selected().dataset.url, "_blank", "noopener"); break;
      case "BracketLeft": if (hasFilter) setFilter({ min: step(MINS, state.min, -1) }); break;
      case "BracketRight": if (hasFilter) setFilter({ min: step(MINS, state.min, 1) }); break;
      case "KeyG": if (hasFilter) setFilter({ grp: GROUPS[(GROUPS.indexOf(state.grp) + 1) % GROUPS.length] }); break;
      case "KeyE": if (hasFilter) setFilter({ only: !state.only }); break;
      case "Digit0": case "Numpad0": if (hasFilter) resetFilters(); break;
      case "ArrowLeft": { const a = $('[data-day="prev"]'); if (a) location.href = a.href; break; }
      case "ArrowRight": { const a = $('[data-day="next"]'); if (a) location.href = a.href; break; }
      case "KeyT": toggleTheme(); break;
      case "KeyR": refresh(true); break;
    }
  });

  loadState(); bind(); countUp(false); ringRestart(); syncThemeColor(); onScroll();
  window.addEventListener("arena-system-theme", syncThemeColor);
  setInterval(tickTime, 1000);
  setInterval(() => refresh(false), 60000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden && Date.now() - lastOk > 60000) refresh(false); });
})();
