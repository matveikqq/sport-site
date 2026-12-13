/* Снимки дня: локальный обзор всех карточек. Не обращается к API, не меняет фильтры. */
(() => {
  const main = document.querySelector('#main');
  if (!main || !window.HTMLDialogElement || !HTMLDialogElement.prototype.showModal ||
      document.getElementById('dw-inspector')) return;
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  };
  const dateRU = day => /^\d{4}-\d{2}-\d{2}$/.test(day) ? day.split('-').reverse().join('.') : '';
  const cards = () => [...main.querySelectorAll('article.match[data-match]')];
  const box = el('dialog');
  box.id = 'dw-inspector';
  box.setAttribute('aria-labelledby', 'dw-snap-title');
  box.setAttribute('aria-describedby', 'dw-snap-hint');
  box.onclick = e => { if (e.target === box) box.close(); };
  // Не запускаем глобальные команды интерфейса (в том числе ⌘K) поверх модального окна.
  box.onkeydown = e => e.stopPropagation();

  function inspect() {
    const head = main.querySelector('.head[data-day]');
    if (!head || box.open) return;
    const past = !!head.querySelector('.archive-tag');
    const panel = el('div', 'dw-sheet');
    const header = el('div', 'dw-heading');
    const title = el('h2', '', 'Снимки дня');
    title.id = 'dw-snap-title';
    const intro = el('div');
    intro.append(el('div', 'dw-day', (past ? 'Архив · ' : '') + dateRU(head.dataset.day)), title);
    const close = el('button', 'dw-close', '×');
    close.type = 'button';
    close.setAttribute('aria-label', 'Закрыть обзор');
    close.onclick = () => box.close();
    header.append(intro, close);

    let received = 0, total = 0, hasNext = false;
    const list = el('ul', 'dw-snap-list');
    for (const card of cards()) {
      // Включаем и скрытые поиском пары: это карта всего дня, не выборки по рынкам.
      const linked = !card.hidden && !!card.id;
      const item = el('li');
      const row = el(linked ? 'a' : 'div', 'dw-snap-line');
      if (linked) {
        row.href = '#' + encodeURIComponent(card.id);
        row.onclick = () => box.close();
      }
      const info = el('span', 'dw-pair');
      const stamp = card.querySelector('.m-info .when')?.textContent.trim();
      const ref = [...card.querySelectorAll('.m-info > span')].find(
        span => /^ориентир\s/i.test(span.textContent.trim()));
      const details = [stamp, ref?.textContent.trim(), card.hidden && 'скрыто поиском'];
      info.append(el('b', '', card.dataset.match), el('small', '', details.filter(Boolean).join(' · ')));
      const markers = el('span', 'dw-steps');
      for (const step of card.querySelectorAll('.track li')) {
        const done = step.classList.contains('done');
        const next = !past && !done && step.classList.contains('next');
        total++; if (done) received++; if (next) hasNext = true;
        const name = step.textContent.trim();
        const state = done ? 'получен' : next ? 'следующий' : 'нет данных';
        const mark = el('span', done ? 'dw-has' : next ? 'dw-next' : '', name);
        mark.title = 'Снимок ' + name + ': ' + state;
        mark.setAttribute('role', 'img');
        mark.setAttribute('aria-label', mark.title);
        markers.append(mark);
      }
      row.append(info, markers);
      const arrow = el('span', 'dw-go', linked ? '›' : '');
      arrow.setAttribute('aria-hidden', 'true');
      row.append(arrow);
      item.append(row); list.append(item);
    }
    const summary = el('div', 'dw-summary');
    summary.append(el('strong', '', 'Получено ' + received + ' из ' + total));
    const key = el('div', 'dw-keys');
    key.append(el('span', 'dw-has', 'Есть'));
    if (hasNext) key.append(el('span', 'dw-next', 'Следующий'));
    key.append(el('span', '', 'Нет'));
    summary.append(key);
    const hint = el('p', 'dw-hint', 'А — заранее, Б — перед матчем, В — у старта.');
    hint.id = 'dw-snap-hint';
    panel.append(header, hint, summary, list);
    const built = document.body.dataset.built;
    if (built && /(?:Z|[+-]\d\d:\d\d)$/.test(built) && Number.isFinite(Date.parse(built))) {
      const dt = new Date(built).toLocaleString('ru-RU', {
        timeZone: 'Europe/Moscow', day:'2-digit', month:'2-digit', year:'numeric',
        hour:'2-digit', minute:'2-digit'
      });
      panel.append(el('div', 'dw-stamp', 'Страница собрана ' + dt + ' МСК'));
    }
    box.replaceChildren(panel);
    box.showModal();
  }

  function mount() {
    const bar = main.querySelector('.head[data-day] .daynav');
    if (!bar || bar.querySelector('.dw-open') || !main.querySelector('article.match[data-match] .track li')) return;
    if (!box.isConnected) document.body.append(box);
    const button = el('button', 'btn dw-open');
    button.type = 'button';
    button.setAttribute('aria-haspopup', 'dialog');
    button.setAttribute('aria-controls', box.id);
    button.setAttribute('aria-label', 'Снимки дня');
    button.title = 'Снимки дня';
    button.innerHTML = '<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 7.5 12 2l10 5.5L12 13zM2 12l10 5.5L22 12M2 16.5 12 22l10-5.5"/></svg><span>Снимки</span>';
    button.onclick = inspect;
    bar.append(button);
  }

  mount();
  // app.js меняет детей #main при обновлении. Переиспользуем тот же диалог.
  new MutationObserver(() => {
    if (box.open && !main.querySelector('.dw-open')) box.close();
    mount();
  }).observe(main, { childList: true });
})();
