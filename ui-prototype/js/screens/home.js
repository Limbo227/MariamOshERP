/* Home: director dashboard and the role desks (рабочий стол). */
(function () {
  const App = window.App, DB = window.DB, U = window.U;

  /* ---------- shared figures ---------- */
  App.fig = function () {
    const prodTodayKg = U.sum(DB.products, (p) => p.today * p.kg);
    const prodTodayBags = U.sum(DB.products, (p) => p.today);
    const prodNovKg = U.sum(DB.prodNov);
    const salesToday = U.sum(DB.sales, (s) => U.saleTotals(s).total);
    const cashIn = U.sum(DB.cashBook.filter((r) => r.dir === "in"), (r) => r.amount);
    const cashOut = U.sum(DB.cashBook.filter((r) => r.dir === "out"), (r) => r.amount);
    const spentToday = U.sum(DB.cashBook.filter((r) => r.dir === "out" && r.op !== "Сдача в банк"), (r) => r.amount);
    const custDebt = U.sum(DB.customers, (c) => c.debt);
    const overLimit = DB.customers.filter((c) => c.limit && c.debt > c.limit);
    const specs = DB.specs.map(U.specFigures);
    const debtByCur = {}, advByCur = {};
    specs.forEach((f) => {
      if (f.debt) debtByCur[f.cur] = (debtByCur[f.cur] || 0) + f.debt;
      if (f.advance) advByCur[f.cur] = (advByCur[f.cur] || 0) + f.advance;
    });
    const wheatBook = DB.wheatStock.w3 + DB.wheatStock.w4;
    const wheatEstimate = wheatBook - prodNovKg / 0.75;
    const inTransit = DB.shipments.filter((s) => s.status === "DRAFT" && !s.arr);
    const arrived = DB.shipments.filter((s) => s.status === "DRAFT" && s.arr);
    const waitingLab = DB.wagonLab.filter((w) => !w.lab);
    return { prodTodayKg, prodTodayBags, prodNovKg, salesToday, cashIn, cashOut, spentToday, custDebt, overLimit, specs, debtByCur, advByCur, wheatBook, wheatEstimate, inTransit, arrived, waitingLab };
  };

  const task = (kind, title, meta, href, action) =>
    `<li><span class="dot ${kind}"></span><div class="t-main"><div class="t-title">${title}</div>${meta ? `<div class="t-meta">${meta}</div>` : ""}</div>${href ? `<a class="btn btn-sm" href="${href}">${action || "Открыть"}</a>` : ""}</li>`;
  App.task = task;
  const tile = (icon, label, href, sub, primary) =>
    `<a class="action-tile ${primary ? "primary" : ""}" href="${href}"><span class="ico">${U.icon(icon, "i-lg")}</span><span>${label}${sub ? `<span class="t-sub">${sub}</span>` : ""}</span></a>`;

  /* ---------- Director dashboard ---------- */
  App.screens.dashboard = {
    title: "Обзор предприятия",
    render() {
      const f = App.fig();
      const debtLines = Object.entries(f.debtByCur).map(([cur, v]) => U.money(v, cur));
      const advText = Object.entries(f.advByCur).map(([cur, v]) => U.money(v, cur)).join(", ");

      const prodRows = DB.prodNov.map((v, i) => ({
        label: String(i + 1),
        values: { f: v },
        draft: i === DB.prodNov.length - 1,
        tip: `${i + 1}.11.2026: ${U.t(v)} муки${DB.prodNotes[i + 1] ? " — " + DB.prodNotes[i + 1] : ""}${i === DB.prodNov.length - 1 ? " (сегодня, черновик)" : ""}`,
      }));
      const moneyRows = DB.moneyDays.map(([d, inn, out]) => ({ label: d.slice(0, 2), values: { a: inn, b: out }, tip: `${d}: пришло ${U.money(inn)}, ушло ${U.money(out)}` }));
      const compact = (v) => (v >= 1e6 ? U.fmt(v / 1e6, 1) + " млн" : v === 0 ? "0" : U.fmt(v / 1000) + " тыс");
      const last = DB.prodMonths[DB.prodMonths.length - 1];
      const lastYield = (last.flour / last.wheat) * 100;

      return `
        ${U.pageHead({
          title: "Обзор предприятия",
          note: "new",
          sub: `${DB.org} · ${DB.todayLong}, данные на 13:20 · деньги в разных валютах не складываются`,
          actions: `<div class="seg"><button class="on" data-seg="day">Сегодня</button><button data-seg="week">Неделя</button><button data-seg="month">Месяц</button></div>${U.btn("Печать", { icon: "print" })}`,
        })}
        <div class="grid g6">
          ${U.kpi({ label: "Выпуск муки сегодня", icon: "factory", value: U.fmt(f.prodTodayKg / 1000, 1), unit: "т", sub: `${U.fmt(f.prodTodayBags)} мешков · за ноябрь ${U.t(f.prodNovKg)}`, link: ["Выпуск за день", "#/prod-day"] })}
          ${U.kpi({ label: "Продажи сегодня", icon: "cart", value: U.fmt(f.salesToday), unit: "сом", sub: `${DB.sales.length} накладных · за ноябрь 56,8 млн сом`, link: ["Продажи", "#/sales"] })}
          ${U.kpi({ label: "Деньги пришли", icon: "in", value: U.fmt(f.cashIn), unit: "сом", sub: "касса; банк за сегодня придёт с выпиской", link: ["Кассовая книга", "#/cash"] })}
          ${U.kpi({ label: "Деньги ушли", icon: "out", value: U.fmt(f.spentToday), unit: "сом", sub: "расходы и подотчёт; сдача в банк 500 000 не считается", link: ["Кассовая книга", "#/cash"] })}
          ${U.kpi({ label: "Нам должны покупатели", icon: "users", value: U.fmt(f.custDebt), unit: "сом", sub: `${DB.customers.filter((c) => c.debt).length} покупателей · ${f.overLimit.length} выше ориентира`, link: ["Покупатели и долги", "#/customers"] })}
          ${U.kpi({ label: "Мы должны поставщикам", icon: "wallet", lines: debtLines, sub: advText ? `аванс: ${advText}` : "", link: ["Долги и авансы", "#/supplier-debts"] })}
        </div>

        <div class="split mt">
          <div class="card">
            <div class="card-head"><h3>Выпуск муки по дням, ноябрь <span class="sub">· тонн, по фасованным мешкам</span></h3><a class="small" href="#/prod-month">Выход за месяц →</a></div>
            <div class="card-body">
              ${U.columns({ rows: prodRows, series: [{ key: "f", cls: "bar-1" }], tick: (v) => U.fmt(v / 1000) + " т", labelEvery: 3, directLabel: { index: prodRows.length - 1, text: U.fmt(f.prodTodayKg / 1000, 1) + " т" } })}
              <div class="row between small muted"><span>9.11 — простой 7 ч (ремонт вальцового станка), 15.11 — плановая остановка</span><span>Светлый столбец — сегодня, ещё не проведён</span></div>
              ${U.tableView(["День", "Мука, т"], DB.prodNov.map((v, i) => [`${i + 1}.11`, U.fmt(v / 1000, 1)]))}
            </div>
          </div>
          <div class="stack">
            <div class="card">
              <div class="card-head"><h3>Выход муки</h3><span class="sub">цель 72–76%</span></div>
              <div class="card-body">
                <div class="row between"><span class="muted small">Октябрь (закрыт)</span><span class="strong">${U.pct(lastYield)}</span></div>
                <div class="mt-s">${U.yieldMeter(lastYield)}</div>
                <div class="alert info mt-s">${U.icon("info")}<div>Ноябрь: выход посчитается, когда технолог внесёт расход пшеницы 30.11. Пока выпущено ${U.t(f.prodNovKg)} муки.</div></div>
              </div>
            </div>
            <div class="card">
              <div class="card-head"><h3>Пшеница</h3><a class="small" href="#/stock">Склад →</a></div>
              <div class="card-body">
                <div class="facts">
                  ${U.fact("По учёту на складе", U.t(f.wheatBook))}
                  ${U.fact("Оценка в силосах", "≈ " + U.t(Math.round(f.wheatEstimate / 1000) * 1000, 0))}
                  ${U.fact("Прибыла, не проведена", `№47 · ${U.t(f.arrived[0].kg, 2)}`)}
                  ${U.fact("В пути", `${f.inTransit.length} поставки · ${U.t(U.sum(f.inTransit, (s) => s.kg), 1)}`)}
                </div>
                <p class="hint mt-s">Расход пшеницы за ноябрь ещё не списан, поэтому «по учёту» больше, чем в силосах. Оценка = учёт − выпуск муки ÷ 75%.</p>
              </div>
            </div>
          </div>
        </div>

        <div class="split mt">
          <div class="card">
            <div class="card-head"><h3>Деньги по дням, сом <span class="sub">· касса и банк, без переводов между своими счетами</span></h3>
              <div class="legend"><span><i class="sw" style="background:var(--chart-1)"></i>Пришло</span><span><i class="sw" style="background:var(--chart-2)"></i>Ушло</span></div></div>
            <div class="card-body">
              ${U.columns({ rows: moneyRows, series: [{ key: "a", cls: "bar-1" }, { key: "b", cls: "bar-2" }], tick: compact, labelEvery: 1 })}
              <div class="small muted">20.11 — оплата поставщику пшеницы в рублях пересчитана в сомы по курсу покупки. 28.11 — только касса, выписка банка придёт завтра.</div>
              ${U.tableView(["День", "Пришло, сом", "Ушло, сом"], DB.moneyDays.map(([d, a, b]) => [d, U.fmt(a), U.fmt(b)]))}
            </div>
          </div>
          <div class="card">
            <div class="card-head"><h3>Продажи по брендам, ноябрь <span class="sub">· сом</span></h3><a class="small" href="#/sales">Продажи →</a></div>
            <div class="card-body">${U.hbars(DB.salesByBrandNov, (v) => U.fmt(v / 1e6, 1) + " млн")}</div>
          </div>
        </div>

        <div class="split-even mt">
          <div class="card">
            <div class="card-head"><h3>Деньги на счетах</h3><span class="sub">каждая валюта отдельно</span></div>
            <div class="card-body flush"><table class="table">
              <thead><tr><th>Счёт</th><th>Тип</th><th class="num">Остаток</th></tr></thead>
              <tbody>${DB.accounts.map((a) => `<tr><td>${a.name} <span class="muted small">${a.mask || ""}</span></td><td>${a.kind}</td><td class="num strong">${U.money(a.balance, a.cur)}</td></tr>`).join("")}</tbody>
            </table></div>
          </div>
          <div class="card">
            <div class="card-head"><h3>Требует внимания</h3></div>
            <ul class="tasks">
              ${task("bad", "ОсОО «Нан-Ордо»: долг 1 140 500 сом — выше ориентира 1 000 000", "Сегодня отгружено 200 мешков «Барс» под реализацию", "#/customers")}
              ${task("warn", "Поставка №47 прибыла 26.11, не проведена", "5 вагонов, 348 650 кг · 3 вагона ждут анализа лаборатории", "#/shipment/47")}
              ${task("bad", "Проба муки в/с 12:30: зольность 0,56%, белизна 53", "Технолог поправил отбор, повторная проба в 14:00", "#/lab-flour")}
              ${task("warn", "Мешок «Жания» 50 кг: осталось 240 шт — на 3 дня", "Нужен заказ мешков", "#/stock")}
              ${task("warn", "Выписка банка: 2 строки не распознаны", "Мбанк KGS за 27.11", "#/bank")}
            </ul>
          </div>
        </div>`;
    },
  };

  /* ---------- Role desks ---------- */
  const desks = {
    operator: (f) => ({
      tiles: [tile("wheat", "Свод закупок", "#/svod", "договоры, спецификации, долг"), tile("plus", "Спецификация", "#/spec-new", "новая к договору", true), tile("wallet", "Оплата поставщику", "#/pay-supplier"), tile("train", "Поставки и вагоны", "#/shipments", "2 в пути, 1 прибыла")],
      tasks: [
        task("warn", "Поставка №47 прибыла 26.11 — проверить и провести", "ТОО «Степной Колос», 5 вагонов, 348 650 кг · после проведения долг вырастет на 7 112 460,00 RUB", "#/shipment/47", "Открыть"),
        task("accent", "Оплатить ТОО «Степной Колос» 3 631 840,00 RUB", "Поставка №46 · срок по договору — 03.12.2026", "#/pay-supplier", "Оплатить"),
        task("accent", "ТОО «Нива-Есиль»: долг 20 964,80 USD", "Спецификация №1 к NE-14/2026", "#/supplier-debts"),
        task("", "В пути: №48 (Алтай Нива, до Узбекистана) и №49 (Нива-Есиль)", "Ожидаются 02.12 и 04.12 · 695 400 кг", "#/shipments"),
        task("ok", "Спецификация №3 к KZ-2026/07 будет выполнена на 99,7%", "После проведения №47 её можно отметить «Выполнено»", "#/spec/sp3"),
      ],
      side: `${U.kpi({ label: "Мы должны поставщикам", icon: "wallet", lines: Object.entries(f.debtByCur).map(([c, v]) => U.money(v, c)), sub: "аванс " + Object.entries(f.advByCur).map(([c, v]) => U.money(v, c)).join(", ") })}
             ${U.kpi({ label: "Мбанк RUB", icon: "bank", value: U.money(3905640, "RUB"), sub: "хватает на оплату №46" })}
             ${U.kpi({ label: "Оптима USD", icon: "bank", value: U.money(21380, "USD") })}`,
    }),
    priemshik: (f) => ({
      tiles: [tile("train", "Поставка №47", "#/shipment/47", "прибыла 26.11 — продолжить", true), tile("plus", "Новая поставка", "#/shipment/new"), tile("doc", "Все поставки", "#/shipments"), tile("flask", "Анализы вагонов", "#/lab", "смотреть")],
      tasks: [
        task("warn", "№47: внесены 5 из 5 вагонов, вес совпадает с документами", "Осталось: провести расход «Фитоконтроль» 6 000 сом из подотчёта", "#/shipment/47"),
        task("accent", "№48 (ООО «Алтай Нива») — условия «до Узбекистана»", "Таможня на Кара-Суу и ЖД тариф по КР — наши расходы. Подотчёт 40 000 сом выдан сегодня", "#/shipments"),
        task("", "№49 (ТОО «Нива-Есиль») ожидается 04.12 на Жалал-Абад", "6 вагонов, 419 400 кг по документам", "#/shipments"),
        task("warn", "Подотчёт на руках: 40 000 сом", "Отчитаться чеками после таможенного оформления №48", ""),
      ],
      side: `${U.kpi({ label: "В пути", icon: "train", value: f.inTransit.length, unit: "поставки", sub: U.kg(U.sum(f.inTransit, (s) => s.kg)) })}
             ${U.kpi({ label: "Подотчёт на руках", icon: "cash", value: "40 000", unit: "сом" })}`,
    }),
    lab: (f) => ({
      tiles: [tile("flask", "Вагон 94051233", "#/lab-wagon/94051233", "анализ начат — продолжить", true), tile("train", "Анализы вагонов", "#/lab", `${f.waitingLab.length} ждут`), tile("factory", "Контроль муки", "#/lab-flour", "повторная проба в 14:00"), tile("plus", "Проба муки", "#/lab-flour")],
      tasks: [
        task("accent", "Поставка №47: 3 вагона ещё без анализа", "94051233 — начат, 94051234 и 94051235 — ждут", "#/lab"),
        task("warn", "Повторная проба муки в/с в 14:00", "В 12:30 зольность 0,56% и белизна 53 — вне нормы", "#/lab-flour"),
        task("bad", "Вагон 94050813 (поставка №46): клейковина 21,8% — ниже нормы 23%", "По паспорту было 24,0% · оператор и директор видят это в своде", "#/lab"),
      ],
      side: `${U.kpi({ label: "Ждут анализа", icon: "train", value: f.waitingLab.length, unit: "вагона" })}
             ${U.kpi({ label: "Пробы муки сегодня", icon: "flask", value: "4 из 5", sub: "1 отклонение" })}`,
    }),
    tech: (f) => ({
      tiles: [tile("factory", "Выпуск за сегодня", "#/prod-day", `черновик · ${U.t(f.prodTodayKg)}`, true), tile("box", "Остатки на конец дня", "#/prod-day?tab=count", "2 позиции не посчитаны"), tile("chart", "Выход муки за месяц", "#/prod-month", "30.11 — внести расход пшеницы"), tile("flask", "Контроль муки", "#/lab-flour")],
      tasks: [
        task("accent", "Выпуск 28.11 — черновик", `${U.fmt(f.prodTodayBags)} мешков, ${U.t(f.prodTodayKg)} муки · провести в конце смены`, "#/prod-day"),
        task("warn", "Остатки на конец дня: не посчитаны «Дилора» 50 кг и «Жания» 50 кг", "", "#/prod-day?tab=count"),
        task("bad", "Проба в/с 12:30 вне нормы: зольность 0,56%", "Повторная проба в 14:00", "#/lab-flour"),
        task("warn", "Мешок «Жания» 50 кг: 240 шт — хватит на 3 дня", "Сообщить оператору о закупке мешков", "#/stock"),
        task("", "30.11 — внести расход пшеницы за ноябрь", "По нему посчитается выход муки за месяц", "#/prod-month"),
      ],
      side: `${U.kpi({ label: "Мука за ноябрь", icon: "factory", value: U.fmt(f.prodNovKg / 1000, 1), unit: "т" })}
             ${U.kpi({ label: "Выход за октябрь", icon: "chart", value: "75,0", unit: "%", sub: "цель 72–76%" })}`,
    }),
    cashier: (f) => ({
      tiles: [tile("cart", "Новая продажа", "#/sale-new", "накладная и оплата", true), tile("in", "Приход в кассу", "#/cash-doc?tab=in"), tile("out", "Расход из кассы", "#/cash-doc?tab=out"), tile("bank", "Сдача в банк", "#/cash-doc?tab=bank"), tile("users", "Покупатели и долги", "#/customers"), tile("tag", "Цены на сегодня", "#/prices", "изменены сегодня")],
      tasks: [
        task("accent", "Цены изменены сегодня с 08:00", "Барс 50 кг — 2 150, Элита 50 кг — 2 250, Сонун 50 кг — 2 100, Дилора 50 кг — 1 920", "#/prices"),
        task("bad", "ОсОО «Нан-Ордо»: долг 1 140 500 — выше ориентира", "Новая отгрузка в долг — только с разрешения директора", "#/customers"),
        task("warn", "ИП Сыдыкова А.: последняя оплата 03.11 — 25 дней назад", "Долг 318 250 сом", "#/customers"),
        task("ok", "Сдача в банк 500 000 сом проведена в 13:00", "РКО-001910", "#/cash"),
      ],
      side: `${U.kpi({ label: "В кассе сейчас", icon: "cash", value: U.fmt(DB.cashOpening + f.cashIn - f.cashOut), unit: "сом", sub: `утром ${U.fmt(DB.cashOpening)} · приход ${U.fmt(f.cashIn)} · расход ${U.fmt(f.cashOut)}` })}
             ${U.kpi({ label: "Продано сегодня", icon: "cart", value: U.fmt(f.salesToday), unit: "сом", sub: `${DB.sales.length} накладных` })}`,
    }),
    accountant: (f) => ({
      tiles: [tile("bank", "Выписки банка", "#/bank", "2 строки требуют внимания", true), tile("upload", "Загрузить выписку", "#/bank", "файл банка в формате 1С"), tile("swap", "Конвертация", "#/convert"), tile("wallet", "Долги поставщикам", "#/supplier-debts"), tile("cash", "Кассовая книга", "#/cash")],
      tasks: [
        task("warn", "Мбанк KGS 27.11: 2 строки требуют внимания", "Экспедирование 18 000 — привязать к поставке; перевод 35 000 от физ. лица — выбрать покупателя", "#/bank"),
        task("accent", "Касса сдала 500 000 сом сегодня в 13:00", "Строка появится в выписке Мбанк KGS за 28.11", "#/cash"),
        task("", "Оптима USD: выписка за 27.11 не загружена", "", "#/bank"),
      ],
      side: DB.accounts.filter((a) => a.kind === "Банк").map((a) => U.kpi({ label: a.name, icon: "bank", value: U.money(a.balance, a.cur) })).join(""),
    }),
  };

  App.screens.home = {
    title: "Рабочий стол",
    render(param, st) {
      const f = App.fig();
      const role = App.roles[st.role];
      const user = DB.users.find((u) => u.id === role.user);
      const d = (desks[st.role] || desks.operator)(f);
      return `
        ${U.pageHead({ title: `Добрый день, ${user.name}`, note: "new", sub: `${role.name}: ${role.about.toLowerCase()} · ${DB.todayLong}` })}
        <div class="action-tiles">${d.tiles.join("")}</div>
        <div class="main-side mt">
          <div class="card"><div class="card-head"><h3>Сегодня и требует внимания</h3><span class="sub">${d.tasks.length} пунктов</span></div><ul class="tasks">${d.tasks.join("")}</ul></div>
          <div class="stack">${d.side}</div>
        </div>`;
    },
  };
})();
