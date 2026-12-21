/* A page inside a workplace tab (static/js/workspace.js runs the tabs).
 *
 * A plain click keeps the link in this tab. Ctrl+click, the middle button and «Открыть в новой
 * вкладке» from the right-click menu open a new tab of the workplace. Links on the pinned «Главная»
 * always open a new tab, so the home page stays. Unsaved forms, the tab keys and ← → are passed up.
 * On a page opened on its own this file does nothing.
 */
(function () {
  "use strict";

  if (window.top === window) return;
  var host;
  try {
    host = window.parent.ErpTabs;
  } catch (e) {
    return;
  }
  if (!host) return;

  window.ErpEmbedded = {
    // fresh: always a new window (Ctrl+click); otherwise the window that shows the page now, or a new one.
    open: function (href, title, fresh) {
      return host.open(href, title, !!fresh);
    },
    pinned: function () {
      return host.isPinned(window);
    },
    unloading: function () {
      return host.unloading || host.leaving;
    },
  };

  function textOf(link) {
    return link.textContent.replace(/\s+/g, " ").trim();
  }

  /** A link to a page of this site that may open in a tab, or null. */
  function linkOf(event) {
    var link = event.target.closest ? event.target.closest("a[href]") : null;
    if (!link || link.hasAttribute("download") || link.target === "_blank") return null;
    var href = link.getAttribute("href");
    if (!href || href.charAt(0) === "#" || /^(javascript|mailto|tel):/i.test(href)) return null;
    if (link.origin !== location.origin) return null;
    return link;
  }

  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button !== 0) return;
    var link = linkOf(event);
    if (!link) return;
    var fresh = event.ctrlKey || event.metaKey || event.shiftKey;
    if (fresh || host.isPinned(window)) {
      if (host.open(link.href, textOf(link), fresh)) event.preventDefault();
    }
  });

  document.addEventListener("mousedown", function (event) {
    if (event.button === 1 && linkOf(event)) event.preventDefault();
  });
  document.addEventListener("auxclick", function (event) {
    if (event.button !== 1) return;
    var link = linkOf(event);
    if (link && host.open(link.href, textOf(link), true)) event.preventDefault();
  });

  // Right-click on a link: our small menu. Shift + right-click still gives the browser's own.
  var menu = null;
  function hideMenu() {
    if (menu) menu.remove();
    menu = null;
  }
  document.addEventListener("contextmenu", function (event) {
    hideMenu();
    if (event.shiftKey) return;
    var link = linkOf(event);
    if (!link) return;
    event.preventDefault();
    menu = document.createElement("div");
    menu.className = "link-menu";
    menu.setAttribute("role", "menu");
    var items = [
      ["Открыть", "", function () {
        if (host.isPinned(window)) host.open(link.href, textOf(link), false);
        else location.href = link.href;
      }],
      ["Открыть в новой вкладке", "Ctrl+клик", function () { host.open(link.href, textOf(link), true); }],
      null,
      ["Копировать ссылку", "", function () { if (navigator.clipboard) navigator.clipboard.writeText(link.href); }],
    ];
    items.forEach(function (item) {
      if (!item) return menu.appendChild(document.createElement("hr"));
      var button = document.createElement("button");
      button.type = "button";
      button.setAttribute("role", "menuitem");
      button.innerHTML = "<span></span>" + (item[1] ? "<kbd>" + item[1] + "</kbd>" : "");
      button.firstChild.textContent = item[0];
      button.addEventListener("click", function () {
        hideMenu();
        item[2]();
      });
      menu.appendChild(button);
    });
    document.body.appendChild(menu);
    var width = menu.offsetWidth;
    var height = menu.offsetHeight;
    menu.style.left = Math.max(8, Math.min(event.clientX, window.innerWidth - width - 8)) + "px";
    menu.style.top = Math.max(8, Math.min(event.clientY, window.innerHeight - height - 8)) + "px";
    menu.querySelector("button").focus();
  });
  document.addEventListener("mousedown", function (event) {
    if (menu && !menu.contains(event.target)) hideMenu();
  });
  window.addEventListener("scroll", hideMenu, true);
  window.addEventListener("blur", hideMenu);

  // ← and → in the page's title: where this window has been (static/js/workspace.js shows and enables them).
  document.addEventListener("click", function (event) {
    var button = event.target.closest ? event.target.closest("[data-page-go]") : null;
    if (!button || button.disabled) return;
    event.preventDefault();
    host.go(window, Number(button.getAttribute("data-page-go")));
  });

  // Tab keys work while the cursor is in the page.
  document.addEventListener(
    "keydown",
    function (event) {
      if (event.key === "Escape" && menu) return hideMenu();
      if (host.key(event)) event.preventDefault();
    },
    true
  );

  // The dot on the tab: is there an unsaved form here.
  function refresh() {
    setTimeout(function () {
      host.refresh(window);
    }, 0);
  }
  document.addEventListener("input", refresh, true);
  document.addEventListener("change", refresh, true);
  document.addEventListener("submit", refresh, true);
})();
