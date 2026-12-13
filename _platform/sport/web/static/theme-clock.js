/* Arena follows the operating system by default. */
(() => {
  "use strict";
  const root = document.documentElement;
  const preference = window.matchMedia("(prefers-color-scheme: dark)");
  let manual;
  function apply() {
    const theme = manual ?? (preference.matches ? "dark" : "light");
    if (root.dataset.theme === theme) return false;
    root.dataset.theme = theme;
    return true;
  }
  function choose(theme) {
    if (theme !== "light" && theme !== "dark") return;
    manual = theme;
    apply();
  }
  function systemChanged() {
    manual = undefined;
    if (apply()) window.dispatchEvent(new Event("arena-system-theme"));
  }
  if (preference.addEventListener) preference.addEventListener("change", systemChanged);
  else preference.addListener(systemChanged);
  window.ArenaThemeClock = Object.freeze({apply, choose});
  apply();
})();
