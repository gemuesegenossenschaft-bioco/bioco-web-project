/**
 * Shows the environment badge where the admin bar is not visible (#340).
 * It is added in the browser beside the editor, never to the edited content.
 */
(function () {
  'use strict';

  function isBuilder(frame) {
    try {
      return new URLSearchParams(frame.location.search).has('et_fb');
    } catch (error) {
      return false; // Other origin.
    }
  }

  function start() {
    var badge = window.biocoEnvironment;
    if (!badge) return;
    var bar = document.getElementById('wpadminbar');

    // The outer window carries the badge, not the page preview inside the builder.
    if (window.parent !== window) {
      if (isBuilder(window.parent)) {
        var copy = document.getElementById('wp-admin-bar-bioco-environment');
        if (copy) copy.remove();
        return;
      }
      if (!isBuilder(window)) return;
    }

    var floating = document.createElement('aside');
    floating.className = 'bioco-environment bioco-environment--floating bioco-environment--' + badge.environment;
    floating.setAttribute('aria-label', 'Umgebung');
    [['strong', badge.label], ['span', badge.hint], ['a', badge.link]].forEach(function (part) {
      if (!part[1]) return;
      var element = document.createElement(part[0]);
      element.textContent = part[1];
      if (part[0] === 'a') {
        element.href = badge.url;
        element.target = '_blank';
        element.rel = 'noopener';
      }
      floating.append(element, ' ');
    });

    function update() {
      var item = document.getElementById('wp-admin-bar-bioco-environment');
      floating.hidden = !!item && item.getClientRects().length > 0;
    }
    update();
    document.body.appendChild(floating);
    // The builder and the full-screen block editor hide the bar after loading.
    if (bar && window.ResizeObserver) new ResizeObserver(update).observe(bar);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
