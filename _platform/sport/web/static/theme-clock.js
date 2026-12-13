/* Arena: the design follows the same Moscow clock displayed in the header. */
(() => {
  "use strict";
  const root = document.documentElement;
  const key = "arena-theme-until-period-change";
  const fmt = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/Moscow", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", hourCycle: "h23"
  });
  const parts = time => Object.fromEntries(fmt.formatToParts(time).map(p => [p.type, p.value]));
  let temporary;
  function period(time) {
    const now = parts(time), hour = Number(now.hour) % 24;
    const theme = hour >= 7 && hour < 19 ? "light" : "dark";
    // The night runs across midnight, so its key uses the date it started.
    const date = hour >= 7 ? now : parts(time - 12 * 60 * 60 * 1000);
    return {theme, id: date.year + "-" + date.month + "-" + date.day + "-" + theme};
  }
  function stored() {
    try { return JSON.parse(localStorage.getItem(key)); }
    catch (_) { return temporary; }
  }
  function apply(time = Date.now()) {
    const current = period(time), choice = stored();
    const theme = choice?.id === current.id && (choice.theme === "light" || choice.theme === "dark")
      ? choice.theme : current.theme;
    if (root.dataset.theme === theme) return false;
    root.dataset.theme = theme;
    return true;
  }
  function choose(theme, time = Date.now()) {
    if (theme !== "light" && theme !== "dark") return;
    temporary = {id: period(time).id, theme};
    try { localStorage.setItem(key, JSON.stringify(temporary)); }
    catch (_) { /* A browser that blocks storage still switches this page. */ }
    root.dataset.theme = theme;
  }
  window.ArenaThemeClock = Object.freeze({apply, choose});
  apply();
})();
