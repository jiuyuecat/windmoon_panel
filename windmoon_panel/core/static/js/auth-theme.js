/* 登录 / 注册页共用的主题切换。
   登录页不加载 windmoon.js（那套是面板内部的完整脚本），但两页都要跟
   全站同一套约定：localStorage['wm-theme'] + data-theme + [data-theme-toggle]。 */
(function () {
  'use strict';

  var THEME_KEY = 'wm-theme';

  function storedTheme() {
    try {
      var t = localStorage.getItem(THEME_KEY);
      return (t === 'light' || t === 'dark') ? t : 'auto';
    } catch (e) { return 'auto'; }
  }
  function systemDark() {
    try { return window.matchMedia('(prefers-color-scheme: dark)').matches; }
    catch (e) { return false; }
  }
  function effectiveTheme() {
    var s = storedTheme();
    return s === 'auto' ? (systemDark() ? 'dark' : 'light') : s;
  }
  function syncToggle(eff) {
    var btn = document.querySelector('[data-theme-toggle]');
    if (!btn) return;
    btn.title = eff === 'dark' ? '切换到浅色' : '切换到深色';
    btn.setAttribute('aria-label', btn.title);
    var use = btn.querySelector('use');
    if (use) use.setAttribute('href', '/static/icons.svg#' + (eff === 'dark' ? 'i-sun-o' : 'i-moon-o'));
  }
  function applyTheme(t) {
    var explicit = (t === 'light' || t === 'dark' || t === 'auto');
    if (explicit) {
      try { localStorage.setItem(THEME_KEY, t); } catch (e) {}
    }
    var s = explicit ? t : storedTheme();
    var eff = s === 'auto' ? (systemDark() ? 'dark' : 'light') : s;
    document.documentElement.setAttribute('data-theme', eff);
    syncToggle(eff);
  }

  var themeBtn = document.querySelector('[data-theme-toggle]');
  if (themeBtn) {
    themeBtn.addEventListener('click', function () {
      applyTheme(effectiveTheme() === 'dark' ? 'light' : 'dark');
    });
  }
  try {
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function () {
      if (storedTheme() === 'auto') applyTheme('auto');
    });
  } catch (e) { /* 老浏览器忽略 */ }
  applyTheme();
})();
