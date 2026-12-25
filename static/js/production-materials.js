(() => {
  "use strict";
  const box = document.getElementById("planned-materials");
  const items = JSON.parse(document.getElementById("output-materials").textContent);
  const key = text => text.trim().toLowerCase().replace(/\s+/g, " ");
  const lookup = new Map(Object.entries(items).map(([name, data]) => [key(name), data]));
  const fmt = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 6 });
  function show(text, css) {
    const line = document.createElement("p");
    line.className = css;
    line.textContent = text;
    box.append(line);
  }
  function render() {
    const totals = new Map();
    const missing = new Set();
    for (const row of document.querySelectorAll("#output-lines tbody tr")) {
      const name = row.querySelector("[name=product]").value.trim();
      const item = lookup.get(key(name));
      const count = Number(row.querySelector("[name=count]").value.replace(/\s+/g, "").replace(",", "."));
      if (!item || !Number.isFinite(count) || count <= 0) continue;
      if (!item.materials.length) missing.add(name);
      for (const part of item.materials) {
        if (!totals.has(part.id)) totals.set(part.id, { ...part, quantity: 0 });
        totals.get(part.id).quantity += count * Number(part.rate);
      }
    }
    box.replaceChildren();
    for (const item of totals.values()) show(item.name + " — " + fmt.format(item.quantity) + " " + item.unit, "font-medium");
    for (const name of missing) show(name + " — автоматического списания нет", "text-amber-900");
    if (!box.childElementCount) show("Укажите продукцию и количество.", "text-slate-500");
  }
  document.addEventListener("lines:total", render);
  render();
})();
