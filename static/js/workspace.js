/* The working window: tabs like 1C «Такси» (templates/ui/workspace.html).
 *
 * Each tab is a frame of this same site. A hidden frame stays as it was, so typed values,
 * filters and scroll survive switching. Pages inside talk back through window.ErpTabs
 * (static/js/embedded.js): links opened in a new tab, unsaved forms, keys.
 * Open tabs are kept in localStorage per user and come back after F5 or a new sign-in.
 * localStorage belongs to one port, so each company (its own port) keeps its own tabs.
 */
(function () {
  "use strict";

  var root = document.getElementById("ws");
  if (!root) return;
  // The workplace never opens inside its own tab: show the home page there instead.
  if (window.top !== window) {
    location.replace(root.dataset.home);
    return;
  }

  var HOME = root.dataset.home;
  var LIMIT = parseInt(root.dataset.limit, 10) || 10;
  var KEY = "erp-tabs:" + root.dataset.user;
  // Page titles end with « — <company> ERP» (templates/base.html); a tab shows the part before it.
  var SUFFIX = root.dataset.titleSuffix || "";
  var HOME_ICON = '<svg class="h-4 w-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/></svg>';

  var strip = document.getElementById("ws-strip");
  var frames = document.getElementById("ws-frames");
  var countBox = document.getElementById("ws-count");
  var menu = document.getElementById("ws-menu");
  var toastBox = document.getElementById("ws-toast");
  var dialog = document.getElementById("ws-dialog");
  var nav = document.querySelector("[data-ws-nav]");
  var navToggle = document.getElementById("nav-toggle");
  var arrows = document.querySelectorAll("[data-ws-scroll]");

  var tabs = [];
  var active = null;
  var api = (window.ErpTabs = { unloading: false, leaving: false });

  // ---- addresses ----

  /** Path and query of a page of this site that may live in a tab, or null. */
  function localPath(href) {
    var url;
    try {
      url = new URL(href, location.href);
    } catch (e) {
      return null;
    }
    if (url.origin !== location.origin) return null;
    if (/^\/(login|logout|admin)(\/|$)/.test(url.pathname)) return null;
    if (url.pathname === "/") return HOME;
    return url.pathname + url.search;
  }

  // ---- one tab ----

  function makeTab(url, title, pinned) {
    var tab = { url: url, origin: url, title: "", section: "", pinned: !!pinned, dirty: false, loaded: false };
    var el = document.createElement("div");
    el.className = "ws-tab" + (tab.pinned ? " is-pinned" : "");
    el.setAttribute("role", "tab");
    el.tabIndex = -1;
    el.innerHTML =
      (tab.pinned ? HOME_ICON : "") +
      '<span class="ws-tab-title"></span><span class="ws-dot" title="Есть несохранённые данные" hidden></span>' +
      (tab.pinned ? "" : '<button type="button" class="ws-close" tabindex="-1" aria-label="Закрыть вкладку" title="Закрыть (Alt+W)">×</button>');
    el.addEventListener("click", function (event) {
      if (event.target.closest(".ws-close")) closeTabs([tab]);
      else activate(tab);
    });
    el.addEventListener("mousedown", function (event) {
      if (event.button === 1) event.preventDefault();
    });
    el.addEventListener("auxclick", function (event) {
      if (event.button !== 1) return;
      event.preventDefault();
      if (!tab.pinned) closeTabs([tab]);
    });
    el.addEventListener("contextmenu", function (event) {
      event.preventDefault();
      openTabMenu(tab, event.clientX, event.clientY);
    });
    var frame = document.createElement("iframe");
    frame.className = "ws-frame";
    frame.addEventListener("load", function () {
      frameLoaded(tab);
    });
    tab.el = el;
    tab.frame = frame;
    strip.appendChild(el);
    frames.appendChild(frame);
    setTitle(tab, title || "Загрузка…");
    tabs.push(tab);
    return tab;
  }

  function load(tab) {
    if (tab.loaded) return;
    tab.loaded = true;
    tab.frame.src = tab.url;
  }

  function setTitle(tab, title) {
    tab.title = title;
    tab.el.querySelector(".ws-tab-title").textContent = title;
    tab.el.title = title;
    tab.frame.title = title;
  }

  function setDirty(tab, dirty) {
    tab.dirty = dirty;
    tab.el.querySelector(".ws-dot").hidden = !dirty;
  }

  function isDirty(tab) {
    try {
      var doc = tab.frame.contentDocument;
      return !!(doc && doc.querySelector("form[data-dirty='1']:not([data-clean='1'])"));
    } catch (e) {
      return false;
    }
  }

  function pageTitle(doc) {
    var heading = doc.querySelector("[data-tab-title]");
    var text = heading ? heading.textContent.replace(/\s+/g, " ").trim() : "";
    var title = doc.title;
    if (SUFFIX && title.slice(-SUFFIX.length) === SUFFIX) title = title.slice(0, -SUFFIX.length);
    return text || title.trim() || "Без названия";
  }

  function frameLoaded(tab) {
    var win, doc;
    try {
      win = tab.frame.contentWindow;
      doc = tab.frame.contentDocument;
    } catch (e) {
      return;
    }
    if (!win || !doc || win.location.href === "about:blank") return;
    if (/^\/login\//.test(win.location.pathname)) {
      leave(root.dataset.login || "/login/");
      return;
    }
    tab.url = win.location.pathname + win.location.search;
    tab.section = (doc.body && doc.body.getAttribute("data-section")) || "";
    setTitle(tab, tab.pinned ? "Главная" : pageTitle(doc));
    setDirty(tab, false);
    if (tab === active) syncSidebar();
    save();
  }

  function byWindow(win) {
    for (var i = 0; i < tabs.length; i++) {
      if (tabs[i].frame.contentWindow === win) return tabs[i];
    }
    return null;
  }

  // ---- switching, opening, closing ----

  function activate(tab, keepFocus) {
    if (!tab) return;
    active = tab;
    load(tab);
    tabs.forEach(function (one) {
      var on = one === tab;
      one.el.classList.toggle("is-active", on);
      one.el.setAttribute("aria-selected", on ? "true" : "false");
      one.frame.classList.toggle("is-active", on);
    });
    tab.el.scrollIntoView({ block: "nearest", inline: "nearest" });
    syncSidebar();
    updateBar();
    save();
    if (!keepFocus) {
      try {
        tab.frame.contentWindow.focus();
      } catch (e) {}
    }
  }

  function find(test) {
    for (var i = 0; i < tabs.length; i++) {
      if (test(tabs[i])) return tabs[i];
    }
    return null;
  }

  function openNew(url, title) {
    var open = find(function (tab) {
      return tab.url === url;
    });
    if (open) return activate(open);
    if (tabs.length >= LIMIT) {
      toast("Открыто " + LIMIT + " вкладок — это предел", "Закройте ненужную вкладку, затем откройте снова.");
      return;
    }
    activate(makeTab(url, title));
  }

  /** A sidebar item: switch to the tab that already shows this section, or open it. */
  function openFromMenu(url, title) {
    var open = find(function (tab) {
      return tab.origin === url || tab.url === url;
    });
    if (open) return activate(open);
    openNew(url, title);
  }

  function removeTabs(list) {
    var index = tabs.indexOf(active);
    list.forEach(function (tab) {
      if (tab.pinned) return;
      tab.el.remove();
      tab.frame.remove();
      tabs.splice(tabs.indexOf(tab), 1);
    });
    if (tabs.indexOf(active) === -1) activate(tabs[Math.min(index, tabs.length - 1)] || tabs[0]);
    else {
      updateBar();
      save();
    }
  }

  function closeTabs(list) {
    list = list.filter(function (tab) {
      return !tab.pinned;
    });
    if (!list.length) return;
    var dirty = list.filter(isDirty);
    if (!dirty.length) return removeTabs(list);
    var title = dirty.length === 1 ? "Закрыть «" + dirty[0].title + "»?" : "Закрыть вкладки?";
    var text =
      dirty.length === 1
        ? "В форме есть несохранённые данные. Если закрыть вкладку, они пропадут."
        : "Несохранённые данные есть во вкладках: " + dirty.length + ". Если закрыть, они пропадут.";
    if (dirty.length === 1) activate(dirty[0], true);
    ask(title, text, "Закрыть без сохранения").then(function (yes) {
      if (yes) removeTabs(list);
    });
  }

  function step(delta) {
    var index = tabs.indexOf(active);
    activate(tabs[(index + delta + tabs.length) % tabs.length]);
  }

  // ---- sidebar ----

  function syncSidebar() {
    if (!nav || !active) return;
    nav.querySelectorAll("[data-section-link]").forEach(function (link) {
      var on = link.dataset.sectionLink === active.section;
      link.classList.toggle("is-active", on);
      if (on) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    });
    nav.querySelectorAll("[data-section-items]").forEach(function (box) {
      box.hidden = box.dataset.sectionItems !== active.section;
    });
    nav.querySelectorAll(".nav-item").forEach(function (link) {
      var href = link.getAttribute("href");
      link.classList.toggle("is-active", href === active.url || href === active.origin);
    });
  }

  if (nav) {
    nav.addEventListener("click", function (event) {
      var link = event.target.closest("a[href]");
      if (!link) return;
      event.preventDefault();
      // A section with lists only unfolds them, as in 1C «Такси»; the lists open tabs.
      var box = link.dataset.sectionLink && nav.querySelector("[data-section-items='" + link.dataset.sectionLink + "']");
      if (box && !(event.ctrlKey || event.metaKey)) {
        nav.querySelectorAll("[data-section-items]").forEach(function (one) {
          one.hidden = one !== box;
        });
        nav.querySelectorAll("[data-section-link]").forEach(function (one) {
          one.classList.toggle("is-active", one === link);
        });
        return;
      }
      var url = localPath(link.getAttribute("href"));
      var title = link.dataset.label || link.textContent.replace(/\s+/g, " ").trim();
      if (!url) return;
      if (event.ctrlKey || event.metaKey) openNew(url, title);
      else openFromMenu(url, title);
      if (navToggle) navToggle.checked = false;
    });
    nav.addEventListener("auxclick", function (event) {
      var link = event.target.closest("a[href]");
      if (!link || event.button !== 1) return;
      event.preventDefault();
      var url = localPath(link.getAttribute("href"));
      if (url) openNew(url, link.dataset.label || link.textContent.replace(/\s+/g, " ").trim());
    });
  }
  var logo = document.querySelector("[data-ws-home]");
  if (logo) {
    logo.addEventListener("click", function (event) {
      event.preventDefault();
      activate(tabs[0]);
    });
  }

  // ---- bar: scroll, counter ----

  function updateBar() {
    countBox.textContent = tabs.length + " / " + LIMIT;
    var overflow = strip.scrollWidth > strip.clientWidth + 1;
    arrows.forEach(function (arrow) {
      arrow.hidden = !overflow;
    });
  }

  arrows.forEach(function (arrow) {
    arrow.addEventListener("click", function () {
      strip.scrollBy({ left: Number(arrow.dataset.wsScroll) * strip.clientWidth * 0.6, behavior: "smooth" });
    });
  });
  strip.addEventListener(
    "wheel",
    function (event) {
      if (Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;
      strip.scrollLeft += event.deltaY;
      event.preventDefault();
    },
    { passive: false }
  );
  window.addEventListener("resize", updateBar);

  // ---- tab menu ----

  function hideMenu() {
    menu.hidden = true;
    menu.innerHTML = "";
  }

  function openTabMenu(tab, x, y) {
    var others = tabs.filter(function (one) {
      return one !== tab && !one.pinned;
    });
    var items = [
      ["Закрыть", "Alt+W", tab.pinned, function () { closeTabs([tab]); }],
      ["Закрыть другие", "", !others.length, function () { closeTabs(others); }],
      ["Закрыть все", "", tabs.length < 2, function () { closeTabs(tabs.slice()); }],
      null,
      ["Обновить", "", false, function () { reload(tab); }],
      ["Копировать ссылку", "", false, function () { copyLink(tab); }],
    ];
    menu.innerHTML = "";
    items.forEach(function (item) {
      if (!item) return menu.appendChild(document.createElement("hr"));
      var button = document.createElement("button");
      button.type = "button";
      button.setAttribute("role", "menuitem");
      button.disabled = item[2];
      button.innerHTML = "<span></span>" + (item[1] ? "<kbd>" + item[1] + "</kbd>" : "");
      button.firstChild.textContent = item[0];
      button.addEventListener("click", function () {
        hideMenu();
        item[3]();
      });
      menu.appendChild(button);
    });
    menu.hidden = false;
    var width = menu.offsetWidth;
    var height = menu.offsetHeight;
    menu.style.left = Math.max(8, Math.min(x, window.innerWidth - width - 8)) + "px";
    menu.style.top = Math.max(8, Math.min(y, window.innerHeight - height - 8)) + "px";
    var first = menu.querySelector("button:not(:disabled)");
    if (first) first.focus();
  }

  document.addEventListener("mousedown", function (event) {
    if (!menu.hidden && !menu.contains(event.target)) hideMenu();
  });
  window.addEventListener("blur", hideMenu);

  function reload(tab) {
    activate(tab);
    if (!tab.loaded) return;
    try {
      tab.frame.contentWindow.location.reload();
    } catch (e) {
      tab.frame.src = tab.url;
    }
  }

  function copyLink(tab) {
    var link = location.origin + tab.url;
    if (navigator.clipboard) {
      navigator.clipboard.writeText(link).then(function () {
        toast("Ссылка скопирована", link);
      });
    }
  }

  // ---- toast and question ----

  var toastTimer = null;
  function toast(title, text) {
    toastBox.innerHTML = '<b class="block font-semibold"></b><span></span>';
    toastBox.firstChild.textContent = title;
    toastBox.lastChild.textContent = text || "";
    toastBox.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      toastBox.hidden = true;
    }, 5000);
  }

  function ask(title, text, yes) {
    return new Promise(function (resolve) {
      document.getElementById("ws-dialog-title").textContent = title;
      document.getElementById("ws-dialog-text").textContent = text;
      document.getElementById("ws-dialog-ok").textContent = yes;
      dialog.returnValue = "";
      dialog.addEventListener(
        "close",
        function () {
          resolve(dialog.returnValue === "close");
          if (active) activate(active);
        },
        { once: true }
      );
      dialog.showModal();
    });
  }

  // ---- keys: Alt+← / Alt+→ next tab, Alt+W close ----

  function onKey(event) {
    if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return false;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      step(event.key === "ArrowLeft" ? -1 : 1);
      return true;
    }
    if (event.code === "KeyW") {
      if (active && !active.pinned) closeTabs([active]);
      return true;
    }
    return false;
  }

  window.addEventListener(
    "keydown",
    function (event) {
      if (event.key === "Escape" && !menu.hidden) return hideMenu();
      if (onKey(event)) event.preventDefault();
    },
    true
  );

  // ---- leaving the window ----

  function leave(url) {
    api.leaving = true;
    location.href = url;
  }

  window.addEventListener("beforeunload", function (event) {
    // Pages in the tabs skip their own question while the whole window is closing.
    api.unloading = true;
    setTimeout(function () {
      api.unloading = false;
    }, 0);
    if (api.leaving) return;
    if (tabs.some(isDirty)) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  var logout = document.querySelector("[data-ws-logout]");
  if (logout) {
    logout.addEventListener("submit", function (event) {
      if (logout.dataset.confirmed === "1") return;
      var dirty = tabs.filter(isDirty);
      var done = function () {
        localStorage.removeItem(KEY);
        api.leaving = true;
        logout.dataset.confirmed = "1";
        logout.submit();
      };
      event.preventDefault();
      if (!dirty.length) return done();
      ask("Выйти из программы?", "Несохранённые данные есть во вкладках: " + dirty.length + ". После выхода они пропадут.", "Выйти без сохранения").then(
        function (yes) {
          if (yes) done();
        }
      );
    });
  }

  // ---- other companies: the same program on another port, opened in this window ----

  var companyButton = document.getElementById("ws-company-button");
  var companyMenu = document.getElementById("ws-company-menu");

  function showCompanies(open) {
    if (!companyMenu) return;
    companyMenu.hidden = !open;
    companyButton.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) {
      var first = companyMenu.querySelector("a:not([aria-current])") || companyMenu.querySelector("a");
      if (first) first.focus();
    }
  }

  if (companyButton && companyMenu) {
    companyButton.addEventListener("click", function () {
      showCompanies(companyMenu.hidden);
    });
    document.addEventListener("mousedown", function (event) {
      if (!companyMenu.hidden && !companyMenu.contains(event.target) && !companyButton.contains(event.target)) showCompanies(false);
    });
    companyMenu.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        showCompanies(false);
        companyButton.focus();
      }
    });
    companyMenu.addEventListener("click", function (event) {
      var link = event.target.closest("a[data-company-link]");
      if (!link) return;
      event.preventDefault();
      showCompanies(false);
      if (link.getAttribute("aria-current") === "true") return;
      var dirty = tabs.filter(isDirty);
      if (!dirty.length) return leave(link.href);
      ask(
        "Перейти в «" + link.dataset.label + "»?",
        "Несохранённые данные есть во вкладках: " + dirty.length + ". Если перейти, они пропадут.",
        "Перейти без сохранения"
      ).then(function (yes) {
        if (yes) leave(link.href);
      });
    });
  }

  // ---- storage ----

  function save() {
    try {
      localStorage.setItem(
        KEY,
        JSON.stringify({
          tabs: tabs.map(function (tab) {
            return { url: tab.url, origin: tab.origin, title: tab.title };
          }),
          active: tabs.indexOf(active),
        })
      );
    } catch (e) {}
  }

  function restore() {
    var saved = null;
    try {
      saved = JSON.parse(localStorage.getItem(KEY) || "null");
    } catch (e) {}
    makeTab(HOME, "Главная", true);
    if (saved && Array.isArray(saved.tabs)) {
      saved.tabs.slice(1).forEach(function (row) {
        var url = row && localPath(row.url);
        if (!url || url === HOME || tabs.length >= LIMIT) return;
        var tab = makeTab(url, String(row.title || ""));
        tab.origin = localPath(row.origin) || url;
      });
    }
    var index = saved && saved.active > 0 && saved.active < tabs.length ? saved.active : 0;
    activate(tabs[index]);
  }

  // ---- what the pages in the tabs call ----

  api.open = function (href, title) {
    var url = localPath(href);
    if (!url) return false;
    openNew(url, title);
    return true;
  };
  api.refresh = function (win) {
    var tab = byWindow(win);
    if (tab) setDirty(tab, isDirty(tab));
  };
  api.isPinned = function (win) {
    var tab = byWindow(win);
    return !!(tab && tab.pinned);
  };
  api.key = onKey;

  restore();
})();
