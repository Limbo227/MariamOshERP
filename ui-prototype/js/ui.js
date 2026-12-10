/* Shared helpers: formatting, small components, icons, charts and derived figures. */
(function () {
  const U = {};
  window.U = U;
  const DB = window.DB;

  /* ---------- formatting ---------- */
  const NBSP = " ";
  U.fmt = function (n, dec = 0) {
    if (n === null || n === undefined || n === "") return "—";
    const neg = n < 0;
    const fixed = Math.abs(Number(n)).toFixed(dec);
    let [int, frac] = fixed.split(".");
    int = int.replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
    return (neg ? "−" : "") + int + (frac ? "," + frac : "");
  };
  U.curLabel = (cur) => (cur === "KGS" ? "сом" : cur);
  U.money = function (n, cur = "KGS", opts = {}) {
    let dec = opts.dec;
    if (dec === undefined) dec = cur === "KGS" ? (Math.abs(n - Math.round(n)) > 0.004 ? 2 : 0) : 2;
    return U.fmt(n, dec) + (opts.noCur ? "" : NBSP + U.curLabel(cur));
  };
  U.kg = (n) => U.fmt(n) + NBSP + "кг";
  U.t = (n, dec = 1) => U.fmt(n / 1000, dec) + NBSP + "т";
  U.pct = (x, dec = 1) => (x === null || x === undefined || isNaN(x) ? "—" : U.fmt(x, dec) + "%");
  U.esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  U.sum = (arr, f = (x) => x) => arr.reduce((a, x) => a + (Number(f(x)) || 0), 0);
  U.round2 = (n) => Math.round(n * 100) / 100;

  /* ---------- icons (inline SVG, stroke = currentColor) ---------- */
  const IC = {
    home: '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    chart: '<path d="M4 20V11M10 20V5M16 20v-7M21 20H3"/>',
    wheat: '<path d="M12 21V8"/><path d="M12 14c-3 0-5-2-5-5 3 0 5 2 5 5z"/><path d="M12 14c3 0 5-2 5-5-3 0-5 2-5 5z"/><path d="M12 9c-2.4 0-4-1.7-4-4 2.4 0 4 1.7 4 4z"/><path d="M12 9c2.4 0 4-1.7 4-4-2.4 0-4 1.7-4 4z"/>',
    train: '<rect x="5" y="3" width="14" height="13" rx="2"/><path d="M5 10h14M8.5 13h.01M15.5 13h.01M9 16l-2 4M15 16l2 4"/>',
    flask: '<path d="M9 3h6M10 3v6L4.6 18.4A1.7 1.7 0 0 0 6.1 21h11.8a1.7 1.7 0 0 0 1.5-2.6L14 9V3M7.3 15h9.4"/>',
    factory: '<path d="M3 21V10l6 4v-4l6 4V5h6v16zM3 21h18M7 17h2M12 17h2M17 17h2"/>',
    cart: '<path d="M3 4h2l2.4 11.2a1 1 0 0 0 1 .8h9.3a1 1 0 0 0 1-.8L20.5 8H6.2"/><circle cx="9" cy="20" r="1.3"/><circle cx="17" cy="20" r="1.3"/>',
    cash: '<rect x="2.5" y="6" width="19" height="12" rx="2"/><circle cx="12" cy="12" r="2.6"/><path d="M6 9.5h.01M18 14.5h.01"/>',
    bank: '<path d="M3 10h18L12 4zM5 10v8M9.5 10v8M14.5 10v8M19 10v8M3 20.5h18"/>',
    wallet: '<path d="M4 7h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zM4 7l11-3v3M16 13.5h.01"/>',
    box: '<path d="M21 8 12 3 3 8v8l9 5 9-5zM3 8l9 5 9-5M12 13v8"/>',
    book: '<path d="M4 4.5A1.5 1.5 0 0 1 5.5 3H20v15H5.5A1.5 1.5 0 0 0 4 19.5zM4 19.5A1.5 1.5 0 0 0 5.5 21H20"/>',
    users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6M16 4.6a3.5 3.5 0 0 1 0 6.8M18 14.3c2 .8 3.5 2.8 3.5 5.7"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    minus: '<path d="M5 12h14"/>',
    print: '<path d="M7 9V3h10v6M7 18H5a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2M7 14h10v7H7z"/>',
    check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    x: '<path d="M6 6l12 12M18 6 6 18"/>',
    pencil: '<path d="M4 20h4L19 9l-4-4L4 16zM14 6l4 4"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    alert: '<path d="M12 3.5 2.5 20h19zM12 10v4.5M12 17.2h.01"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
    download: '<path d="M12 4v11M7 10l5 5 5-5M4 20h16"/>',
    upload: '<path d="M12 15V4M7 9l5-5 5 5M4 20h16"/>',
    chevronR: '<path d="m9 6 6 6-6 6"/>',
    chevronD: '<path d="m6 9 6 6 6-6"/>',
    more: '<path d="M5 12h.01M12 12h.01M19 12h.01"/>',
    tag: '<path d="M3 12V4h8l10 10-8 8z"/><circle cx="7.5" cy="8.5" r="1.4"/>',
    doc: '<path d="M6 3h8l5 5v13H6zM14 3v5h5M9 13h7M9 17h7"/>',
    lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    monitor: '<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M8 20h8M12 16v4"/>',
    tablet: '<rect x="5" y="2.5" width="14" height="19" rx="2"/><path d="M11 18.5h2"/>',
    calc: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8 7h8M8.5 11h.01M12 11h.01M15.5 11h.01M8.5 14.5h.01M12 14.5h.01M15.5 14.5h.01M8.5 18h.01M12 18h.01M15.5 18h.01"/>',
    swap: '<path d="M4 8h14l-3-3M20 16H6l3 3"/>',
    truck: '<path d="M2 6h12v10H2zM14 10h4l3 3v3h-7"/><circle cx="6" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>',
    scale: '<path d="M12 3v18M5 21h14M5 7h14M5 7l-3 7h6zM19 7l-3 7h6z"/>',
    filter: '<path d="M3 5h18l-7 8v6l-4 2v-8z"/>',
    out: '<path d="M7 17 17 7M9 7h8v8"/>',
    in: '<path d="M17 7 7 17M15 17H7V9"/>',
    star: '<path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z"/>',
  };
  U.icon = (name, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${IC[name] || ""}</svg>`;

  /* ---------- small components ---------- */
  U.badge = (text, kind = "") => `<span class="badge ${kind}">${U.esc(text)}</span>`;
  U.tag = (text, kind = "") => `<span class="tag ${kind}">${U.esc(text)}</span>`;
  U.state = function (kind) {
    const map = { posted: ["check", "Проведён"], draft: ["pencil", "Черновик"], cancel: ["x", "Отменён"] };
    const [ic, title] = map[kind] || map.draft;
    return `<span class="state ${kind}" title="${title}">${U.icon(ic)}</span><span class="sr-only">${title}</span>`;
  };
  U.note = function (kind) {
    const map = {
      new: "Новое · нет в системе",
      improved: "Есть в системе · доработка",
      exists: "Есть в системе",
      partial: "Частично есть в системе",
    };
    return `<span class="proto-note ${kind}" title="Пометка прототипа: что из этого уже умеет текущая система">${map[kind]}</span>`;
  };
  U.alert = (kind, html, icon) => `<div class="alert ${kind}">${U.icon(icon || (kind === "bad" || kind === "warn" ? "alert" : "info"))}<div>${html}</div></div>`;
  U.progress = function (pct, draftPct = 0) {
    const p = Math.max(0, Math.min(100, pct));
    const d = Math.max(0, Math.min(100 - p, draftPct));
    return `<div class="progress ${pct > 100 ? "over" : ""}"><span style="width:${p}%"></span>${d ? `<span class="draft" style="left:${p}%;width:${d}%"></span>` : ""}</div>`;
  };
  U.fact = (k, v) => `<div class="fact"><div class="k">${k}</div><div class="v">${v}</div></div>`;
  U.kpi = function ({ label, icon, value, unit, sub, link, lines }) {
    const val = lines
      ? `<div class="kpi-lines">${lines.map((l) => `<div class="kpi-value">${l}</div>`).join("")}</div>`
      : `<div class="kpi-value">${value}${unit ? `<span class="unit">${unit}</span>` : ""}</div>`;
    return `<div class="card kpi"><div class="kpi-label">${icon ? U.icon(icon, "i-sm") : ""}${label}</div>${val}${sub ? `<div class="kpi-sub">${sub}</div>` : ""}${link ? `<a class="kpi-link" href="${link[1]}">${link[0]} →</a>` : ""}</div>`;
  };
  U.pageHead = function ({ title, note, chips = "", sub = "", actions = "" }) {
    return `<div class="page-head"><div><div class="page-title"><h1>${title}</h1>${chips}${note ? U.note(note) : ""}</div>${sub ? `<div class="page-sub">${sub}</div>` : ""}</div><div class="page-actions">${actions}</div></div>`;
  };
  U.btn = (label, { kind = "", icon, href, attrs = "", size = "" } = {}) => {
    const cls = `btn ${kind ? "btn-" + kind : ""} ${size ? "btn-" + size : ""}`;
    const inner = `${icon ? U.icon(icon) : ""}${label}`;
    return href ? `<a class="${cls}" href="${href}" ${attrs}>${inner}</a>` : `<button type="button" class="${cls}" ${attrs}>${inner}</button>`;
  };
  U.field = (label, control, { req, hint, span, hintKind } = {}) =>
    `<div class="field ${span ? "span-" + span : ""}"><label class="${req ? "req" : ""}">${label}</label>${control}${hint ? `<div class="hint ${hintKind || ""}">${hint}</div>` : ""}</div>`;
  U.input = (value, { num, readonly, attrs = "", cls = "", placeholder = "" } = {}) =>
    `<input class="input ${num ? "num" : ""} ${cls}" value="${U.esc(value)}" ${readonly ? "readonly" : ""} ${placeholder ? `placeholder="${U.esc(placeholder)}"` : ""} ${attrs}>`;
  U.select = (options, selected, attrs = "") =>
    `<select class="select" ${attrs}>${options.map((o) => {
      const [v, l] = Array.isArray(o) ? o : [o, o];
      return `<option value="${U.esc(v)}" ${v === selected ? "selected" : ""}>${U.esc(l)}</option>`;
    }).join("")}</select>`;
  U.withAddon = (control, addon) => `<div class="input-group">${control}<span class="addon">${addon}</span></div>`;
  U.tableView = (headers, rows) =>
    `<details class="table-view"><summary>Показать таблицей</summary><div class="table-wrap"><table class="table table-dense"><thead><tr>${headers.map((h, i) => `<th class="${i ? "num" : ""}">${h}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c, i) => `<td class="${i ? "num" : ""}">${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div></details>`;

  /* ---------- lookups ---------- */
  U.spec = (id) => DB.specs.find((s) => s.id === id);
  U.contract = (id) => DB.contracts.find((c) => c.id === id);
  U.supplier = (id) => DB.suppliers.find((s) => s.id === id);
  U.ship = (no) => DB.shipments.find((s) => s.no === Number(no));
  U.customer = (id) => DB.customers.find((c) => c.id === id);
  U.product = (id) => DB.products.find((p) => p.id === id) || DB.byproducts.find((p) => p.id === id);
  U.productName = function (id) {
    const p = U.product(id);
    if (!p) return id;
    if (p.brand) return `${p.brand} ${p.grade} ${p.kg} кг`;
    return p.name;
  };
  U.isBulk = (id) => !!DB.byproducts.find((p) => p.id === id);
  U.specLabel = function (spec) {
    const c = U.contract(spec.contract);
    return `${c.no} · спец. №${spec.no}`;
  };

  /* ---------- derived figures ---------- */
  U.shipExpenses = (no) => DB.shipmentExpenses.filter((e) => e.ship === Number(no));
  U.expensesKgs = (list) => U.sum(list, (e) => (e.cur === "KGS" ? e.amount : e.cur === "USD" ? e.amount * DB.usdRate : e.amount));

  U.specFigures = function (spec) {
    const contract = U.contract(spec.contract);
    const supplier = U.supplier(contract.supplier);
    const cur = contract.cur;
    const ships = DB.shipments.filter((s) => s.spec === spec.id);
    const posted = ships.filter((s) => s.status === "POSTED");
    const drafts = ships.filter((s) => s.status === "DRAFT");
    const postedKg = U.sum(posted, (s) => s.kg);
    const draftKg = U.sum(drafts, (s) => s.kg);
    const postedAmt = U.round2(postedKg * spec.price);
    const draftAmt = U.round2(draftKg * spec.price);
    const payments = DB.supplierPayments.filter((p) => p.spec === spec.id);
    const paidTotal = U.sum(payments, (p) => p.amount);
    const allocated = Math.min(paidTotal, postedAmt);
    const debt = U.round2(postedAmt - allocated);
    const advance = U.round2(paidTotal - allocated);
    const expenses = DB.shipmentExpenses.filter((e) => posted.some((s) => s.no === e.ship));
    const expKgs = U.expensesKgs(expenses);
    const wheatKgs = U.round2(postedAmt * spec.rate);
    const totalKgs = wheatKgs + expKgs;
    return {
      spec, contract, supplier, cur, ships, posted, drafts, postedKg, draftKg, postedAmt, draftAmt,
      payments, paidTotal, allocated, debt, advance, expenses, expKgs, wheatKgs, totalKgs,
      perKg: postedKg ? totalKgs / postedKg : null,
      pct: (postedKg / spec.planKg) * 100,
      pctDraft: (draftKg / spec.planKg) * 100,
      term: DB.terms[contract.term],
    };
  };

  U.saleTotals = function (sale) {
    const lines = sale.lines.map(([pid, qty, price]) => {
      const p = U.product(pid);
      const bulk = U.isBulk(pid);
      const kg = bulk ? qty : qty * p.kg;
      return { pid, p, qty, price, amount: U.round2(qty * price), kg, bulk };
    });
    const total = U.sum(lines, (l) => l.amount);
    const bags = U.sum(lines.filter((l) => !l.bulk), (l) => l.qty);
    const kg = U.sum(lines, (l) => l.kg);
    return { lines, total, bags, kg, debtPart: total - (sale.payNow || 0) };
  };

  /* ---------- lab helpers ---------- */
  U.normText = function (norm, dec = 1) {
    if (!norm) return "—";
    if (norm.min !== undefined && norm.max !== undefined) return `${U.fmt(norm.min, 0)}–${U.fmt(norm.max, 0)}`;
    if (norm.max !== undefined) return `≤ ${U.fmt(norm.max, dec)}`;
    if (norm.min !== undefined) return `≥ ${U.fmt(norm.min, dec)}`;
    return "—";
  };
  U.inNorm = function (norm, v) {
    if (v === "" || v === null || v === undefined || !norm) return true;
    if (norm.min !== undefined && v < norm.min) return false;
    if (norm.max !== undefined && v > norm.max) return false;
    return true;
  };
  // how far our value may drift from the supplier passport before we flag it
  U.passportTolerance = { moist: 0.5, weed: 0.5, grain: 0.5, nature: 10, vitr: 5, gluten: 1.0, idk: 8 };
  U.labStatus = function (row) {
    if (!row.lab) {
      if (row.inProgress) return { label: "На анализе", kind: "accent" };
      return { label: "Ждёт анализа", kind: "warn" };
    }
    const bad = DB.wheatIndicators.some((ind) => !U.inNorm(ind.norm, row.lab[ind.key]));
    if (bad) return { label: "Ниже нормы", kind: "bad" };
    const drift = DB.wheatIndicators.some((ind) => Math.abs(row.lab[ind.key] - row.passport[ind.key]) > U.passportTolerance[ind.key]);
    if (drift) return { label: "Расхождение с паспортом", kind: "warn" };
    return { label: "В норме", kind: "ok" };
  };
  U.flourStatus = function (check) {
    if (!check.v) return { label: "Ждёт пробы", kind: "warn" };
    const norms = DB.flourNorms[check.grade];
    const bad = DB.flourIndicators.some((ind) => !U.inNorm(norms[ind.key], check.v[ind.key]));
    return bad ? { label: "Отклонение", kind: "bad" } : { label: "В норме", kind: "ok" };
  };

  /* ---------- charts (inline SVG, single axis, thin marks) ---------- */
  function niceMax(v) {
    if (v <= 0) return 1;
    const p = Math.pow(10, Math.floor(Math.log10(v)));
    const n = v / p;
    const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10;
    return step * p;
  }
  function roundedTopRect(x, y, w, h, r) {
    if (h <= 0) return "";
    r = Math.min(r, h, w / 2);
    return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
  }

  /* Columns for one or two series. series: [{key, label, cls}], rows: [{label, values:{key:n}, tip}] */
  U.columns = function ({ rows, series, height = 220, width = 720, tick = (v) => U.fmt(v), labelEvery = 1, directLabel }) {
    const padL = 52, padR = 8, padT = 22, padB = 26;
    const plotW = width - padL - padR, plotH = height - padT - padB;
    const step = niceMax((Math.max(...rows.flatMap((r) => series.map((s) => r.values[s.key] || 0))) * 1.08) / 4);
    const top = Math.ceil((Math.max(...rows.flatMap((r) => series.map((s) => r.values[s.key] || 0))) * 1.08) / step) * step;
    const maxV = top;
    const ticks = [];
    for (let t = 0; t <= top + step / 2; t += step) ticks.push(t);
    const band = plotW / rows.length;
    const groupGap = 2;
    const barW = Math.min(24, (band * 0.72 - groupGap * (series.length - 1)) / series.length);
    const y = (v) => padT + plotH - (v / maxV) * plotH;
    let s = `<svg class="chart" viewBox="0 0 ${width} ${height}" role="img">`;
    ticks.forEach((t) => {
      s += `<line class="grid-line" x1="${padL}" x2="${width - padR}" y1="${y(t)}" y2="${y(t)}"/>`;
      s += `<text x="${padL - 8}" y="${y(t) + 4}" text-anchor="end">${tick(t)}</text>`;
    });
    rows.forEach((r, i) => {
      const gx = padL + i * band + (band - (barW * series.length + groupGap * (series.length - 1))) / 2;
      s += `<g class="col" data-tip="${U.esc(r.tip || "")}">`;
      s += `<rect class="hit" x="${padL + i * band}" y="${padT}" width="${band}" height="${plotH}"/>`;
      series.forEach((ser, j) => {
        const v = r.values[ser.key] || 0;
        const x = gx + j * (barW + groupGap);
        const cls = r.draft && ser.key === series[0].key ? "bar-draft" : ser.cls;
        s += `<path class="${cls}" d="${roundedTopRect(x, y(v), barW, plotH + padT - y(v), 4)}"/>`;
      });
      s += `</g>`;
      if (i % labelEvery === 0 || i === rows.length - 1) {
        s += `<text x="${padL + i * band + band / 2}" y="${height - 8}" text-anchor="middle">${U.esc(r.label)}</text>`;
      }
    });
    if (directLabel) {
      const r = rows[directLabel.index];
      const v = r.values[series[0].key];
      const cx = padL + directLabel.index * band + band / 2;
      s += `<text x="${cx}" y="${y(v) - 6}" text-anchor="middle" style="fill:var(--text);font-weight:600">${directLabel.text}</text>`;
    }
    s += `<line class="axis-line" x1="${padL}" x2="${width - padR}" y1="${padT + plotH}" y2="${padT + plotH}"/>`;
    s += `</svg>`;
    return s;
  };

  U.hbars = function (rows, fmtVal) {
    const max = Math.max(...rows.map((r) => r[1]));
    return `<div class="hbars">${rows.map(([label, v]) => `<div class="hbar" data-tip="${U.esc(label)}: ${U.esc(fmtVal(v))}"><span>${U.esc(label)}</span><div class="track"><div class="fill" style="width:${(v / max) * 100}%"></div></div><span class="val">${fmtVal(v)}</span></div>`).join("")}</div>`;
  };

  /* yield meter: scale 65–80 %, target band 72–76 % */
  U.yieldMeter = function (value, { lo = 72, hi = 76, min = 65, max = 80 } = {}) {
    const pos = (v) => ((Math.max(min, Math.min(max, v)) - min) / (max - min)) * 100;
    const marks = [65, 70, 72, 76, 80];
    return `<div class="meter"><div class="band" style="left:${pos(lo)}%;width:${pos(hi) - pos(lo)}%"></div>${value ? `<div class="mark" style="left:calc(${pos(value)}% - 1px)"></div>` : ""}</div>
      <div class="meter-scale">${marks.map((m) => `<span style="left:${pos(m)}%">${m}%</span>`).join("")}</div>`;
  };
})();
