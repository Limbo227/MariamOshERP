/* Money: cash book, cash document, bank statement, supplier debts and supplier payment. */
(function () {
  const App = window.App, DB = window.DB, U = window.U;

  /* ---------- Cash book (кассовая книга за день) ---------- */
  App.screens.cash = {
    title: "Кассовая книга",
    render(param, st) {
      let bal = DB.cashOpening;
      const inSum = U.sum(DB.cashBook.filter((r) => r.dir === "in"), (r) => r.amount);
      const outSum = U.sum(DB.cashBook.filter((r) => r.dir === "out"), (r) => r.amount);
      const rows = DB.cashBook.map((r) => {
        bal += r.dir === "in" ? r.amount : -r.amount;
        return `<tr>
          <td>${U.state("posted")}</td><td>${r.time}</td><td class="strong">${r.doc}</td>
          <td class="num ${r.dir === "in" ? "strong" : ""}">${r.dir === "in" ? U.fmt(r.amount) : ""}</td>
          <td class="num ${r.dir === "out" ? "strong" : ""}">${r.dir === "out" ? U.fmt(r.amount) : ""}</td>
          <td>${r.op === "Сдача в банк" || r.op === "Выдача под отчёт" ? U.tag(r.op, "accent") : r.op}</td>
          <td>${U.esc(r.who)}</td><td class="small muted">${U.esc(r.basis)}</td>
          <td class="num">${U.fmt(bal)}</td></tr>`;
      }).join("");
      const canAdd = App.can(st.role, "cash-doc");
      return `
        ${U.pageHead({
          title: "Кассовая книга",
          note: "improved",
          sub: `Касса KGS · ${DB.todayLong} · кассир Осмонов Д.`,
          actions: canAdd ? `${U.btn("Приход", { kind: "primary", icon: "in", href: "#/cash-doc?tab=in" })}${U.btn("Расход", { icon: "out", href: "#/cash-doc?tab=out" })}${U.btn("Сдача в банк", { icon: "bank", href: "#/cash-doc?tab=bank" })}` : "",
        })}
        <div class="grid g4">
          ${U.kpi({ label: "Остаток утром", icon: "cash", value: U.fmt(DB.cashOpening), unit: "сом" })}
          ${U.kpi({ label: "Приход", icon: "in", value: U.fmt(inSum), unit: "сом", sub: `${DB.cashBook.filter((r) => r.dir === "in").length} документов` })}
          ${U.kpi({ label: "Расход", icon: "out", value: U.fmt(outSum), unit: "сом", sub: "в т. ч. сдача в банк 500 000" })}
          ${U.kpi({ label: "Остаток сейчас", icon: "cash", value: U.fmt(DB.cashOpening + inSum - outSum), unit: "сом", sub: "сверьте с наличными в конце дня" })}
        </div>
        <div class="card mt">
          <div class="list-toolbar">
            ${U.select(["Сегодня, 28.11.2026", "27.11.2026", "26.11.2026", "Период…"], "Сегодня, 28.11.2026", 'style="width:190px"')}
            <div class="row chip-group"><span class="chip-filter on">Все</span><span class="chip-filter">Приход</span><span class="chip-filter">Расход</span></div>
            <span style="flex:1"></span>
            ${U.btn("Закрыть день", { size: "sm", icon: "check", attrs: `data-toast="Прототип: кассир вводит фактические наличные, система показывает расхождение и закрывает день."` })}
            ${U.btn("Печать", { size: "sm", icon: "print" })}
          </div>
          <div class="table-wrap"><table class="table">
            <thead><tr><th class="col-state"></th><th>Время</th><th>Документ</th><th class="num">Приход</th><th class="num">Расход</th><th>Операция</th><th>От кого / кому</th><th>Основание</th><th class="num">Остаток</th></tr></thead>
            <tbody><tr class="sub"><td></td><td colspan="7">Остаток на начало дня</td><td class="num strong">${U.fmt(DB.cashOpening)}</td></tr>${rows}</tbody>
            <tfoot><tr><td></td><td colspan="2">Итого за день</td><td class="num">${U.fmt(inSum)}</td><td class="num">${U.fmt(outSum)}</td><td colspan="3"></td><td class="num">${U.fmt(bal)}</td></tr></tfoot>
          </table></div>
        </div>`;
    },
  };

  /* ---------- Cash document: приход / расход / сдача в банк / под отчёт ---------- */
  App.screens["cash-doc"] = {
    title: "Кассовый документ",
    render(param, st) {
      const now = DB.cashOpening + U.sum(DB.cashBook, (r) => (r.dir === "in" ? r.amount : -r.amount));
      const k6 = U.customer("k6");
      const ships = DB.shipments.filter((s) => s.status === "DRAFT" || s.no >= 45).sort((a, b) => b.no - a.no);
      return `
        ${U.pageHead({ title: "Кассовый документ", note: "improved", sub: `Касса KGS · сейчас в кассе ${U.money(now)}` })}
        <div class="tabs" data-tabs="cd">
          <button class="tab" data-tab="in">${U.icon("in", "i-sm")} Приход</button>
          <button class="tab on" data-tab="out">${U.icon("out", "i-sm")} Расход</button>
          <button class="tab" data-tab="bank">${U.icon("bank", "i-sm")} Сдача в банк</button>
          <button class="tab" data-tab="adv">${U.icon("users", "i-sm")} Под отчёт</button>
        </div>
        <div class="main-side">
          <div class="card"><div class="card-body">
            <div data-group="cd" data-panel="in" class="hidden">
              <div class="field" style="margin-bottom:14px"><span class="label">Что за приход</span><div class="seg seg-lg"><button class="on" data-seg="debt">Оплата долга покупателя</button><button data-seg="other">Прочий приход</button></div></div>
              <div class="form-grid cols-2">
                ${U.field("Покупатель", U.select(DB.customers.filter((c) => c.debt).map((c) => [c.id, `${c.name} — долг ${U.money(c.debt)}`]), "k6"), { req: true, span: "all" })}
                ${U.field("Сумма", U.withAddon(U.input("100 000", { num: true }), "сом"), { req: true })}
                ${U.field("Дата и время", U.input("28.11.2026 13:40"))}
                ${U.field("Комментарий", `<textarea class="textarea" placeholder="Например: за накладные РН-000390, РН-000398"></textarea>`, { span: "all" })}
              </div>
              <div class="mt">${U.alert("info", `Долг ${k6.name}: ${U.money(k6.debt)} → после оплаты ${U.money(k6.debt - 100000)}. Оплата закрывает самые ранние накладные.`)}</div>
            </div>
            <div data-group="cd" data-panel="out">
              <div class="form-grid cols-2">
                ${U.field("Статья расхода", U.select(DB.expenseItems, "Ремонт оборудования"), { req: true })}
                ${U.field("Сумма", U.withAddon(U.input("18 500", { num: true }), "сом"), { req: true })}
                ${U.field("Кому выдано", U.input("ОсОО «Агро-Механика»"), { req: true })}
                ${U.field("Дата и время", U.input("28.11.2026 13:40"))}
                ${U.field("Относится к поставке пшеницы", U.select([["", "— нет —"], ...ships.map((s) => [String(s.no), `Поставка №${s.no} · ${s.from} → ${s.to}`])], ""), { span: "all", hint: "выберите, если это разгрузка, таможня или ЖД — расход попадёт в калькуляцию поставки" })}
                ${U.field("Основание", `<textarea class="textarea">Подшипники для вальцового станка №3, 4 шт.</textarea>`, { span: "all" })}
              </div>
            </div>
            <div data-group="cd" data-panel="bank" class="hidden">
              <div class="form-grid cols-2">
                ${U.field("Счёт в банке", U.select(DB.accounts.filter((a) => a.kind === "Банк" && a.cur === "KGS").map((a) => [a.name, `${a.name} ${a.mask}`]), "Мбанк KGS"), { req: true })}
                ${U.field("Сумма", U.withAddon(U.input("500 000", { num: true }), "сом"), { req: true })}
                ${U.field("Кто сдаёт", U.input("Осмонов Д."))}
                ${U.field("Дата и время", U.input("28.11.2026 13:00"))}
              </div>
              <div class="mt">${U.alert("info", "Это перевод между своими деньгами — не расход. Когда бухгалтер загрузит выписку, строка «Взнос наличных» сверится с этим документом сама.")}</div>
            </div>
            <div data-group="cd" data-panel="adv" class="hidden">
              <div class="form-grid cols-2">
                ${U.field("Сотрудник", U.select(["Токтогулов Э. (приёмщик)", "Мамытов Р. (технолог)", "Садыкова А. (оператор)"], "Токтогулов Э. (приёмщик)"), { req: true })}
                ${U.field("Сумма", U.withAddon(U.input("40 000", { num: true }), "сом"), { req: true })}
                ${U.field("На что", U.input("Таможенное оформление, поставка №48"), { span: "all" })}
              </div>
              <div class="mt">${U.alert("info", "Сотрудник потом отчитывается расходами с чеками — они закрывают подотчёт. На руках у Токтогулова Э. сейчас 40 000 сом.")}</div>
            </div>
          </div>
          <div class="card-foot row">
            ${U.btn("Провести и закрыть", { kind: "primary", icon: "check", attrs: `data-toast="Прототип: кассовый документ проведён и появился в кассовой книге."` })}
            ${U.btn("Провести и напечатать", { icon: "print" })}
            ${U.btn("Отмена", { kind: "ghost", href: "#/cash" })}
          </div></div>
          <div class="stack">
            <div class="card"><div class="card-head"><h3>Касса</h3></div><div class="card-body">
              <dl class="dl"><dt>Сейчас</dt><dd class="num">${U.money(now)}</dd><dt>Этот документ</dt><dd class="num" style="color:var(--bad)">− ${U.money(18500)}</dd><dt class="strong" style="color:var(--text)">После</dt><dd class="num strong">${U.money(now - 18500)}</dd></dl>
            </div></div>
            <div class="card"><div class="card-head"><h3>Последние расходы</h3><a class="small" href="#/cash">Книга →</a></div>
              <ul class="tasks">${DB.cashBook.filter((r) => r.dir === "out").slice(-4).reverse().map((r) => `<li><span class="dot"></span><div class="t-main"><div class="t-title">${U.money(r.amount)} · ${r.op}</div><div class="t-meta">${r.time} · ${U.esc(r.basis)}</div></div></li>`).join("")}</ul></div>
          </div>
        </div>`;
    },
  };

  /* ---------- Bank statement ---------- */
  App.screens.bank = {
    title: "Выписки банка",
    render() {
      const inSum = U.sum(DB.bankLines.filter((l) => l.dir === "in"), (l) => l.amount);
      const outSum = U.sum(DB.bankLines.filter((l) => l.dir === "out"), (l) => l.amount);
      const closing = DB.bankOpening + inSum - outSum;
      const stBadge = { ok: U.badge("Распознано", "ok"), check: U.badge("Проверьте", "warn"), unknown: U.badge("Не распознано", "bad") };
      const ops = ["Поступление от покупателя", "Прочее поступление", "Сдача в банк из кассы", "Конвертация валют", "Оплата поставщику", "Расход", "Расход поставки"];
      const rows = DB.bankLines.map((l) => {
        let target;
        if (l.state === "check") target = `<div class="row" style="flex-wrap:nowrap">${U.select(DB.shipments.filter((s) => s.status === "DRAFT").map((s) => [String(s.no), `Поставка №${s.no}`]), "48", 'style="width:150px"')}${U.select(["Экспедирование", "ЖД тариф по КР", "Таможенное оформление"], "Экспедирование", 'style="width:150px"')}</div>`;
        else if (l.state === "unknown") target = U.select([["", "Выберите покупателя…"], ...DB.customers.filter((c) => !c.retail).map((c) => [c.id, c.name])], "");
        else target = `<span class="small">${U.esc(l.target)}</span>`;
        return `<tr class="${l.state === "ok" ? "" : "selected"}">
          <td class="col-n">${l.n}</td><td>${stBadge[l.state]}</td>
          <td class="two-line"><span class="strong">${U.esc(l.party)}</span><div class="muted">${U.esc(l.purpose)}</div></td>
          <td class="num cell-ok">${l.dir === "in" ? U.fmt(l.amount, 2) : ""}</td>
          <td class="num">${l.dir === "out" ? U.fmt(l.amount, 2) : ""}</td>
          <td style="min-width:190px">${l.state === "ok" ? l.match : U.select([["", "Выберите…"], ...ops], l.match)}</td>
          <td style="min-width:220px">${target}</td></tr>`;
      }).join("");
      const okCount = DB.bankLines.filter((l) => l.state === "ok").length;
      return `
        ${U.pageHead({ title: "Выписки банка", note: "new", sub: "Файл выписки из интернет-банка (формат 1С) загружается целиком. Покупателей, сдачу из кассы, конвертацию и комиссии система узнаёт сама — бухгалтер проверяет остальное." })}
        <div class="cmdbar">
          ${U.btn("Загрузить выписку", { kind: "primary", icon: "upload", attrs: `data-toast="Прототип: выберите файл .txt из интернет-банка (1CClientBankExchange). Строки, которые уже есть в системе, не задвоятся."` })}
          ${U.select(DB.accounts.filter((a) => a.kind === "Банк").map((a) => [a.name, `${a.name} ${a.mask}`]), "Мбанк KGS", 'style="width:190px"')}
          ${U.select(["27.11.2026", "26.11.2026", "25.11.2026"], "27.11.2026", 'style="width:130px"')}
          ${U.btn(`Провести распознанные (${okCount})`, { icon: "check", attrs: `data-toast="Прототип: ${okCount} строк проведены как денежные документы."` })}
          <span class="spacer"></span><span class="small muted">Загружено 28.11 08:15 · Жолдошева Ч.</span>
        </div>
        <div class="grid g4">
          ${U.kpi({ label: "Остаток на начало", icon: "bank", value: U.fmt(DB.bankOpening, 2), unit: "сом" })}
          ${U.kpi({ label: "Поступило", icon: "in", value: U.fmt(inSum, 2), unit: "сом", sub: `${DB.bankLines.filter((l) => l.dir === "in").length} строки` })}
          ${U.kpi({ label: "Списано", icon: "out", value: U.fmt(outSum, 2), unit: "сом", sub: `${DB.bankLines.filter((l) => l.dir === "out").length} строки` })}
          ${U.kpi({ label: "Остаток на конец", icon: "check", value: U.fmt(closing, 2), unit: "сом", sub: "совпадает с банком ✓" })}
        </div>
        <div class="card mt">
          <div class="list-toolbar"><div class="row chip-group">
            <span class="chip-filter on">Все <span class="count">${DB.bankLines.length}</span></span>
            <span class="chip-filter">Требуют внимания <span class="count">${DB.bankLines.length - okCount}</span></span>
            <span class="chip-filter">Распознано <span class="count">${okCount}</span></span></div></div>
          <div class="table-wrap"><table class="table">
            <thead><tr><th class="col-n">N</th><th>Статус</th><th>Контрагент и назначение платежа</th><th class="num">Поступило</th><th class="num">Списано</th><th>Операция в системе</th><th>Куда отнести</th></tr></thead>
            <tbody>${rows}</tbody>
            <tfoot><tr><td></td><td colspan="2">Итого</td><td class="num">${U.fmt(inSum, 2)}</td><td class="num">${U.fmt(outSum, 2)}</td><td colspan="2"></td></tr></tfoot>
          </table></div>
          <div class="card-foot small muted">Оплаты поставщикам, внесённые оператором, сверяются со строками выписки и не задваиваются. Правило распознавания можно запомнить: «ОсОО «ЭнергоСбыт Юг» → Расход: Электричество».</div>
        </div>`;
    },
  };

  App.placeholder("convert", "Конвертация валют", "/finance/convert/", ["Списано с одного нашего счёта и зачислено на другой в другой валюте", "Курс считается из двух сумм", "Курс покупки рублей и долларов используется в калькуляции поставки (новое)"]);

  /* ---------- Supplier debts and advances ---------- */
  App.screens["supplier-debts"] = {
    title: "Долги и авансы поставщикам",
    render(param, st) {
      // open positions per posted shipment, payments closed from the earliest
      const groups = DB.suppliers.map((sup) => {
        const specs = DB.specs.filter((s) => U.contract(s.contract).supplier === sup.id).map(U.specFigures);
        const cur = specs[0].cur;
        const positions = [];
        specs.forEach((f) => {
          let pay = f.paidTotal;
          f.posted.slice().sort((a, b) => a.no - b.no).forEach((sh) => {
            const amt = U.round2(sh.kg * f.spec.price);
            const closed = Math.min(pay, amt);
            pay = U.round2(pay - closed);
            positions.push({ f, sh, amt, closed, rest: U.round2(amt - closed) });
          });
        });
        const open = positions.filter((p) => p.rest > 0);
        const debt = U.sum(open, (p) => p.rest);
        const adv = U.sum(specs, (f) => f.advance);
        const drafts = specs.flatMap((f) => f.drafts.map((sh) => ({ f, sh, amt: U.round2(sh.kg * f.spec.price) })));
        return { sup, cur, open, debt, adv, drafts, specs };
      });
      const due = { 46: ["03.12.2026", "через 5 дней", "accent"], 45: ["12.11.2026", "просрочено 16 дн.", "bad"] };
      const rows = groups.map((g) => {
        let r = `<tr class="group"><td colspan="7">${U.esc(g.sup.name)} <span class="muted">· ${g.cur}</span> <span class="muted small">· долг ${U.money(g.debt, g.cur)}${g.adv ? ` · аванс ${U.money(g.adv, g.cur)}` : ""}</span></td></tr>`;
        if (!g.open.length) r += `<tr><td colspan="7" class="muted">${g.adv ? `Открытых долгов нет. Аванс ${U.money(g.adv, g.cur)} закроет следующую поставку (${g.drafts.map((d) => "№" + d.sh.no).join(", ")}).` : "Открытых долгов нет."}</td></tr>`;
        g.open.forEach((p) => {
          const d = due[p.sh.no] || ["—", "", ""];
          r += `<tr><td class="two-line nowrap"><a href="#/shipment/${p.sh.no}">Поставка №${p.sh.no}</a><div class="muted"><a href="#/spec/${p.f.spec.id}">${U.specLabel(p.f.spec)}</a></div></td><td>${p.sh.arr}</td>
            <td class="num">${U.money(p.amt, g.cur, { noCur: true })}</td><td class="num">${U.money(p.closed, g.cur, { noCur: true })}</td><td class="num strong">${U.money(p.rest, g.cur, { noCur: true })}</td>
            <td class="two-line nowrap">${d[0]}${d[1] ? `<div>${U.badge(d[1], d[2])}</div>` : ""}</td>
            <td>${App.can(st.role, "pay-supplier") ? U.btn("Оплатить", { size: "sm", href: "#/pay-supplier" }) : ""}</td></tr>`;
        });
        return r;
      }).join("");
      const totalsByCur = {};
      groups.forEach((g) => { const t = (totalsByCur[g.cur] = totalsByCur[g.cur] || { debt: 0, adv: 0 }); t.debt += g.debt; t.adv += g.adv; });
      const drafts = groups.flatMap((g) => g.drafts.map((d) => ({ ...d, cur: g.cur, sup: g.sup })));
      return `
        ${U.pageHead({ title: "Долги и авансы поставщикам", note: "improved", sub: "Долг — по каждой проведённой поставке. Оплата закрывает самую раннюю, остаток оплаты — аванс. Валюты не складываются.", actions: App.can(st.role, "pay-supplier") ? U.btn("Оплата поставщику", { kind: "primary", icon: "wallet", href: "#/pay-supplier" }) : "" })}
        <div class="grid g4">
          ${Object.entries(totalsByCur).map(([cur, t]) => U.kpi({ label: `Мы должны, ${cur}`, icon: "wallet", value: U.money(t.debt, cur, { noCur: true }), unit: cur, sub: t.adv ? `аванс ${U.money(t.adv, cur)}` : "авансов нет" })).join("")}
          ${U.kpi({ label: "Ближайший срок", icon: "clock", value: "03.12", sub: "ТОО «Степной Колос», 3 631 840,00 RUB" })}
          ${U.kpi({ label: "Просрочено", icon: "alert", value: "20 964,80", unit: "USD", sub: "ТОО «Нива-Есиль», с 12.11" })}
        </div>
        <div class="main-side mt">
          <div class="card"><div class="table-wrap"><table class="table">
            <thead><tr><th>Позиция</th><th>Принята</th><th class="num">Сумма</th><th class="num">Закрыто оплатами</th><th class="num">Остаток долга</th><th>Срок оплаты</th><th></th></tr></thead>
            <tbody>${rows}</tbody>
          </table></div>
          <div class="card-foot small muted">Срок оплаты считается из условий договора («10 банковских дней после прибытия»). Сейчас в системе условия — просто текст; расчёт срока — новое.</div></div>
          <div class="card"><div class="card-head"><h3>Будущий долг</h3><span class="sub">черновики поставок</span></div>
            <div class="table-wrap"><table class="table table-dense"><tbody>${drafts.map((d) => `<tr><td><a href="#/shipment/${d.sh.no}">№${d.sh.no}</a><div class="xs muted">${U.esc(d.sup.name)}</div></td><td>${App.shipStatus(d.sh)}</td><td class="num">${U.money(d.amt, d.cur)}</td></tr>`).join("")}</tbody></table></div>
            <div class="card-body small muted">Станет долгом, когда приёмщик проведёт поставку. Аванс ООО «Алтай Нива» закроет часть №48 сам.</div></div>
        </div>`;
    },
  };

  /* ---------- Supplier payment ---------- */
  App.screens["pay-supplier"] = {
    title: "Оплата поставщику",
    render() {
      const f = U.specFigures(U.spec("sp3"));
      const acc = DB.accounts.find((a) => a.name === "Мбанк RUB");
      const amt = f.debt;
      return `
        ${U.pageHead({ title: "Оплата поставщику", note: "improved", sub: "Деньги списываются со счёта сразу. Оплата закрывает поставки этого поставщика в той же валюте; что останется — аванс." })}
        <div class="cmdbar">
          ${U.btn("Провести и закрыть", { kind: "primary", icon: "check", attrs: `data-toast="Прототип: оплата проведена, долг по поставке №46 закрыт."` })}
          ${U.btn("Записать")}${U.btn("Отмена", { kind: "ghost", href: "#/supplier-debts" })}
        </div>
        <div class="main-side">
          <div class="stack">
            <div class="card"><div class="card-body"><div class="form-grid">
              ${U.field("Поставщик", U.select(DB.suppliers.map((s) => [s.id, s.name]), "s1"), { req: true, span: 2 })}
              ${U.field("Дата", U.input("28.11.2026"), { req: true })}
              ${U.field("Номер платёжки", U.input("SWIFT 2811-0412"))}
              ${U.field("Со счёта", U.select(DB.accounts.filter((a) => a.kind === "Банк").map((a) => [a.name, `${a.name} — ${U.money(a.balance, a.cur)}`]), acc.name), { req: true, span: 2 })}
              ${U.field("Сумма", U.withAddon(U.input(U.fmt(amt, 2), { num: true, attrs: 'id="ps-amount"' }), "RUB"), { req: true, hint: "в валюте счёта" })}
              ${U.field("Комментарий", U.input("Оплата за пшеницу по спец. №3"))}
            </div></div></div>
            <div class="card"><div class="card-head"><h3>Зачесть в долг</h3><div class="seg"><button class="on" data-seg="auto">С самой ранней</button><button data-seg="manual">Выбрать вручную</button></div></div>
              <div class="table-wrap"><table class="table">
                <thead><tr><th>Открытая позиция</th><th>Принята</th><th class="num">Остаток долга</th><th class="num">Зачесть</th><th class="num">Останется</th></tr></thead>
                <tbody><tr><td><a href="#/shipment/46">Поставка №46</a> · ${U.specLabel(f.spec)}</td><td>19.11.2026</td><td class="num">${U.money(f.debt, "RUB")}</td><td class="num" style="width:180px">${U.input(U.fmt(amt, 2), { num: true, readonly: true, attrs: 'id="ps-alloc"' })}</td><td class="num strong" id="ps-rest">0,00</td></tr></tbody>
                <tfoot><tr><td colspan="3">Станет авансом</td><td class="num" id="ps-adv">0,00 RUB</td><td></td></tr></tfoot>
              </table></div>
              <div class="card-body small muted">Предлагаются только позиции в валюте счёта. Поставка №47 ещё черновик — в долге её нет.</div>
            </div>
          </div>
          <div class="card"><div class="card-head"><h3>После проведения</h3></div>
            <ul class="tasks">
              ${App.task("accent", `Мбанк RUB: ${U.money(acc.balance, "RUB")} → <span id="ps-acc">${U.money(acc.balance - amt, "RUB")}</span>`, "списание сразу")}
              ${App.task("ok", `Долг ТОО «Степной Колос»: ${U.money(f.debt, "RUB")} → <span id="ps-debt">0,00 RUB</span>`, "по поставке №46")}
              ${App.task("", `Спецификация №3: оплачено ${U.money(f.paidTotal + amt, "RUB")}`, `из ${U.money(f.postedAmt, "RUB")} принятого`)}
              ${App.task("warn", "После проведения поставки №47 появится новый долг 7 112 460,00 RUB", "срок — 10 банковских дней после прибытия")}
            </ul>
          </div>
        </div>`;
    },
    mount(root) {
      const f = U.specFigures(U.spec("sp3"));
      const acc = DB.accounts.find((a) => a.name === "Мбанк RUB");
      const parse = (v) => parseFloat(String(v).replace(/[\s ]/g, "").replace(",", ".")) || 0;
      root.querySelector("#ps-amount").addEventListener("input", (e) => {
        const a = parse(e.target.value);
        const alloc = Math.min(a, f.debt);
        root.querySelector("#ps-alloc").value = U.fmt(alloc, 2);
        root.querySelector("#ps-rest").textContent = U.fmt(f.debt - alloc, 2);
        root.querySelector("#ps-adv").textContent = U.money(Math.max(0, a - f.debt), "RUB");
        root.querySelector("#ps-acc").textContent = U.money(acc.balance - a, "RUB");
        root.querySelector("#ps-debt").textContent = U.money(f.debt - alloc, "RUB");
      });
    },
  };
})();
