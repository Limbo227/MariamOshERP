/* Stock: balances on the raw and finished goods warehouses. */
(function () {
  const App = window.App, DB = window.DB, U = window.U;

  App.screens.stock = {
    title: "Остатки на складах",
    render(param, st) {
      const f = App.fig();
      const showMoney = !["tech", "lab", "cashier"].includes(st.role);
      const fg = DB.products.map((p) => `<tr>
          <td class="nowrap"><span class="strong">${p.brand}</span> ${U.tag(p.grade, "accent")}</td><td class="nowrap">${p.kg} кг</td>
          <td class="num strong">${U.fmt(p.stock)}</td><td class="num">${U.fmt(p.stock * p.kg)}</td>
          <td class="num muted">+ ${U.fmt(p.today)}</td>
          ${showMoney ? `<td class="num">${U.fmt(p.stock * p.price)}</td>` : ""}</tr>`).join("");
      const bp = DB.byproducts.map((p) => `<tr><td><span class="strong">${p.name}</span></td><td>${p.bagKg ? "мешки " + p.bagKg + " кг" : "навалом"}</td>
          <td class="num">${p.bagKg ? U.fmt(p.stockKg / p.bagKg) : "—"}</td><td class="num strong">${U.fmt(p.stockKg)}</td>
          <td class="num muted">+ ${U.fmt(p.todayKg)}</td>${showMoney ? `<td class="num">${U.fmt(p.stockKg * p.price)}</td>` : ""}</tr>`).join("");
      const flourBags = U.sum(DB.products, (p) => p.stock), flourKg = U.sum(DB.products, (p) => p.stock * p.kg);
      const sacks = DB.sacks.map((s) => {
        const days = Math.floor(s.stock / s.perDay);
        return `<tr><td>${s.name}</td><td class="num strong">${U.fmt(s.stock)}</td><td class="num muted">${U.fmt(s.perDay)}</td>
          <td>${days <= 5 ? U.badge(`на ${days} дн.`, "bad") : days <= 10 ? U.badge(`на ${days} дн.`, "warn") : U.badge(`на ${days} дн.`, "ok")}</td></tr>`;
      }).join("");
      return `
        ${U.pageHead({ title: "Остатки на складах", note: "improved", sub: `${DB.today}, 13:20 · два склада: сырьё и готовая продукция · мешки и килограммы рядом`, actions: `${U.btn("Движения", { icon: "swap", href: "#/moves" })}${U.btn("Excel", { icon: "download" })}` })}
        <div class="grid g4">
          ${U.kpi({ label: "Мука на складе", icon: "box", value: U.fmt(flourBags), unit: "мешков", sub: U.t(flourKg) })}
          ${U.kpi({ label: "Отруби, сечка, чан", icon: "box", value: U.fmt(U.sum(DB.byproducts, (p) => p.stockKg) / 1000, 1), unit: "т" })}
          ${U.kpi({ label: "Пшеница по учёту", icon: "wheat", value: U.fmt(f.wheatBook / 1000, 1), unit: "т", sub: `≈ ${U.t(Math.round(f.wheatEstimate / 1000) * 1000, 0)} в силосах (оценка)` })}
          ${U.kpi({ label: "Мешки заканчиваются", icon: "alert", value: "1", sub: "«Жания» 50 кг — на 3 дня" })}
        </div>
        <div class="grid g2 mt" style="align-items:start">
          <div class="card"><div class="card-head"><h3>Склад готовой продукции</h3><span class="sub">выпуск сегодня — черновик, ещё не на складе</span></div>
            <div class="table-wrap"><table class="table">
              <thead><tr><th>Продукт</th><th>Фасовка</th><th class="num">Мешков</th><th class="num">Кг</th><th class="num">Выпуск сегодня</th>${showMoney ? '<th class="num">По цене сегодня, сом</th>' : ""}</tr></thead>
              <tbody>${fg}<tr class="group"><td colspan="${showMoney ? 6 : 5}">Отруби и отходы</td></tr>${bp}</tbody>
              <tfoot><tr><td colspan="2">Мука итого</td><td class="num">${U.fmt(flourBags)}</td><td class="num">${U.fmt(flourKg)}</td><td></td>${showMoney ? `<td class="num">${U.fmt(U.sum(DB.products, (p) => p.stock * p.price))}</td>` : ""}</tr></tfoot>
            </table></div>
          </div>
          <div class="stack">
            <div class="card"><div class="card-head"><h3>Склад сырья — пшеница</h3></div>
              <div class="table-wrap"><table class="table">
                <thead><tr><th>Пшеница</th><th class="num">По учёту, кг</th><th class="num">т</th></tr></thead>
                <tbody>${Object.entries(DB.wheat).map(([k, w]) => `<tr><td>${w.name}</td><td class="num strong">${U.fmt(DB.wheatStock[k])}</td><td class="num">${U.fmt(DB.wheatStock[k] / 1000, 1)}</td></tr>`).join("")}</tbody>
                <tfoot><tr><td>Итого</td><td class="num">${U.fmt(f.wheatBook)}</td><td class="num">${U.fmt(f.wheatBook / 1000, 1)}</td></tr></tfoot>
              </table></div>
              <div class="card-body">${U.alert("warn", `Расход пшеницы за ноябрь ещё не списан — технолог внесёт его 30.11. По выпуску муки в силосах сейчас примерно <b>${U.t(Math.round(f.wheatEstimate / 1000) * 1000, 0)}</b>. Прибыла и не проведена поставка №47 — ${U.kg(348650)}.`)}</div>
            </div>
            <div class="card"><div class="card-head"><h3>Склад сырья — пустые мешки</h3><span class="sub">расход в день — по среднему выпуску</span></div>
              <div class="table-wrap"><table class="table table-dense">
                <thead><tr><th>Мешок</th><th class="num">Шт</th><th class="num">В день</th><th>Хватит</th></tr></thead>
                <tbody>${sacks}</tbody>
              </table></div>
            </div>
          </div>
        </div>`;
    },
  };

  App.placeholder("moves", "Движения товара", "/stock/moves/", ["Каждое движение по складу: дата, документ, товар, склад, приход и расход", "Фильтры по складу, товару и периоду", "Переход в документ, который сделал движение"]);
})();
