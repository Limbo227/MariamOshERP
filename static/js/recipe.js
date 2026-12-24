(() => {
  "use strict";
  const form = document.getElementById("recipe-form");
  const body = document.getElementById("recipe-rows");
  const batch = document.getElementById("batch");
  const materials = JSON.parse(document.getElementById("material-data").textContent);
  const key = value => value.trim().replace(/\s+/g, " ").toLowerCase();
  const number = value => Number(value.replace(/\s+/g, "").replace(",", "."));
  const fmt = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 6 });
  const byName = new Map();
  for (const [label, item] of Object.entries(materials)) {
    for (const name of [label, item.name, item.sku]) {
      const id = key(name);
      byName.set(id, byName.has(id) && byName.get(id) !== item ? null : item);
    }
  }
  const get = (row, name) => row.querySelector('[name$="-' + name + '"]');
  function refresh() {
    for (const row of body.rows) {
      row.hidden = get(row, "DELETE").checked;
      if (row.hidden) continue;
      const item = byName.get(key(get(row, "material").value));
      const select = get(row, "unit");
      const qty = get(row, "quantity");
      const unit = item ? item.unit : "";
      if (select.dataset.base !== unit) {
        const first = select.dataset.base === undefined;
        select.dataset.base = unit;
        select.replaceChildren(new Option(item ? item.label : "Авто", unit));
        if (unit === "KG") select.add(new Option("г", "G"));
        if (unit === "L") select.add(new Option("мл", "ML"));
        if (first && select.dataset.unit) select.value = select.dataset.unit;
        if (!select.value) select.value = unit;
        if (unit === "PCS" && !qty.value) qty.value = "1";
      }
      row.querySelector("[data-stock]").textContent = item ? "На складе " + item.stock + " " + item.label : "";
      const amount = number(qty.value) * number(batch.value);
      let text = "—";
      if (item && Number.isFinite(amount) && amount > 0) {
        const value = select.value === unit ? amount : amount / 1000;
        text = fmt.format(value) + " " + item.label;
      }
      row.querySelector("[data-total]").textContent = text;
    }
  }
  function add() {
    const count = form.elements["lines-TOTAL_FORMS"];
    const row = document.getElementById("blank-material").content.querySelector("tr").cloneNode(true);
    row.innerHTML = row.innerHTML.replaceAll("__prefix__", count.value);
    count.value = Number(count.value) + 1;
    body.append(row);
    refresh();
    get(row, "material").focus();
  }
  document.getElementById("add-material").addEventListener("click", add);
  body.addEventListener("click", event => {
    const button = event.target.closest("[data-remove]");
    if (!button) return;
    get(button.closest("tr"), "DELETE").checked = true;
    form.dataset.dirty = "1";
    refresh();
    if (!body.querySelector("tr:not([hidden])")) add();
  });
  form.addEventListener("input", refresh);
  form.addEventListener("change", refresh);
  refresh();
})();
