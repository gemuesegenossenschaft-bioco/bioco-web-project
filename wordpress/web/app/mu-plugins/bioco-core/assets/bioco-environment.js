/**
 * Shows the environment badge where the admin bar cannot (#340): bar hidden or
 * covered, or no room left in it. The outermost window carries the badge. It is
 * added in the browser beside the editor, never to the edited content.
 */
(function () {
  'use strict';

  var CROWDED = 'bioco-environment-crowded';

  function item() {
    return document.getElementById('wp-admin-bar-bioco-environment');
  }

  function isBuilder() {
    return new URLSearchParams(window.location.search).has('et_fb');
  }

  /** Does a window around this one show the badge, or is it still loading? */
  function ownedByOuterWindow() {
    for (var frame = window; frame !== frame.parent;) {
      frame = frame.parent;
      try {
        if (frame.biocoEnvironment || frame.document.readyState === 'loading') return true;
      } catch (error) {
        // Other origin: it has no badge of ours.
      }
    }
    return false;
  }

  function isVisible(node) {
    if (!node || !node.getClientRects().length) return false;
    if (node.checkVisibility && !node.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
    if (getComputedStyle(node).visibility === 'hidden') return false;
    var box = node.getBoundingClientRect();
    var bar = document.getElementById('wpadminbar');
    if (box.bottom <= 0) return !bar || getComputedStyle(bar).position !== 'fixed'; // Scrolled away on phones.
    if (box.top >= window.innerHeight || box.right <= 0 || box.left >= window.innerWidth) return false;
    var top = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
    // Dialogs may dim the bar for a moment. An editor laid over it replaces it.
    return !top || node.contains(top) || !(top.tagName === 'IFRAME' || isBuilder());
  }

  /** Do all items still fit into one row beside the badge? */
  function isCrowded() {
    var bar = document.getElementById('wpadminbar');
    if (!bar || !item()) return false;
    var top = bar.getBoundingClientRect().top;
    return Array.prototype.some.call(bar.querySelectorAll('.quicklinks > ul > li'), function (entry) {
      var box = entry.getBoundingClientRect();
      return box.width > 0 && (box.top - top > 10 || box.right > document.documentElement.clientWidth + 1);
    });
  }

  function start() {
    var badge = window.biocoEnvironment;
    if (!badge) return;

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
      var node = item();
      if (ownedByOuterWindow()) {
        if (node) node.remove();
        floating.hidden = true;
        return;
      }
      floating.hidden = (window.parent !== window && !isBuilder()) || isVisible(node);
    }

    function measure() {
      document.documentElement.classList.remove(CROWDED);
      document.documentElement.classList.toggle(CROWDED, isCrowded());
      update();
    }

    document.body.appendChild(floating);
    measure();
    window.addEventListener('load', measure);
    window.addEventListener('resize', measure);
    if (window.ResizeObserver) {
      var observer = new ResizeObserver(measure);
      document.querySelectorAll('#wpadminbar, #wpadminbar .quicklinks > ul').forEach(function (part) {
        observer.observe(part);
      });
    }
    // No event tells that another element now covers the bar or that it became invisible.
    window.setInterval(update, 1000);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
