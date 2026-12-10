/* Shell, router and shared interactions.
   URL format: #/screen/param?role=cashier&mode=tablet&tab=x  (role/mode/tab are optional) */
(function () {
  const App = window.App;
  const DB = window.DB;
  const U = window.U;

  function store(key, value) {
    try {
      if (value === undefined) return localStorage.getItem("proto." + key);
      localStorage.setItem("proto." + key, value);
    } catch (e) {
      return null;
    }
    return null;
  }

  function parseHash() {
    const raw = location.hash.replace(/^#\/?/, "");
    const [path, qs] = raw.split("?");
    const parts = (path || "").split("/").filter(Boolean).map(decodeURIComponent);
    const query = Object.fromEntries(new URLSearchParams(qs || ""));
    return { screen: parts[0] || "", param: parts[1] || "", query };
  }

  App.go = function (screen, param, extra) {
    const q = new URLSearchParams(extra || {});
    location.hash = `#/${screen}${param ? "/" + encodeURIComponent(param) : ""}${q.toString() ? "?" + q : ""}`;
  };

  App.homeFor = (role) => App.roles[role].home;

  function currentRole(query) {
    const r = query.role || store("role") || "director";
    return App.roles[r] ? r : "director";
  }

  function navHtml(role, activeSection, screen) {
    return App.sections.map((sec) => {
      if (sec.home) {
        return `<div class="nav-section ${activeSection === "home" ? "active" : ""}"><a href="#/${App.homeFor(role)}">${U.icon(sec.icon)}<span>${sec.label}</span></a></div>`;
      }
      const items = (sec.items || []).filter(([id]) => App.can(role, id));
      const creates = (sec.create || []).filter(([id]) => App.can(role, id));
      if (!items.length && !creates.length) return "";
      const first = (items[0] || creates[0])[0];
      const sub = items.map(([id, label]) => `<a class="${id === screen ? "active" : ""}" href="#/${id}">${label}</a>`).join("")
        + (creates.length ? `<div class="nav-group">Создать</div>` + creates.map(([id, label]) => `<a class="create ${id === screen ? "active" : ""}" href="#/${id}">${label}</a>`).join("") : "");
      return `<div class="nav-section ${activeSection === sec.id ? "active" : ""}"><a href="#/${first}">${U.icon(sec.icon)}<span>${sec.label}</span></a><div class="nav-sub">${sub}</div></div>`;
    }).join("");
  }

  function sectionTabs(role, activeSection, screen) {
    const sec = App.sections.find((s) => s.id === activeSection);
    if (!sec || sec.home) return "";
    const items = [...(sec.items || []), ...(sec.create || []).map(([id, l]) => [id, "+ " + l])].filter(([id]) => App.can(role, id));
    return items.map(([id, label]) => `<a class="${id === screen ? "active" : ""}" href="#/${id}">${label}</a>`).join("");
  }

  function deniedHtml(role, screen) {
    const who = (App.access[screen] || []).map((r) => App.roles[r].name).join(", ");
    return `<div class="card" style="max-width:560px;margin:40px auto"><div class="card-body" style="text-align:center;padding:36px">
      <div class="action-tile" style="display:inline-grid;border:0;box-shadow:none;padding:0;margin-bottom:12px"><span class="ico">${U.icon("lock", "i-lg")}</span></div>
      <h2 style="margin-bottom:6px">Этот экран недоступен для роли «${App.roles[role].name}»</h2>
      <p class="muted">Доступ есть у: ${who || "—"}. Права настраивает администратор в разделе «Пользователи и права».</p>
      <p style="margin-top:16px">${U.btn("На главную", { kind: "primary", href: "#/" + App.homeFor(role) })}</p></div></div>`;
  }

  function render() {
    const { screen: rawScreen, param, query } = parseHash();
    const role = currentRole(query);
    if (query.role) store("role", query.role);
    let screen = rawScreen || App.homeFor(role);
    if (screen === "home" && (role === "director")) screen = "dashboard";
    if (!App.screens[screen]) screen = App.homeFor(role);

    const prev = App.state;
    const override = query.mode || (prev && prev.role === role ? prev.modeOverride : null);
    const mode = override || App.roles[role].mode;
    App.state = { role, screen, param, query, mode, modeOverride: override, tab: query.tab };
    document.body.classList.toggle("tablet", mode === "tablet");
    document.body.classList.toggle("hide-notes", query.notes === "0");

    const def = App.screens[screen];
    const allowed = App.can(role, screen);
    const activeSection = App.sectionOf[screen] || "home";
    const sec = App.sections.find((s) => s.id === activeSection);
    const title = def.crumb ? def.crumb(param) : def.title;
    const user = DB.users.find((u) => u.id === App.roles[role].user);
    const initials = user.name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2);

    const crumbs = activeSection === "home"
      ? `<span class="here">${title}</span>`
      : `<a href="#/${(sec.items || sec.create)[0][0]}">${sec.label}</a><span class="sep">›</span><span class="here">${title}</span>`;

    let body;
    try {
      body = allowed ? def.render(param, App.state) : deniedHtml(role, screen);
    } catch (err) {
      console.error(err);
      body = `<div class="alert bad">Ошибка экрана прототипа: ${U.esc(err.message)}</div>`;
    }

    document.getElementById("app").innerHTML = `
      <div class="app">
        <aside class="sidebar">
          <div class="brand"><span class="brand-mark">М</span><div class="brand-text"><div class="brand-name">Мариам-Ош</div><div class="brand-sub">Учёт мельницы</div></div></div>
          <nav class="nav" aria-label="Разделы">${navHtml(role, activeSection, screen)}</nav>
          <div class="sidebar-foot">Прототип для согласования.<br>Все данные вымышленные.</div>
        </aside>
        <div class="main">
          <header class="topbar">
            <div class="crumbs">${crumbs}</div>
            <div class="top-right">
              <span class="today">${DB.todayLong}</span>
              <div class="seg" role="group" aria-label="Вид экрана">
                <button type="button" data-mode="desktop" class="${mode === "desktop" ? "on" : ""}" title="Компьютер в офисе">${U.icon("monitor", "i-sm")}<span>Компьютер</span></button>
                <button type="button" data-mode="tablet" class="${mode === "tablet" ? "on" : ""}" title="Планшет в цеху">${U.icon("tablet", "i-sm")}<span>Планшет</span></button>
              </div>
              <label class="role-pick"><span>Роль</span>
                <select id="role-select">${App.roleOrder.map((r) => `<option value="${r}" ${r === role ? "selected" : ""}>${App.roles[r].name}</option>`).join("")}</select>
              </label>
              <span class="user-chip"><span class="avatar">${initials}</span><span class="user-name">${user.name}</span></span>
            </div>
          </header>
          <nav class="section-tabs" aria-label="Подразделы">${sectionTabs(role, activeSection, screen)}</nav>
          <main class="page" id="page">${body}</main>
        </div>
      </div>`;

    if (allowed && def.mount) {
      try { def.mount(document.getElementById("page"), param, App.state); } catch (err) { console.error(err); }
    }
    if (App.state.tab) activateTab(document.getElementById("page"), App.state.tab);
    document.title = `${title} — Мариам-Ош`;
    window.scrollTo(0, 0);
  }

  /* ---------- tabs, segmented buttons, chips, toasts, tooltip ---------- */
  function activateTab(root, name) {
    // Tabs: <div class="tabs" data-tabs="g"><button class="tab" data-tab="a">…  Panels: <div data-group="g" data-panel="a">
    const tab = root.querySelector(`.tab[data-tab="${name}"]`);
    if (!tab) return;
    const bar = tab.closest("[data-tabs]");
    bar.querySelectorAll(".tab").forEach((t) => t.classList.toggle("on", t === tab));
    root.querySelectorAll(`[data-group="${bar.dataset.tabs}"][data-panel]`).forEach((p) => p.classList.toggle("hidden", p.dataset.panel !== name));
    root.dispatchEvent(new CustomEvent("tabchange", { detail: name }));
  }
  App.activateTab = activateTab;

  App.toast = function (text) {
    const el = document.getElementById("toast");
    el.innerHTML = `${U.icon("info")}<div>${text}</div>`;
    el.classList.add("show");
    clearTimeout(App._toastTimer);
    App._toastTimer = setTimeout(() => el.classList.remove("show"), 3800);
  };

  document.addEventListener("click", (e) => {
    const modeBtn = e.target.closest("[data-mode]");
    if (modeBtn) {
      App.state.modeOverride = modeBtn.dataset.mode;
      const { query } = parseHash();
      if (query.mode) {
        delete query.mode;
        const q = new URLSearchParams(query).toString();
        history.replaceState(null, "", location.hash.split("?")[0] + (q ? "?" + q : ""));
      }
      render();
      return;
    }
    const tab = e.target.closest(".tab[data-tab]");
    if (tab) { activateTab(document.getElementById("page"), tab.dataset.tab); return; }
    const segBtn = e.target.closest(".seg [data-seg]");
    if (segBtn) {
      segBtn.parentElement.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === segBtn));
      segBtn.dispatchEvent(new CustomEvent("segchange", { bubbles: true, detail: segBtn.dataset.seg }));
      return;
    }
    const chip = e.target.closest(".chip-filter");
    if (chip && chip.closest(".chip-group")) {
      chip.closest(".chip-group").querySelectorAll(".chip-filter").forEach((c) => c.classList.toggle("on", c === chip));
      chip.dispatchEvent(new CustomEvent("chipchange", { bubbles: true, detail: chip.dataset.value }));
      return;
    }
    const toastBtn = e.target.closest("[data-toast]");
    if (toastBtn) { App.toast(toastBtn.dataset.toast); return; }
    const row = e.target.closest("[data-href]");
    if (row && !e.target.closest("a, button, input, select, textarea")) { location.hash = row.dataset.href; }
  });

  document.addEventListener("change", (e) => {
    if (e.target.id === "role-select") {
      const role = e.target.value;
      store("role", role);
      const { screen, param } = parseHash();
      const target = App.can(role, screen) && screen !== "home" ? `#/${screen}${param ? "/" + param : ""}` : `#/${App.homeFor(role)}`;
      App.state.modeOverride = null;
      location.hash = target + `?role=${role}`;
    }
  });

  const tip = () => document.getElementById("tip");
  document.addEventListener("mousemove", (e) => {
    const el = e.target.closest("[data-tip]");
    const t = tip();
    if (!t) return;
    if (el && el.dataset.tip) {
      t.textContent = el.dataset.tip;
      t.style.display = "block";
      t.style.left = Math.min(e.clientX + 14, window.innerWidth - t.offsetWidth - 8) + "px";
      t.style.top = e.clientY + 16 + "px";
    } else {
      t.style.display = "none";
    }
  });

  window.addEventListener("hashchange", render);
  window.addEventListener("DOMContentLoaded", () => {
    document.body.insertAdjacentHTML("beforeend", `<div class="tooltip" id="tip"></div><div class="toast" id="toast"></div>`);
    render();
  });
})();
