/* The working window, like 1C «Такси» (templates/ui/workspace.html).
 *
 * Top bar: the blocks. A click opens the block's panel of lists and «Создать»; a link there opens
 * a window. On the left: «Избранное» (kept on the server, apps/ui/favorites.py) and the open windows.
 *
 * Each open window is a frame of this same site. A hidden frame stays as it was, so typed values,
 * filters and scroll survive switching. Each window remembers where it has been: ← and → in the
 * page's title walk back and forth. Pages inside talk back through window.ErpTabs
 * (static/js/embedded.js, static/js/favorites.js): links opened in a new window, unsaved forms, keys.
 * Open windows are kept in localStorage per user and come back after F5 or a new sign-in.
 * localStorage belongs to one port, so each company (its own port) keeps its own windows.
 *
 * A menu link goes to the window that shows that page now; a window that has moved on to another
 * page (a tab of the block, a document, «Создать») no longer answers for it, so a new one opens.
 * Ctrl+click and the middle button always open a new window.
 *
 * Up to LIMIT windows are open, but only the LIVE most recently used keep their page loaded. An
 * older one gives its page back and loads it again, at the same address and scroll, when opened.
 * A window with a form being filled in (or sent) keeps its page whatever happens.
 */
(function () {
  "use strict";

  var root = document.getElementById("ws");
  if (!root) return;
  // The workplace never opens inside its own window: show the home page there instead.
  if (window.top !== window) {
    location.replace(root.dataset.home);
    return;
  }

  var HOME = root.dataset.home;
  var LIMIT = parseInt(root.dataset.limit, 10) || 15;
  var LIVE = parseInt(root.dataset.live, 10) || 8;
  var KEY = "erp-tabs:" + root.dataset.user;
  var HISTORY = 50;
  // Page titles end with « — <company> ERP» (templates/base.html); a window shows the part before it.
  var SUFFIX = root.dataset.titleSuffix || "";
  var HOME_ICON = '<svg class="h-4 w-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/></svg>';
  var PAGE_ICON = '<svg class="h-4 w-4 shrink-0 text-slate-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 3h7l5 5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zM14 3v5h5"/></svg>';
  var FAILED = "Не получилось. Обновите страницу (F5) и попробуйте снова.";

  var strip = document.getElementById("ws-strip");
  var frames = document.getElementById("ws-frames");
  var countBox = document.getElementById("ws-count");
  var menu = document.getElementById("ws-menu");
  var toastBox = document.getElementById("ws-toast");
  var dialog = document.getElementById("ws-dialog");
  var nav = document.querySelector("[data-ws-nav]");
  var panelLayer = document.getElementById("ws-panel");
  var favList = document.getElementById("ws-fav-list");
  var favEmpty = document.getElementById("ws-fav-empty");
  var asideToggle = document.querySelector("[data-ws-aside-toggle]");

  var tabs = [];
  var active = null;
  var clock = 0;
  var favorites = [];
  var api = (window.ErpTabs = { unloading: false, leaving: false });

  // ---- addresses ----

  /** Path and query of a page of this site that may live in a window, or null. */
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

  function pathOf(url) {
    var cut = url.indexOf("?");
    return cut === -1 ? url : url.slice(0, cut);
  }

  /** Does the window show this page now? A link without a query also finds the page with its filters. */
  function shows(tab, url) {
    return url.indexOf("?") === -1 ? pathOf(tab.url) === url : tab.url === url;
  }

  function textOf(el) {
    return el.textContent.replace(/\s+/g, " ").trim();
  }

  // ---- one window ----

  function makeTab(url, title, pinned) {
    var tab = {
      url: url,
      title: "",
      block: "",
      pinned: !!pinned,
      dirty: false,
      loaded: false,
      used: 0,
      scroll: null,
      history: [],
      pos: -1,
      travel: null,
    };
    var el = document.createElement("div");
    el.className = "ws-tab" + (tab.pinned ? " is-pinned" : "");
    el.setAttribute("role", "tab");
    el.tabIndex = -1;
    el.innerHTML =
      (tab.pinned ? HOME_ICON : PAGE_ICON) +
      '<span class="ws-tab-title"></span><span class="ws-dot" title="Есть несохранённые данные" hidden></span>' +
      (tab.pinned ? "" : '<button type="button" class="ws-close" tabindex="-1" aria-label="Закрыть окно" title="Закрыть (Alt+W)">×</button>');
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
    tab.el = el;
    tab.frame = newFrame(tab);
    strip.appendChild(el);
    frames.appendChild(tab.frame);
    setTitle(tab, title || "Загрузка…");
    tabs.push(tab);
    return tab;
  }

  function newFrame(tab) {
    var frame = document.createElement("iframe");
    frame.className = "ws-frame";
    frame.title = tab.title;
    frame.addEventListener("load", function () {
      frameLoaded(tab);
    });
    return frame;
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

  function docOf(tab) {
    try {
      return tab.frame.contentDocument;
    } catch (e) {
      return null;
    }
  }

  function isDirty(tab) {
    var doc = docOf(tab);
    return !!(doc && doc.querySelector("form[data-dirty='1']:not([data-clean='1'])"));
  }

  /** The person agreed to drop what is typed: the page must not ask again. */
  function forget(tab) {
    var doc = docOf(tab);
    if (!doc) return;
    doc.querySelectorAll("form[data-dirty='1']").forEach(function (form) {
      form.dataset.clean = "1";
    });
  }

  function pageTitle(doc) {
    var heading = doc.querySelector("[data-tab-title]");
    var text = heading ? textOf(heading) : "";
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
    tab.block = (doc.body && doc.body.getAttribute("data-block")) || "";
    remember(tab, tab.url);
    setTitle(tab, tab.pinned ? "Начальная страница" : pageTitle(doc));
    setDirty(tab, false);
    showWalk(tab);
    markStars(doc);
    // The page was given back to save memory: put it where the person left it.
    if (tab.scroll) {
      win.scrollTo(tab.scroll[0], tab.scroll[1]);
      tab.scroll = null;
    }
    if (tab === active) syncNav();
    save();
  }

  function byWindow(win) {
    for (var i = 0; i < tabs.length; i++) {
      if (tabs[i].frame.contentWindow === win) return tabs[i];
    }
    return null;
  }

  // ---- ← and → in a page's title: where this window has been ----

  function remember(tab, url) {
    if (tab.travel !== null) {
      tab.pos = tab.travel;
      tab.travel = null;
      tab.history[tab.pos] = url;
      return;
    }
    if (tab.history[tab.pos] === url) return;
    tab.history = tab.history.slice(0, tab.pos + 1);
    tab.history.push(url);
    if (tab.history.length > HISTORY) tab.history.shift();
    tab.pos = tab.history.length - 1;
  }

  function showWalk(tab) {
    var doc = docOf(tab);
    var box = doc && doc.querySelector("[data-page-nav]");
    // The start page never leaves its window: its links open new ones.
    if (!box || tab.pinned) return;
    box.hidden = false;
    var back = box.querySelector("[data-page-go='-1']");
    var forward = box.querySelector("[data-page-go='1']");
    if (back) back.disabled = tab.pos <= 0;
    if (forward) forward.disabled = tab.pos >= tab.history.length - 1;
  }

  function walk(tab, delta) {
    var index = tab.pos + delta;
    if (index < 0 || index >= tab.history.length) return;
    var go = function () {
      tab.travel = index;
      try {
        tab.frame.contentWindow.location.replace(tab.history[index]);
      } catch (e) {
        tab.frame.src = tab.history[index];
      }
    };
    if (!isDirty(tab)) return go();
    ask("Уйти со страницы?", "В форме есть несохранённые данные. Если уйти, они пропадут.", "Уйти без сохранения").then(function (yes) {
      if (!yes) return;
      forget(tab);
      go();
    });
  }

  // ---- switching, opening, closing ----

  function activate(tab, keepFocus) {
    if (!tab) return;
    active = tab;
    tab.used = ++clock;
    closePanel();
    load(tab);
    tabs.forEach(function (one) {
      var on = one === tab;
      one.el.classList.toggle("is-active", on);
      one.el.setAttribute("aria-selected", on ? "true" : "false");
      one.frame.classList.toggle("is-active", on);
    });
    tab.el.scrollIntoView({ block: "nearest", inline: "nearest" });
    trim();
    syncNav();
    updateCount();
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

  /** The window that shows this page now, the active one first; null if none does. */
  function showing(url) {
    if (active && shows(active, url)) return active;
    return find(function (tab) {
      return shows(tab, url);
    });
  }

  /** A new window, even if the page is open in another one (Ctrl+click, the middle button). */
  function openNew(url, title) {
    if (url === HOME) return activate(tabs[0]);
    if (tabs.length >= LIMIT) {
      toast("Открыто " + LIMIT + " окон — это предел", "Закройте ненужное окно слева внизу, затем откройте снова.");
      return;
    }
    activate(makeTab(url, title));
  }

  /** A menu, favorites or start page link: switch to the window that shows this page now, or open a new one.
   * Where a window was opened from does not count: after a tab of the block or a document it is another page. */
  function openPage(url, title) {
    var open = showing(url);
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
      updateCount();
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
    var title = dirty.length === 1 ? "Закрыть «" + dirty[0].title + "»?" : "Закрыть окна?";
    var text =
      dirty.length === 1
        ? "В форме есть несохранённые данные. Если закрыть окно, они пропадут."
        : "Несохранённые данные есть в окнах: " + dirty.length + ". Если закрыть, они пропадут.";
    if (dirty.length === 1) activate(dirty[0], true);
    ask(title, text, "Закрыть без сохранения").then(function (yes) {
      if (yes) removeTabs(list);
    });
  }

  function step(delta) {
    var index = tabs.indexOf(active);
    activate(tabs[(index + delta + tabs.length) % tabs.length]);
  }

  // ---- memory: only the LIVE most recently used windows keep their page ----

  // A form being filled in, or one already sent and waiting for the answer.
  var TYPING = [
    "form[method='post' i] input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=image])",
    "form[method='post' i] select",
    "form[method='post' i] textarea",
    "form[data-submitted='1']",
  ].join(",");

  function canUnload(tab) {
    if (tab === active || tab.pinned || !tab.loaded || isDirty(tab)) return false;
    var doc = docOf(tab);
    return !!doc && !doc.querySelector(TYPING);
  }

  /** Give the page back; the window stays in the list and loads it again when opened. */
  function unload(tab) {
    try {
      var win = tab.frame.contentWindow;
      if (win.location.href !== "about:blank") tab.scroll = [win.scrollX, win.scrollY];
    } catch (e) {}
    var frame = newFrame(tab);
    tab.frame.replaceWith(frame);
    tab.frame = frame;
    tab.loaded = false;
  }

  function trim() {
    var live = tabs.filter(function (tab) {
      return tab.loaded;
    });
    if (live.length <= LIVE) return;
    live
      .filter(canUnload)
      .sort(function (a, b) {
        return a.used - b.used;
      })
      .slice(0, live.length - LIVE)
      .forEach(unload);
  }

  function updateCount() {
    countBox.textContent = tabs.length + " / " + LIMIT;
  }

  // ---- top bar: blocks and their panels ----

  var openPanel = null;

  function blockLink(key) {
    return nav && nav.querySelector("[data-block='" + key + "']");
  }

  function showPanel(key) {
    closePanel();
    var panel = panelLayer && panelLayer.querySelector("[data-panel='" + key + "']");
    if (!panel) return;
    panelLayer.hidden = false;
    panel.hidden = false;
    openPanel = key;
    var link = blockLink(key);
    if (link) link.setAttribute("aria-expanded", "true");
    // Keyboard: Tab goes on through the panel's links from the first one.
    var first = panel.querySelector(".ws-link a");
    if (first) first.focus({ preventScroll: true });
  }

  function closePanel() {
    if (!openPanel) return;
    panelLayer.hidden = true;
    panelLayer.querySelectorAll("[data-panel]").forEach(function (panel) {
      panel.hidden = true;
    });
    var link = blockLink(openPanel);
    if (link) link.setAttribute("aria-expanded", "false");
    openPanel = null;
  }

  /** The block of the page in the active window is marked on the top bar. */
  function syncNav() {
    if (!active) return;
    if (nav) {
      nav.querySelectorAll("[data-block]").forEach(function (link) {
        link.classList.toggle("is-current", link.dataset.block === active.block);
      });
    }
    favList.querySelectorAll("li").forEach(function (li) {
      var item = favorites[Number(li.dataset.index)];
      li.classList.toggle("is-active", !!item && shows(active, item.url));
    });
  }

  function openLink(link, event) {
    var url = localPath(link.getAttribute("href"));
    if (!url) return;
    var title = link.dataset.label || textOf(link);
    if (event && (event.ctrlKey || event.metaKey)) openNew(url, title);
    else openPage(url, title);
    closePanel();
    showAside(false);
  }

  if (nav) {
    nav.addEventListener("click", function (event) {
      var link = event.target.closest("a[data-block]");
      if (!link) return;
      event.preventDefault();
      if (link.hasAttribute("data-direct")) return openLink(link, event);
      if (openPanel === link.dataset.block) closePanel();
      else showPanel(link.dataset.block);
    });
  }

  if (panelLayer) {
    panelLayer.addEventListener("click", function (event) {
      if (event.target === panelLayer || event.target.closest("[data-panel-close]")) return closePanel();
      var star = event.target.closest("[data-star]");
      if (star) return toggleFavorite(star.dataset.url, star.dataset.title);
      var link = event.target.closest("a[href]");
      if (!link) return;
      event.preventDefault();
      openLink(link, event);
    });
    panelLayer.addEventListener("auxclick", function (event) {
      var link = event.target.closest("a[href]");
      if (!link || event.button !== 1) return;
      event.preventDefault();
      var url = localPath(link.getAttribute("href"));
      if (url) openNew(url, link.dataset.label || textOf(link));
    });
  }

  var logo = document.querySelector("[data-ws-home]");
  if (logo) {
    logo.addEventListener("click", function (event) {
      event.preventDefault();
      activate(tabs[0]);
    });
  }

  // On a narrow screen the left column slides out over the page.
  function showAside(open) {
    if (!asideToggle) return;
    root.classList.toggle("aside-open", open);
    asideToggle.setAttribute("aria-expanded", open ? "true" : "false");
  }
  if (asideToggle) {
    asideToggle.addEventListener("click", function () {
      showAside(!root.classList.contains("aside-open"));
    });
  }

  // ---- «Избранное» ----

  function post(action, pairs) {
    var body = new URLSearchParams();
    pairs.forEach(function (pair) {
      body.append(pair[0], pair[1]);
    });
    return fetch(action, {
      method: "POST",
      body: body,
      credentials: "same-origin",
      headers: { "X-CSRFToken": root.dataset.csrf },
    }).then(function (response) {
      return response
        .json()
        .catch(function () {
          return {};
        })
        .then(function (data) {
          if (!response.ok || !Array.isArray(data.items)) throw new Error(data.error || FAILED);
          return data;
        });
    });
  }

  function setStar(button, on) {
    button.classList.toggle("is-on", on);
    button.setAttribute("aria-pressed", on ? "true" : "false");
    button.title = on ? "Убрать из избранного" : "Добавить в избранное";
  }

  function starred() {
    var urls = {};
    favorites.forEach(function (item) {
      urls[item.url] = true;
    });
    return urls;
  }

  function markStars(doc) {
    if (!doc) return;
    var urls = starred();
    doc.querySelectorAll("[data-favorite-star]").forEach(function (button) {
      setStar(button, !!urls[button.dataset.url]);
    });
  }

  function renderFavorites() {
    favList.innerHTML = "";
    favorites.forEach(function (item, index) {
      var li = document.createElement("li");
      li.className = "ws-fav-item";
      li.dataset.index = String(index);
      li.draggable = true;
      var link = document.createElement("a");
      link.href = item.url;
      link.title = item.title;
      link.dataset.label = item.title;
      link.draggable = false;
      if (item.create) {
        var plus = document.createElement("span");
        plus.className = "ws-plus";
        plus.setAttribute("aria-hidden", "true");
        plus.textContent = "+";
        link.appendChild(plus);
      }
      link.appendChild(document.createTextNode(item.title));
      var remove = document.createElement("button");
      remove.type = "button";
      remove.className = "ws-fav-remove";
      remove.title = "Убрать из избранного";
      remove.setAttribute("aria-label", "Убрать из избранного: " + item.title);
      remove.textContent = "×";
      li.appendChild(link);
      li.appendChild(remove);
      favList.appendChild(li);
    });
    favEmpty.hidden = favorites.length > 0;
    var urls = starred();
    if (panelLayer) {
      panelLayer.querySelectorAll("[data-star]").forEach(function (button) {
        setStar(button, !!urls[button.dataset.url]);
      });
    }
    tabs.forEach(function (tab) {
      markStars(docOf(tab));
    });
    syncNav();
  }

  function toggleFavorite(url, title) {
    return post(root.dataset.favToggle, [
      ["url", url],
      ["title", title || ""],
    ]).then(
      function (data) {
        favorites = data.items;
        renderFavorites();
      },
      function (error) {
        toast("Избранное не изменилось", error.message);
      }
    );
  }

  favList.addEventListener("click", function (event) {
    var li = event.target.closest("li");
    if (!li) return;
    var item = favorites[Number(li.dataset.index)];
    if (!item) return;
    if (event.target.closest(".ws-fav-remove")) return toggleFavorite(item.url, item.title);
    var link = event.target.closest("a[href]");
    if (!link) return;
    event.preventDefault();
    openLink(link, event);
  });
  favList.addEventListener("auxclick", function (event) {
    var link = event.target.closest("a[href]");
    if (!link || event.button !== 1) return;
    event.preventDefault();
    var url = localPath(link.getAttribute("href"));
    if (url) openNew(url, link.dataset.label);
  });

  // The order is changed by dragging a line up or down.
  var dragged = null;
  function clearDrop() {
    favList.querySelectorAll(".is-drop-before, .is-drop-after, .is-dragging").forEach(function (li) {
      li.classList.remove("is-drop-before", "is-drop-after", "is-dragging");
    });
  }
  favList.addEventListener("dragstart", function (event) {
    var li = event.target.closest("li");
    if (!li) return;
    dragged = Number(li.dataset.index);
    li.classList.add("is-dragging");
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", favorites[dragged].url);
  });
  favList.addEventListener("dragover", function (event) {
    if (dragged === null) return;
    var li = event.target.closest("li");
    if (!li) return;
    event.preventDefault();
    favList.querySelectorAll(".is-drop-before, .is-drop-after").forEach(function (one) {
      one.classList.remove("is-drop-before", "is-drop-after");
    });
    var box = li.getBoundingClientRect();
    li.classList.add(event.clientY < box.top + box.height / 2 ? "is-drop-before" : "is-drop-after");
  });
  favList.addEventListener("drop", function (event) {
    if (dragged === null) return;
    var li = event.target.closest("li");
    event.preventDefault();
    if (!li) return;
    var to = Number(li.dataset.index) + (li.classList.contains("is-drop-after") ? 1 : 0);
    var from = dragged;
    dragged = null;
    clearDrop();
    if (to > from) to -= 1;
    if (to === from) return;
    var moved = favorites.splice(from, 1)[0];
    favorites.splice(to, 0, moved);
    renderFavorites();
    post(
      root.dataset.favOrder,
      favorites.map(function (item) {
        return ["url", item.url];
      })
    ).then(
      function (data) {
        favorites = data.items;
        renderFavorites();
      },
      function (error) {
        toast("Порядок не сохранился", error.message);
      }
    );
  });
  favList.addEventListener("dragend", function () {
    dragged = null;
    clearDrop();
  });

  // ---- window menu ----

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
    // A window whose page was given back loads it anew on activation: once is enough.
    var fresh = !tab.loaded;
    activate(tab);
    if (fresh) return;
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

  // ---- keys: Alt+← / Alt+→ next window, Alt+W close, Esc closes a panel ----

  function onKey(event) {
    if (event.key === "Escape" && openPanel) {
      closePanel();
      return true;
    }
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
    // Pages in the windows skip their own question while the whole workplace is closing.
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

  /** A form that leaves the workplace (sign out, «Войти как»): ask once about unsaved forms. */
  function guardLeaving(form, question, yes, before) {
    form.addEventListener("submit", function (event) {
      if (form.dataset.confirmed === "1") return;
      var dirty = tabs.filter(isDirty);
      var done = function () {
        if (before) before();
        api.leaving = true;
        form.dataset.confirmed = "1";
        form.submit();
      };
      event.preventDefault();
      if (!dirty.length) return done();
      ask(question, "Несохранённые данные есть в окнах: " + dirty.length + ". После этого они пропадут.", yes).then(function (ok) {
        if (ok) done();
      });
    });
  }

  var logout = document.querySelector("[data-ws-logout]");
  if (logout) {
    guardLeaving(logout, "Выйти из программы?", "Выйти без сохранения", function () {
      localStorage.removeItem(KEY);
    });
  }
  document.querySelectorAll("form[data-ws-leave]").forEach(function (form) {
    guardLeaving(form, "Войти под другой должностью?", "Перейти без сохранения");
  });

  // Small menus of the top bar («Войти как»).
  document.querySelectorAll("[data-pop]").forEach(function (pop) {
    var button = pop.querySelector("[data-pop-button]");
    var box = pop.querySelector("[data-pop-menu]");
    if (!button || !box) return;
    var show = function (open) {
      box.hidden = !open;
      button.setAttribute("aria-expanded", open ? "true" : "false");
    };
    button.addEventListener("click", function () {
      show(box.hidden);
    });
    document.addEventListener("mousedown", function (event) {
      if (!box.hidden && !pop.contains(event.target)) show(false);
    });
    box.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        show(false);
        button.focus();
      }
    });
  });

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
        "Несохранённые данные есть в окнах: " + dirty.length + ". Если перейти, они пропадут.",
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
            return { url: tab.url, title: tab.title };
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
    makeTab(HOME, "Начальная страница", true);
    if (saved && Array.isArray(saved.tabs)) {
      saved.tabs.slice(1).forEach(function (row) {
        var url = row && localPath(row.url);
        if (!url || url === HOME || tabs.length >= LIMIT) return;
        makeTab(url, String(row.title || ""));
      });
    }
    var index = saved && saved.active > 0 && saved.active < tabs.length ? saved.active : 0;
    activate(tabs[index]);
  }

  // ---- what the pages in the windows call ----

  /** fresh: Ctrl+click, the middle button, «Открыть в новой вкладке» — always a new window.
   * Otherwise (a plain click on the start page) the window that shows this page now, or a new one. */
  api.open = function (href, title, fresh) {
    var url = localPath(href);
    if (!url) return false;
    if (fresh) openNew(url, title);
    else openPage(url, title);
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
  api.go = function (win, delta) {
    var tab = byWindow(win);
    if (tab) walk(tab, delta);
  };
  api.favoritesChanged = function (items) {
    if (!Array.isArray(items)) return;
    favorites = items;
    renderFavorites();
  };
  api.key = onKey;

  try {
    favorites = JSON.parse(document.getElementById("ws-favorites").textContent) || [];
  } catch (e) {
    favorites = [];
  }
  renderFavorites();
  restore();
})();
