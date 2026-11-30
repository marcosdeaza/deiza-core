/*
 * Deiza para escritorio: actualización casi obligatoria desde la web (27/11/2026).
 * La vista Chat de la app carga deiza.org, así que este script llega también a las versiones ya
 * instaladas (1.1.6+), que exponen window.deizaDesktop.update. Si la app anuncia una versión nueva,
 * empieza la descarga sola (Windows y macOS) y, cuando está lista, pide reiniciar con un aviso que
 * vuelve a salir cada 2 horas si se pospone. En el navegador no hace nada.
 */
(function () {
  'use strict';
  var b = window.deizaDesktop;
  if (!b || !b.isDesktop || !b.update || typeof b.update.state !== 'function') return;

  var LATER_KEY = 'deiza_desktop_update_later';
  var LATER_MS = 2 * 60 * 60 * 1000;
  var platform = String(b.platform || '');
  var autoStart = platform === 'win32' || platform === 'darwin';
  var started = {};
  var shown = null;

  var en = /^en/i.test(document.documentElement.lang || navigator.language || '');
  var TXT = en ? {
    titleReady: 'Deiza {v} is ready',
    titleAvail: 'A new version of Deiza is available',
    body: 'Update now to keep Deiza working smoothly. It takes a few seconds and your chats and sessions are kept.',
    restart: 'Restart and update', update: 'Update now', later: 'Later', working: 'Downloading… {p}%',
  } : {
    titleReady: 'Deiza {v} está lista',
    titleAvail: 'Hay una versión nueva de Deiza',
    body: 'Actualiza para que Deiza siga funcionando sin cortes. Tarda unos segundos y tus chats y sesiones se conservan.',
    restart: 'Reiniciar y actualizar', update: 'Actualizar ahora', later: 'Más tarde', working: 'Descargando… {p} %',
  };
  var fill = function (s, o) { return s.replace(/\{(\w+)\}/g, function (_, k) { return o[k] == null ? '' : String(o[k]); }); };

  function snoozed() {
    try { return Date.now() < Number(localStorage.getItem(LATER_KEY) || 0); } catch (e) { return false; }
  }
  function snooze() {
    try { localStorage.setItem(LATER_KEY, String(Date.now() + LATER_MS)); } catch (e) { /* private mode */ }
    close();
    setTimeout(function () { b.update.state().then(onState).catch(function () {}); }, LATER_MS + 1000);
  }
  function close() {
    if (shown) { shown.remove(); shown = null; }
  }

  function el(tag, css, text) {
    var e = document.createElement(tag);
    if (css) e.style.cssText = css;
    if (text != null) e.textContent = text;
    return e;
  }

  function show(s) {
    if (!document.body) { document.addEventListener('DOMContentLoaded', function () { show(s); }, { once: true }); return; }
    close();
    var ready = s.state === 'ready';
    var wrap = el('div', 'position:fixed;inset:0;z-index:2147483000;display:grid;place-items:center;background:rgba(14,11,10,.62);backdrop-filter:blur(3px);-webkit-backdrop-filter:blur(3px);font:15px/1.55 Inter,system-ui,sans-serif');
    wrap.setAttribute('role', 'dialog');
    wrap.setAttribute('aria-modal', 'true');
    wrap.id = 'deiza-desktop-update';
    var card = el('div', 'width:min(420px,calc(100vw - 40px));background:#1f1a18;color:#ebe6e0;border:1px solid rgba(235,230,224,.09);border-radius:16px;padding:26px 26px 22px;box-shadow:0 24px 60px rgba(0,0,0,.45)');
    var dot = el('div', 'width:10px;height:10px;border-radius:50%;background:hsl(205 88% 64%);box-shadow:0 0 0 5px hsl(205 88% 64% / .16);margin-bottom:18px');
    var h = el('div', 'font:400 25px/1.2 "Playfair Display",Georgia,serif;margin:0 0 10px', fill(ready ? TXT.titleReady : TXT.titleAvail, { v: s.version || '' }));
    var p = el('p', 'margin:0 0 22px;color:#a8998a', TXT.body);
    var row = el('div', 'display:flex;gap:10px;justify-content:flex-end;align-items:center');
    var later = el('button', 'font:500 14px Inter,system-ui,sans-serif;background:transparent;color:#a8998a;border:0;height:38px;padding:0 12px;border-radius:11px;cursor:pointer', TXT.later);
    var go = el('button', 'font:500 14px Inter,system-ui,sans-serif;background:hsl(205 88% 56%);color:#fff;border:0;height:38px;padding:0 18px;border-radius:11px;cursor:pointer', ready ? TXT.restart : TXT.update);
    later.type = go.type = 'button';
    later.onclick = snooze;
    go.onclick = function () {
      if (ready) { b.update.restart(); return; }
      b.update.start();
      go.disabled = true;
      go.style.opacity = '.75';
      go.textContent = fill(TXT.working, { p: 0 });
    };
    row.appendChild(later);
    row.appendChild(go);
    card.appendChild(dot);
    card.appendChild(h);
    card.appendChild(p);
    card.appendChild(row);
    wrap.appendChild(card);
    document.body.appendChild(wrap);
    shown = wrap;
    shown._state = s.state;
    shown._go = go;
    go.focus();
  }

  function onState(s) {
    if (!s || !s.state) return;
    if (s.state === 'available') {
      if (autoStart && !started[s.version]) { started[s.version] = true; b.update.start(); return; }
      if (!autoStart && !snoozed() && !shown) show(s);
    } else if (s.state === 'downloading') {
      if (shown && shown._state === 'available') shown._go.textContent = fill(TXT.working, { p: s.pct || 0 });
    } else if (s.state === 'ready') {
      // .dmg / .deb that open their own installer: the app already opened it, nothing to restart into.
      if (s.method === 'open') { close(); return; }
      if (!snoozed() && !(shown && shown._state === 'ready')) show(s);
    } else if (s.state === 'installing' || s.state === 'idle') {
      close();
    }
  }

  try {
    if (typeof b.update.onChange === 'function') b.update.onChange(onState);
    b.update.state().then(onState).catch(function () {});
  } catch (e) { /* an older bridge without these calls: the app's own button still works */ }
})();
