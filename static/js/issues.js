(() => {
  const form = document.getElementById("issue");
  const body = document.getElementById("issue-rows");
  const fields = form.elements;
  const products = JSON.parse(document.getElementById("issue-products").textContent);
  const places = JSON.parse(document.getElementById("issue-places").textContent);
  const note = document.getElementById("balance-note");
  const get = (row, field) => row.querySelector('[name$="-' + field + '"]');
  const qty = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 3});
  const money = n => (n / 100n).toLocaleString("ru-RU") + "," + String(n % 100n).padStart(2, "0");
  let stock = null, pending = 0;

  function scaled(value, places) {
    const parts = value.replace(/\s/g, "").replace(",", ".").split(".");
    if (parts.length > 2 || !/^\d{1,18}$/.test(parts[0]) || !/^\d*$/.test(parts[1] || "") ||
        (parts[1] || "").length > places) return null;
    return BigInt(parts[0] + (parts[1] || "").padEnd(places, "0"));
  }

  function refresh() {
    const op = fields.operation.value, warehouse = fields.warehouse.value;
    const multi = Object.values(places).filter(id => String(id) === warehouse).length > 1;
    const visibility = {customer: "GROUP", currency: "GROUP", article: "WRITE_OFF",
                        recipient: "WRITE_OFF", source_number: "MILL"};
    form.querySelectorAll("[data-field]").forEach(box => {
      const kind = visibility[box.dataset.field];
      box.hidden = !!kind && kind !== op;
    });
    form.querySelectorAll("[data-op]").forEach(el => el.hidden = el.dataset.op !== op);
    form.querySelectorAll("[data-place]").forEach(el => el.hidden = !multi);
    let total = 0n;
    for (const row of body.rows) {
      row.hidden = get(row, "DELETE").checked;
      if (row.hidden) continue;
      const item = get(row, "product"), place = get(row, "location");
      for (const opt of item.options) opt.hidden = !!opt.value && op === "MILL" && !products[opt.value]?.grain;
      for (const opt of place.options) opt.hidden = !!opt.value && String(places[opt.value]) !== warehouse;
      if (place.selectedOptions[0]?.hidden) place.value = "";
      const product = products[item.value];
      row.querySelector("[data-unit]").textContent = product ? product.unit + (product.pack ? " (× " + Number(product.pack) + ")" : "") : "—";
      const balances = stock?.[item.value] || {};
      const have = place.value ? Number(balances[place.value] || 0) : Math.max(0, ...Object.values(balances).map(Number));
      row.querySelector("[data-stock]").textContent = product && stock ? qty.format(have) : "—";
      const count = scaled(get(row, "quantity").value, 3);
      const price = get(row, "price");
      price.disabled = op !== "GROUP";
      const rate = scaled(price.value, 4);
      const cents = product && count && rate ? (count * rate + 50000n) / 100000n : 0n;
      row.querySelector("[data-amount]").textContent = cents ? money(cents) : "—";
      total += cents;
    }
    document.getElementById("issue-total").textContent = money(total) + " " + fields.currency.value;
  }

  async function reload() {
    const id = ++pending;
    stock = null;
    refresh();
    const warehouse = fields.warehouse.value, day = fields.effective_date.value;
    if (!warehouse || !day) {
      note.textContent = "Выберите склад и дату для проверки остатков.";
      return;
    }
    note.textContent = "Проверяем остатки…";
    try {
      const params = new URLSearchParams({warehouse, day, previous: form.dataset.previous});
      const response = await fetch(form.dataset.balances + "?" + params);
      if (!response.ok) throw Error();
      const data = await response.json();
      if (id !== pending) return;
      stock = data.stock;
      note.textContent = "Остаток на дату до накладной. Автовыбор — одно место с наибольшим запасом.";
      refresh();
    } catch {
      if (id === pending) note.textContent = "Остатки будут проверены при проведении.";
    }
  }

  document.getElementById("add-row").addEventListener("click", () => {
    const count = fields["lines-TOTAL_FORMS"];
    const row = document.getElementById("new-row").content.querySelector("tr").cloneNode(true);
    row.innerHTML = row.innerHTML.replaceAll("__prefix__", count.value);
    count.value = Number(count.value) + 1;
    body.appendChild(row);
    refresh();
    get(row, "product").focus();
  });
  body.addEventListener("click", e => {
    const button = e.target.closest("[data-remove]");
    if (!button) return;
    get(button.closest("tr"), "DELETE").checked = true;
    form.dataset.dirty = "1";
    refresh();
    if (!body.querySelector("tr:not([hidden])")) document.getElementById("add-row").click();
  });
  form.addEventListener("input", refresh);
  form.addEventListener("change", e => {
    if (e.target === fields.operation) {
      for (const row of body.rows) {
        const item = get(row, "product");
        if (fields.operation.value === "MILL" && !products[item.value]?.grain) item.value = "";
      }
    }
    if ([fields.warehouse, fields.effective_date].includes(e.target)) reload();
    else refresh();
  });
  reload();
})();
