/* Wheat purchasing: свод, specification card, new specification, shipments, shipment (приёмка вагонов). */
(function () {
  const App = window.App, DB = window.DB, U = window.U;

  /* A screen that already exists in the current system and is not redrawn here. */
  App.placeholder = function (id, title, url, what) {
    App.screens[id] = {
      title,
      render() {
        return `${U.pageHead({ title, note: "exists" })}
          <div class="card" style="max-width:760px"><div class="card-body stack">
            ${U.alert("info", `Этот экран уже есть в текущей системе (адрес <b>${url}</b>). В прототипе он не перерисован: новый общий стиль применится к нему без изменения логики.`)}
            <div><div class="strong" style="margin-bottom:6px">Что на нём сейчас</div><ul style="margin:0;padding-left:18px">${what.map((w) => `<li>${w}</li>`).join("")}</ul></div>
          </div></div>`;
      },
    };
  };

  const shipStatus = function (s) {
    if (s.status === "POSTED") return U.badge("Принята", "ok");
    if (s.arr) return U.badge("Ждёт проведения", "warn");
    return U.badge(`В пути · ${s.eta ? s.eta.slice(0, 5) : "—"}`, "");
  };
  App.shipStatus = shipStatus;

  const labSummary = function (shipNo) {
    const rows = DB.wagonLab.filter((w) => w.ship === shipNo);
    const ship = U.ship(shipNo);
    if (!rows.length) return ship.status === "POSTED" ? U.badge(`${ship.wagons} из ${ship.wagons} в норме`, "ok") : `<span class="muted">—</span>`;
    const st = rows.map(U.labStatus);
    const bad = st.filter((s) => s.kind === "bad").length;
    const done = rows.filter((r) => r.lab).length;
    if (bad) return U.badge(`${bad} ниже нормы`, "bad");
    if (done < rows.length) return U.badge(`${done} из ${rows.length} сделано`, "warn");
    return U.badge(`${done} из ${rows.length} в норме`, "ok");
  };
  App.labSummary = labSummary;

  /* ---------- СВОД ---------- */
  App.screens.svod = {
    title: "Свод закупок пшеницы",
    render(param, st) {
      const figs = DB.specs.map(U.specFigures);
      const curs = [...new Set(figs.map((f) => f.cur))];
      const totals = curs.map((cur) => {
        const fs = figs.filter((f) => f.cur === cur);
        return { cur, plan: U.sum(fs, (f) => f.spec.planKg * f.spec.price), acc: U.sum(fs, (f) => f.postedAmt), paid: U.sum(fs, (f) => f.paidTotal), debt: U.sum(fs, (f) => f.debt), adv: U.sum(fs, (f) => f.advance), kg: U.sum(fs, (f) => f.postedKg) };
      });
      let rows = "";
      DB.contracts.forEach((c) => {
        const sup = U.supplier(c.supplier);
        const cf = figs.filter((f) => f.contract.id === c.id);
        const specT = U.sum(cf, (f) => f.spec.planKg) / 1000;
        rows += `<tr class="group"><td colspan="10">${U.esc(sup.name)} <span class="muted">· ${sup.country}</span> &nbsp;·&nbsp; <a href="#/contracts">договор ${c.no}</a> от ${c.date} &nbsp;·&nbsp; ${c.cur} &nbsp;·&nbsp; ${U.tag(DB.terms[c.term].name, "accent")} &nbsp;<span class="muted small">объём ${U.fmt(c.volumeT)} т, по спецификациям ${U.fmt(specT)} т</span></td></tr>`;
        cf.forEach((f) => {
          const s = f.spec;
          const open = s.id === "sp3";
          const pctTotal = f.pct + f.pctDraft;
          const prelim = f.debt > 0;
          rows += `<tr class="clickable" data-href="#/spec/${s.id}">
            <td class="nowrap"><div class="row" style="flex-wrap:nowrap;gap:4px"><button class="btn btn-ghost btn-sm icon-btn" data-toggle="${s.id}" title="Показать поставки">${U.icon(open ? "chevronD" : "chevronR", "i-sm")}</button><div class="two-line"><a class="strong" href="#/spec/${s.id}">№${s.no}</a> · ${DB.wheat[s.product].short}<div class="muted">от ${s.date}</div></div></div></td>
            <td class="num">${U.fmt(s.price, s.price < 1 ? 3 : 2)} ${f.cur}</td>
            <td class="num nowrap">${U.fmt(f.postedKg / 1000, 1)} <span class="muted small">из ${U.fmt(s.planKg / 1000, 0)}</span>${f.draftKg ? `<div class="muted xs">+ ${U.fmt(f.draftKg / 1000, 1)} черн.</div>` : ""}</td>
            <td style="min-width:120px">${U.progress(f.pct, f.pctDraft)}<div class="progress-label"><span>${U.pct(f.pct)}</span>${f.draftKg ? `<span>с черн. ${U.pct(pctTotal)}</span>` : ""}</div></td>
            <td class="num">${U.money(f.postedAmt, f.cur, { noCur: true })}</td>
            <td class="num">${U.money(f.allocated, f.cur, { noCur: true })}</td>
            <td class="num strong ${f.debt ? "" : "muted"}">${f.debt ? U.money(f.debt, f.cur, { noCur: true }) : "0"}${f.advance ? `<div class="xs" style="color:var(--accent-ink)">аванс ${U.money(f.advance, f.cur, { noCur: true })}</div>` : ""}</td>
            <td class="num" data-tip="Пшеница по курсу оплат + боковые расходы, делённые на принятый вес">${f.perKg ? (prelim ? "≈ " : "") + U.fmt(f.perKg, 2) : "—"}</td>
            <td>${s.status === "COMPLETED" ? U.badge("Выполнено", "ok") : U.badge("В работе", "accent")}</td>
            <td>${App.labSummaryForSpec(s.id)}</td>
          </tr>`;
          f.ships.slice().sort((a, b) => b.no - a.no).forEach((sh) => {
            rows += `<tr class="sub ${open ? "" : "hidden"}" data-parent="${s.id}">
              <td class="nowrap" style="padding-left:46px"><a href="#/shipment/${sh.no}">Поставка №${sh.no}</a></td>
              <td class="nowrap">${sh.from} → ${sh.to}</td>
              <td class="num nowrap">${U.fmt(sh.kg / 1000, 2)} <span class="muted small">${sh.wagons} ваг.</span></td>
              <td class="nowrap">${sh.dep.slice(0, 5)} → ${sh.arr ? sh.arr.slice(0, 5) : "…"}</td>
              <td class="num">${sh.status === "POSTED" ? U.money(sh.kg * s.price, f.cur, { noCur: true }) : `<span class="muted">${U.money(sh.kg * s.price, f.cur, { noCur: true })}</span>`}</td>
              <td colspan="3" class="xs muted">${sh.status === "POSTED" ? "в долге" : "черновик — в долг не входит"} · расходы ${U.money(U.expensesKgs(U.shipExpenses(sh.no)))}</td>
              <td>${shipStatus(sh)}</td>
              <td>${labSummary(sh.no)}</td>
            </tr>`;
          });
        });
      });

      return `
        ${U.pageHead({
          title: "Свод закупок пшеницы",
          note: "improved",
          sub: "Принято, сумма и долг — только по проведённым поставкам. Черновик показан штриховкой и в долг не входит. Валюты не складываются.",
          actions: `${App.can(st.role, "spec-new") ? U.btn("Спецификация", { kind: "primary", icon: "plus", href: "#/spec-new" }) : ""}${U.btn("Excel", { icon: "download" })}${U.btn("Печать", { icon: "print" })}`,
        })}
        <div class="grid g2">
          ${totals.map((t) => `<div class="card kpi"><div class="kpi-label">${U.icon("calc", "i-sm")}Итого в ${t.cur}</div>
            <div class="facts" style="margin-top:4px">
              ${U.fact("План", U.money(t.plan, t.cur))}${U.fact("Принято", U.money(t.acc, t.cur))}${U.fact("Оплачено", U.money(t.paid, t.cur))}
              ${U.fact("Долг", `<span style="color:${t.debt ? "var(--text)" : "var(--text-3)"}">${U.money(t.debt, t.cur)}</span>`)}${t.adv ? U.fact("Аванс", U.money(t.adv, t.cur)) : ""}
            </div></div>`).join("")}
        </div>
        <div class="card mt">
          <div class="list-toolbar">
            <div class="input-group" style="width:240px"><input class="input" placeholder="Поиск: договор, вагон, станция"><span class="addon">${U.icon("search", "i-sm")}</span></div>
            ${U.select(["Все поставщики", ...DB.suppliers.map((s) => s.name)], "Все поставщики", 'style="width:200px"')}
            <div class="row chip-group"><span class="chip-filter on" data-value="all">Все</span><span class="chip-filter" data-value="work">В работе <span class="count">3</span></span><span class="chip-filter" data-value="done">Выполнено <span class="count">2</span></span></div>
            <span class="spacer" style="flex:1"></span>
            <span class="small muted">Период: 2026 г. · дата спецификации</span>
          </div>
          <div class="table-wrap"><table class="table">
            <thead><tr><th>Спецификация</th><th class="num">Цена за кг</th><th class="num">Принято из плана, т</th><th>Выполнение</th><th class="num">Сумма принятого</th><th class="num">Оплачено</th><th class="num">Долг</th><th class="num" title="Себестоимость 1 кг в сомах: пшеница по курсу оплат + боковые">Сом/кг</th><th>Состояние</th><th>Качество</th></tr></thead>
            <tbody>${rows}</tbody>
          </table></div>
          <div class="card-foot small muted">«Сом/кг» — пшеница по среднему курсу оплат спецификации плюс боковые расходы (разгрузка, ЖД тариф, таможня). «≈» — часть ещё не оплачена, курс взят по последней покупке валюты.</div>
        </div>`;
    },
    mount(root) {
      root.querySelectorAll("[data-toggle]").forEach((b) => b.addEventListener("click", (e) => {
        e.stopPropagation();
        const id = b.dataset.toggle;
        const rows = root.querySelectorAll(`[data-parent="${id}"]`);
        const open = rows[0] && rows[0].classList.contains("hidden");
        rows.forEach((r) => r.classList.toggle("hidden", !open));
        b.innerHTML = U.icon(open ? "chevronD" : "chevronR", "i-sm");
      }));
    },
  };

  App.labSummaryForSpec = function (specId) {
    const ships = DB.shipments.filter((s) => s.spec === specId);
    const rows = DB.wagonLab.filter((w) => ships.some((s) => s.no === w.ship));
    const bad = rows.filter((r) => U.labStatus(r).kind === "bad").length;
    const waiting = rows.filter((r) => !r.lab).length;
    if (bad) return U.badge(`${bad} ниже нормы`, "bad");
    if (waiting) return U.badge(`${waiting} ждут`, "warn");
    if (ships.some((s) => s.status === "POSTED")) return U.badge("В норме", "ok");
    return `<span class="muted">—</span>`;
  };

  /* ---------- Specification card ---------- */
  App.screens.spec = {
    title: "Спецификация",
    crumb: (id) => { const s = U.spec(id || "sp3"); return s ? `Спецификация №${s.no} · ${U.contract(s.contract).no}` : "Спецификация"; },
    render(id, st) {
      const s = U.spec(id || "sp3") || U.spec("sp3");
      const f = U.specFigures(s);
      const cur = f.cur;
      const tolLo = s.planKg * (1 - s.tol / 100), tolHi = s.planKg * (1 + s.tol / 100);
      const lastRate = cur === "USD" ? 87.45 : 1.135;
      const ships = f.ships.slice().sort((a, b) => a.no - b.no);
      const allExp = DB.shipmentExpenses.filter((e) => ships.some((sh) => sh.no === e.ship));
      const shipRows = ships.map((sh) => `<tr class="clickable" data-href="#/shipment/${sh.no}">
          <td>${U.state(sh.status === "POSTED" ? "posted" : "draft")}</td>
          <td><a href="#/shipment/${sh.no}">№${sh.no}</a></td>
          <td class="nowrap">${sh.from} → ${sh.to}</td><td class="nowrap">${sh.dep.slice(0, 5)} → ${sh.arr ? sh.arr.slice(0, 5) : "в пути"}</td>
          <td class="num">${sh.wagons}</td><td class="num">${U.fmt(sh.kg)}</td>
          <td class="num">${U.money(sh.kg * s.price, cur, { noCur: true })}</td>
          <td>${labSummary(sh.no)}</td><td>${shipStatus(sh)}</td></tr>`).join("");
      const payRows = f.payments.map((p) => `<tr><td>${p.date}</td><td><a href="#/pay-supplier">${p.doc}</a></td><td>${p.account}</td><td class="num">${U.money(p.amount, cur)}</td><td>${p.note || (f.posted.length ? "поставки " + f.posted.map((x) => "№" + x.no).join(", ") : "аванс")}</td></tr>`).join("");
      const expRows = allExp.map((e) => `<tr><td>№${e.ship}</td><td>${e.item}</td><td>${e.paidFrom}</td><td class="muted small">${e.doc || ""}</td><td class="num">${U.money(e.amount, e.cur)}</td></tr>`).join("");
      const lab46 = DB.wagonLab.filter((w) => ships.some((sh) => sh.no === w.ship) && w.lab);
      const avg = (k) => (lab46.length ? U.sum(lab46, (w) => w.lab[k]) / lab46.length : null);

      return `
        ${U.pageHead({
          title: `Спецификация №${s.no} к договору ${f.contract.no}`,
          chips: s.status === "COMPLETED" ? U.badge("Выполнено", "ok") : U.badge("В работе", "accent"),
          note: "improved",
          sub: `${f.supplier.name} · от ${s.date} · ${DB.wheat[s.product].name} · ${U.fmt(s.price, s.price < 1 ? 3 : 2)} ${cur} за кг · ${f.term.full}`,
        })}
        <div class="cmdbar">
          ${App.can(st.role, "shipment") ? U.btn("Поставка", { kind: "primary", icon: "plus", href: "#/shipment/new" }) : ""}
          ${App.can(st.role, "pay-supplier") ? U.btn("Оплатить поставщику", { icon: "wallet", href: "#/pay-supplier" }) : ""}
          ${U.btn("Отметить «Выполнено»", { icon: "check", attrs: `data-toast="Прототип: спецификация станет «Выполнено». Новые поставки по ней будут закрыты, склад и долг не изменятся."` })}
          ${U.btn("Изменить", { icon: "pencil" })}
          ${U.btn("Печать", { icon: "print" })}
          <span class="spacer"></span><span class="small muted">Создала Садыкова А. 27.10.2026</span>
        </div>
        <div class="card"><div class="card-body">
          <div class="facts">
            ${U.fact("План", `${U.t(s.planKg, 0)} <span class="muted small">допуск ±${s.tol}%: ${U.fmt(tolLo / 1000)}–${U.fmt(tolHi / 1000)} т</span>`)}
            ${U.fact("Принято (проведено)", U.kg(f.postedKg))}
            ${U.fact("Прибыло, не проведено", f.draftKg ? U.kg(f.draftKg) : "—")}
            ${U.fact("Сумма принятого", U.money(f.postedAmt, cur))}
            ${U.fact("Оплачено и зачтено", U.money(f.allocated, cur))}
            ${U.fact(f.advance ? "Аванс" : "Долг поставщику", `<span style="font-size:18px">${U.money(f.advance || f.debt, cur)}</span>`)}
          </div>
          <div class="mt">${U.progress(f.pct, f.pctDraft)}<div class="progress-label"><span>Проведено ${U.pct(f.pct)}</span><span>с черновиком ${U.pct(f.pct + f.pctDraft)} — заштриховано</span></div></div>
        </div></div>

        <div class="main-side wide-side mt">
          <div class="stack">
            <div class="card"><div class="card-head"><h3>Поставки</h3><span class="sub">${ships.length} · ${U.kg(f.postedKg + f.draftKg)} по документам</span></div>
              <div class="table-wrap"><table class="table"><thead><tr><th class="col-state"></th><th>№</th><th>Маршрут</th><th>Отправлена → прибыла</th><th class="num">Ваг.</th><th class="num">Вес, кг</th><th class="num">Сумма, ${cur}</th><th>Качество</th><th>Статус</th></tr></thead><tbody>${shipRows}</tbody></table></div>
            </div>
            <div class="card"><div class="card-head"><h3>Оплаты</h3><span class="sub">в валюте договора</span></div>
              <div class="table-wrap"><table class="table"><thead><tr><th>Дата</th><th>Документ</th><th>Счёт</th><th class="num">Сумма</th><th>Куда зачтено</th></tr></thead><tbody>${payRows || `<tr><td colspan="5" class="muted center">Оплат нет</td></tr>`}</tbody>
              <tfoot><tr><td colspan="3">Итого оплачено</td><td class="num">${U.money(f.paidTotal, cur)}</td><td></td></tr></tfoot></table></div>
            </div>
            <div class="card"><div class="card-head"><h3>Расходы по поставкам (боковые)</h3><span class="sub">${f.term.ours}</span></div>
              <div class="table-wrap"><table class="table"><thead><tr><th>Поставка</th><th>Статья</th><th>Чем оплачено</th><th>Документ</th><th class="num">Сумма</th></tr></thead><tbody>${expRows}</tbody></table></div>
            </div>
          </div>
          <div class="stack">
            <div class="card"><div class="card-head"><h3>${U.icon("calc")} Калькуляция</h3>${U.note("new")}</div>
              <div class="card-body">
                <dl class="dl">
                  <dt>Пшеница принята</dt><dd class="num">${U.fmt(f.postedKg)} кг × ${U.fmt(s.price, 2)}</dd>
                  <dt>Сумма</dt><dd class="num">${U.money(f.postedAmt, cur)}</dd>
                  <dt>Курс оплат</dt><dd class="num">${U.fmt(s.rate, 4)} сом за 1 ${cur}</dd>
                  <dt>Пшеница в сомах</dt><dd class="num">${U.money(f.wheatKgs, "KGS")}</dd>
                  <dt>Боковые расходы</dt><dd class="num">${U.money(f.expKgs, "KGS")}</dd>
                  <dt class="strong" style="color:var(--text)">Итого</dt><dd class="num strong">${U.money(f.totalKgs, "KGS")}</dd>
                </dl>
                <div class="kpi" style="padding:12px 0 0"><div class="kpi-label">Себестоимость 1 кг пшеницы</div><div class="kpi-value">${f.debt ? "≈ " : ""}${U.fmt(f.perKg, 2)}<span class="unit">сом/кг</span></div></div>
                ${f.debt ? U.alert("warn", `Предварительно: ${U.money(f.debt, cur)} ещё не оплачены. Для них взят курс последней покупки ${cur} — ${U.fmt(lastRate, 4)}. После оплаты цифра уточнится.`) : ""}
              </div>
            </div>
            <div class="card"><div class="card-head"><h3>Качество по лаборатории</h3><a class="small" href="#/lab">Анализы →</a></div>
              <div class="card-body">
                ${lab46.length ? `<div class="facts">
                  ${U.fact("Клейковина, ср.", U.pct(avg("gluten")) + ` <span class="muted xs">норма ≥ 23</span>`)}
                  ${U.fact("Натура, ср.", U.fmt(avg("nature")) + " г/л")}
                  ${U.fact("Влажность, ср.", U.pct(avg("moist")))}
                  ${U.fact("Сорная примесь, ср.", U.pct(avg("weed")))}
                </div>` : `<p class="muted">Анализов нет.</p>`}
                <div class="mt-s">${App.labSummaryForSpec(s.id)} <span class="small muted">· вагоны принимаются по весу документов, анализ — для контроля качества</span></div>
              </div>
            </div>
            <div class="card"><div class="card-head"><h3>Условия поставки</h3></div><div class="card-body small">${U.tag(f.term.name, "accent")} ${f.term.full}.<div class="mt-s muted">${f.term.ours}. Оплата: ${f.contract.payTerms}.</div></div></div>
          </div>
        </div>`;
    },
  };

  /* ---------- New specification ---------- */
  App.screens["spec-new"] = {
    title: "Новая спецификация",
    render() {
      const c = DB.contracts[0];
      const used = U.sum(DB.specs.filter((s) => s.contract === c.id), (s) => s.planKg) / 1000;
      return `
        ${U.pageHead({ title: "Новая спецификация", note: "improved", sub: "Спецификация — это план закупки по договору. Склад и долг появятся только при проведении поставок." })}
        <div class="cmdbar">
          ${U.btn("Провести и закрыть", { kind: "primary", icon: "check", attrs: `data-toast="Прототип: спецификация PUR-… будет проведена и получит состояние «В работе»."` })}
          ${U.btn("Записать черновик")}
          ${U.btn("Отмена", { kind: "ghost", href: "#/svod" })}
        </div>
        <div class="main-side">
          <div class="stack">
            <div class="card"><div class="card-head"><h3>Договор</h3></div><div class="card-body">
              <div class="form-grid">
                ${U.field("Договор", U.select(DB.contracts.map((x) => [x.id, `${x.no} · ${U.supplier(x.supplier).name}`]), c.id, 'id="sn-contract"'), { req: true, span: 2 })}
                ${U.field("Поставщик", U.input(U.supplier(c.supplier).name, { readonly: true }))}
                ${U.field("Валюта", U.input(c.cur, { readonly: true }), { hint: "из договора" })}
              </div>
            </div></div>
            <div class="card"><div class="card-head"><h3>Спецификация</h3></div><div class="card-body">
              <div class="form-grid">
                ${U.field("Номер по бумаге", U.input("4"), { req: true, hint: "уникален внутри договора" })}
                ${U.field("Дата", U.input("28.11.2026"), { req: true })}
                ${U.field("Пшеница", U.select(["Пшеница 3 класс", "Пшеница 4 класс"], "Пшеница 3 класс"), { req: true, span: 2 })}
                ${U.field("Количество", U.withAddon(U.input("1 050", { num: true, attrs: 'id="sn-qty"' }), "т"), { req: true, hint: "= 1 050 000 кг" })}
                ${U.field("Цена за 1 кг", U.withAddon(U.input("20,60", { num: true, attrs: 'id="sn-price"' }), c.cur), { req: true })}
                ${U.field("Допуск", U.withAddon(U.input("2", { num: true }), "± %"), { hint: "справочно, не блокирует" })}
                ${U.field("Срок поставки до", U.input("31.01.2027"))}
                ${U.field("Условия поставки", U.select(Object.entries(DB.terms).map(([k, t]) => [k, t.full]), c.term), { span: 2, hint: "по умолчанию — как в договоре; можно изменить для этой спецификации" })}
                ${U.field("Станция назначения", U.select(["Ош", "Жалал-Абад"], "Ош"))}
                ${U.field("Склад", U.input("Склад сырья", { readonly: true }))}
                ${U.field("Комментарий", `<textarea class="textarea" placeholder="Например: урожай 2026, приёмка на ст. Ош"></textarea>`, { span: "all" })}
              </div>
            </div></div>
          </div>
          <div class="stack">
            <div class="card"><div class="card-head"><h3>Итог</h3></div><div class="card-body">
              <div class="kpi" style="padding:0"><div class="kpi-label">Сумма спецификации</div><div class="kpi-value" id="sn-sum">${U.money(1050000 * 20.6, c.cur)}</div><div class="kpi-sub">1 050 000 кг × 20,60 ${c.cur}</div></div>
              <div class="mt">${U.alert("info", "Склад и долг не меняются. Долг поставщику появится, когда приёмщик проведёт поставку.")}</div>
            </div></div>
            <div class="card"><div class="card-head"><h3>Объём договора ${c.no}</h3></div><div class="card-body">
              <dl class="dl"><dt>По договору</dt><dd>${U.fmt(c.volumeT)} т</dd><dt>Уже в спецификациях</dt><dd>${U.fmt(used)} т</dd><dt>С этой</dt><dd id="sn-after">${U.fmt(used + 1050)} т</dd></dl>
              <div class="mt-s" id="sn-warn">${U.alert("warn", `Сверх объёма договора на ${U.fmt(used + 1050 - c.volumeT)} т. Это справочно — спецификация всё равно проведётся.`)}</div>
            </div></div>
          </div>
        </div>`;
    },
    mount(root) {
      const c = DB.contracts[0];
      const used = U.sum(DB.specs.filter((s) => s.contract === c.id), (s) => s.planKg) / 1000;
      const num = (el) => parseFloat(String(el.value).replace(/\s/g, "").replace(",", ".")) || 0;
      const upd = () => {
        const q = num(root.querySelector("#sn-qty")), p = num(root.querySelector("#sn-price"));
        root.querySelector("#sn-sum").textContent = U.money(q * 1000 * p, c.cur);
        root.querySelector("#sn-after").textContent = U.fmt(used + q) + " т";
        const over = used + q - c.volumeT;
        root.querySelector("#sn-warn").innerHTML = over > 0 ? U.alert("warn", `Сверх объёма договора на ${U.fmt(over)} т. Это справочно — спецификация всё равно проведётся.`) : U.alert("ok", "В пределах объёма договора.", "check");
      };
      root.querySelectorAll("#sn-qty, #sn-price").forEach((i) => i.addEventListener("input", upd));
    },
  };

  App.placeholder("contracts", "Договоры закупки", "/contracts/", ["Список договоров с поставщиками: номер, дата, валюта, условия поставки, объём, лимит суммы, предоплата", "Карточка договора со списком его спецификаций", "Создание и правка договора"]);

  /* ---------- Shipments journal ---------- */
  App.screens.shipments = {
    title: "Поставки и вагоны",
    render(param, st) {
      const list = DB.shipments.slice().sort((a, b) => b.no - a.no);
      const cnt = (fn) => list.filter(fn).length;
      const rows = list.map((sh) => {
        const sp = U.spec(sh.spec), c = U.contract(sp.contract), sup = U.supplier(c.supplier);
        const exp = U.expensesKgs(U.shipExpenses(sh.no));
        return `<tr class="clickable" data-href="#/shipment/${sh.no}">
          <td>${U.state(sh.status === "POSTED" ? "posted" : "draft")}</td>
          <td><a class="strong" href="#/shipment/${sh.no}">№${sh.no}</a></td>
          <td class="two-line nowrap">${U.esc(sup.name)}<div class="muted">${c.no} · №${sp.no} · ${DB.wheat[sp.product].short} · ${DB.terms[c.term].name.toLowerCase()}</div></td>
          <td class="two-line nowrap">${sh.from} → ${sh.to}<div class="muted">${sh.dep.slice(0, 5)} → ${sh.arr ? sh.arr.slice(0, 5) : "в пути"}</div></td>
          <td class="num two-line">${U.fmt(sh.kg)}<div class="muted">${sh.wagons} ваг.</div></td>
          <td class="num">${U.money(sh.kg * sp.price, c.cur)}</td>
          <td class="num">${exp ? U.fmt(exp) : "—"}</td>
          <td>${labSummary(sh.no)}</td>
          <td>${shipStatus(sh)}</td></tr>`;
      }).join("");
      return `
        ${U.pageHead({
          title: "Поставки и вагоны",
          note: "improved",
          sub: "Поставка принимается по весу в документах. Проведение кладёт пшеницу на склад сырья и записывает долг поставщику.",
          actions: App.can(st.role, "shipment") ? U.btn("Поставка", { kind: "primary", icon: "plus", href: "#/shipment/new" }) : "",
        })}
        <div class="card">
          <div class="list-toolbar">
            <div class="row chip-group">
              <span class="chip-filter on">Все <span class="count">${list.length}</span></span>
              <span class="chip-filter">В пути <span class="count">${cnt((s) => s.status === "DRAFT" && !s.arr)}</span></span>
              <span class="chip-filter">Прибыли, не проведены <span class="count">${cnt((s) => s.status === "DRAFT" && s.arr)}</span></span>
              <span class="chip-filter">Приняты <span class="count">${cnt((s) => s.status === "POSTED")}</span></span>
            </div>
            <span style="flex:1"></span>
            <div class="input-group" style="width:230px"><input class="input" placeholder="Номер вагона или ГТД"><span class="addon">${U.icon("search", "i-sm")}</span></div>
            ${U.select(["Все поставщики", ...DB.suppliers.map((s) => s.name)], "Все поставщики", 'style="width:190px"')}
            ${U.select(["Ош и Жалал-Абад", "Ош", "Жалал-Абад"], "Ош и Жалал-Абад", 'style="width:160px"')}
          </div>
          <div class="table-wrap"><table class="table">
            <thead><tr><th class="col-state"></th><th>№</th><th>Поставщик · спецификация · условия</th><th>Маршрут · отправлена → прибыла</th><th class="num">Вес по док., кг</th><th class="num">Сумма</th><th class="num">Расходы, сом</th><th>Качество</th><th>Статус</th></tr></thead>
            <tbody>${rows}</tbody>
          </table></div>
          <div class="card-foot small muted">Расходы в сомах: разгрузка, ЖД тариф, таможня. Расходы в долларах пересчитаны по курсу ${U.fmt(DB.usdRate, 2)} только для показа.</div>
        </div>`;
    },
  };

  /* ---------- Shipment form: wagons, weights, side costs ---------- */
  App.screens.shipment = {
    title: "Поставка",
    crumb: (no) => (no && no !== "new" ? `Поставка №${no}` : "Новая поставка"),
    render(no, st) {
      const isNew = !no || no === "new";
      const sh = isNew ? null : U.ship(no) || U.ship(47);
      const sp = sh ? U.spec(sh.spec) : null;
      const f = sp ? U.specFigures(sp) : null;
      const wagons = sh ? DB.wagons[sh.no] || [] : [];
      const exp = sh ? U.shipExpenses(sh.no) : [];
      const posted = sh && sh.status === "POSTED";
      const lastRate = f && f.cur === "USD" ? 87.45 : 1.135;
      const wagonRows = (wagons.length ? wagons : [{ no: "", smgs: "", kg: "", passport: "" }]).map((w, i) => {
        const lab = DB.wagonLab.find((x) => x.wagon === w.no);
        const ls = lab ? U.labStatus(lab) : null;
        return `<tr>
          <td class="col-n">${i + 1}</td>
          <td>${U.input(w.no, { attrs: 'style="width:120px"', readonly: posted })}</td>
          <td>${U.input(w.smgs, { readonly: posted })}</td>
          <td>${U.input(w.kg ? U.fmt(w.kg) : "", { num: true, attrs: 'data-wkg style="width:120px"', readonly: posted })}</td>
          <td>${U.input(w.passport, { attrs: 'style="width:100px"', readonly: posted })}</td>
          <td>${ls ? `<a href="#/lab-wagon/${w.no}">${U.badge(ls.label, ls.kind)}</a>` : `<span class="muted">—</span>`}</td>
          <td>${posted ? "" : `<button class="btn btn-ghost btn-sm icon-btn" title="Удалить строку">${U.icon("x", "i-sm")}</button>`}</td></tr>`;
      }).join("");
      const expRows = exp.map((e) => `<tr><td>${e.item}</td><td class="num">${U.money(e.amount, e.cur, { noCur: true })}</td><td>${U.curLabel(e.cur)}</td><td>${e.paidFrom}</td><td class="small muted">${e.doc || ""}</td></tr>`).join("");
      const sumKg = U.sum(wagons, (w) => w.kg);
      const amount = sh ? sh.kg * sp.price : 0;
      const expKgs = U.expensesKgs(exp);

      const head = sh
        ? U.pageHead({
            title: `Поставка №${sh.no}`,
            chips: posted ? U.badge("Принята", "ok") : sh.arr ? U.badge("Черновик · прибыла", "warn") : U.badge("Черновик · в пути", ""),
            note: "improved",
            sub: `${f.supplier.name} · ${f.contract.no}, спецификация №${sp.no} · создала Садыкова А. 13.11, вагоны внёс Токтогулов Э. 26.11`,
          })
        : U.pageHead({ title: "Новая поставка", note: "improved", sub: "Черновик ничего не меняет на складе и в долге. Его можно сохранить, пока вагоны в пути." });

      return `
        ${head}
        <div class="cmdbar">
          ${posted ? U.btn("Отменить проведение", { kind: "danger", attrs: `data-toast="Прототип: поставка вернётся в черновик, приёмка удалится, склад и долг уменьшатся."` }) : U.btn("Провести и закрыть", { kind: "primary", icon: "check", attrs: `data-toast="Прототип: поставка будет проведена — пшеница на склад, долг поставщику, приёмка RCP создаётся автоматически."` })}
          ${posted ? "" : U.btn("Записать")}
          ${U.btn("Печать", { icon: "print" })}
          <span class="spacer"></span>
          ${posted || isNew ? "" : U.btn("Удалить черновик", { kind: "ghost" })}
        </div>
        <div class="main-side wide-side">
          <div class="stack">
            <div class="card"><div class="card-head"><h3>Основное</h3></div><div class="card-body">
              <div class="form-grid">
                ${U.field("Спецификация", U.select(isNew ? [["", "Выберите спецификацию в работе"], ...DB.specs.filter((x) => x.status === "IN_PROGRESS").map((x) => [x.id, `${U.specLabel(x)} · ${U.supplier(U.contract(x.contract).supplier).name}`])] : DB.specs.map((x) => [x.id, `${U.specLabel(x)} · ${U.supplier(U.contract(x.contract).supplier).name}`]), sp ? sp.id : ""), { req: true, span: 2 })}
                ${U.field("Станция отправления", U.input(sh ? sh.from : ""), { req: true })}
                ${U.field("Станция назначения", U.select(["Ош", "Жалал-Абад"], sh ? sh.to : "Ош"))}
                ${U.field("Дата отправления", U.input(sh ? sh.dep : ""))}
                ${U.field("Дата прибытия (приёмки)", U.input(sh ? sh.arr : "", { placeholder: "нужна для проведения" }), { req: true, hint: sh && !sh.arr ? "пока в пути — можно оставить пустой" : "" })}
                ${U.field("Номер декларации (ГТД)", U.input(sh ? sh.gtd || "" : ""))}
                ${U.field("Склад", U.input("Склад сырья", { readonly: true }))}
                ${U.field("Вагонов по документам", U.input(sh ? sh.wagons : "", { num: true, attrs: 'id="sh-wagons"' }), { req: true })}
                ${U.field("Вес нетто по документам", U.withAddon(U.input(sh ? U.fmt(sh.kg) : "", { num: true, attrs: 'id="sh-kg"' }), "кг"), { req: true })}
              </div>
              ${f ? `<div class="facts mt" style="padding-top:12px;border-top:1px solid var(--border)">
                ${U.fact("Поставщик", f.supplier.name)}${U.fact("Пшеница", DB.wheat[sp.product].name)}
                ${U.fact("Цена", `${U.fmt(sp.price, sp.price < 1 ? 3 : 2)} ${f.cur} за кг`)}${U.fact("Условия поставки", U.tag(f.term.name, "accent"))}
              </div>` : ""}
            </div></div>

            <div class="card"><div class="card-head"><h3>Вагоны</h3><div class="row">${posted ? "" : U.btn("Вставить список из Excel", { size: "sm", icon: "doc" }) + U.btn("Вагон", { size: "sm", icon: "plus" })}</div></div>
              <div class="table-wrap"><table class="table table-dense">
                <thead><tr><th class="col-n">N</th><th>Номер вагона</th><th>Накладная СМГС</th><th class="num">Вес по документам, кг</th><th>Паспорт качества</th><th>Лаборатория</th><th></th></tr></thead>
                <tbody>${wagonRows}</tbody>
                <tfoot><tr><td></td><td>Итого ${wagons.length} ваг.</td><td></td><td class="num" id="sh-sum">${U.fmt(sumKg)}</td><td colspan="3"></td></tr></tfoot>
              </table></div>
              <div class="card-body" id="sh-check" style="padding-top:10px">${sh ? (sumKg === sh.kg && wagons.length === sh.wagons ? U.alert("ok", `Сверено: ${wagons.length} вагонов и ${U.kg(sumKg)} совпадают с документами.`, "check") : U.alert("warn", "Число вагонов или вес не совпадают с заголовком.")) : U.alert("info", "Вагоны можно внести сразу или позже. Для проведения их число и вес должны совпасть с заголовком.")}</div>
            </div>

            <div class="card"><div class="card-head"><h3>Расходы по поставке</h3>${posted ? "" : U.btn("Расход", { size: "sm", icon: "plus" })}</div>
              <div class="table-wrap"><table class="table table-dense">
                <thead><tr><th>Статья</th><th class="num">Сумма</th><th>Валюта</th><th>Чем оплачено</th><th>Документ</th></tr></thead>
                <tbody>${expRows || `<tr><td colspan="5" class="muted center">Расходов пока нет</td></tr>`}</tbody>
              </table></div>
              <div class="card-foot small muted">${f ? `Условия «${f.term.name}»: ${f.term.ours.toLowerCase()}.` : "Расходы зависят от условий поставки спецификации."} Расход из подотчёта приёмщика закрывает его подотчёт.</div>
            </div>
          </div>

          <div class="stack">
            ${sh ? `<div class="card"><div class="card-head"><h3>${posted ? "Что записано при проведении" : "Что произойдёт при проведении"}</h3></div>
              <ul class="tasks">
                ${App.task("ok", `Склад сырья: + ${U.kg(sh.kg)}`, DB.wheat[sp.product].name)}
                ${App.task("accent", `Долг ${f.supplier.name}: + ${U.money(amount, f.cur)}`, `${U.fmt(sh.kg)} кг × ${U.fmt(sp.price, 2)} ${f.cur}`)}
                ${App.task("", "Приёмка RCP создастся автоматически", "отдельно её вносить не нужно")}
                ${App.task("", `Спецификация №${sp.no}: принято ${U.kg(f.postedKg + (posted ? 0 : sh.kg))}`, `${U.pct(((f.postedKg + (posted ? 0 : sh.kg)) / sp.planKg) * 100)} от плана`)}
              </ul></div>
            <div class="card"><div class="card-head"><h3>${U.icon("calc")} Калькуляция поставки</h3>${U.note("new")}</div><div class="card-body">
              <dl class="dl">
                <dt>Пшеница</dt><dd class="num">${U.money(amount, f.cur)}</dd>
                <dt>Курс</dt><dd class="num">${U.fmt(lastRate, 4)} <span class="muted small">посл. покупка ${f.cur}</span></dd>
                <dt>В сомах</dt><dd class="num">${U.money(amount * lastRate, "KGS")}</dd>
                <dt>Боковые</dt><dd class="num">${U.money(expKgs, "KGS")}</dd>
                <dt class="strong" style="color:var(--text)">Итого</dt><dd class="num strong">${U.money(amount * lastRate + expKgs, "KGS")}</dd>
              </dl>
              <div class="kpi" style="padding:10px 0 0"><div class="kpi-label">1 кг пшеницы</div><div class="kpi-value">≈ ${U.fmt((amount * lastRate + expKgs) / sh.kg, 2)}<span class="unit">сом/кг</span></div><div class="kpi-sub">уточнится после оплаты поставщику</div></div>
            </div></div>
            <div class="card"><div class="card-head"><h3>Лаборатория</h3><a class="small" href="#/lab">Анализы →</a></div><div class="card-body">${labSummary(sh.no)}<p class="small muted mt-s">Вагоны принимаются по весу документов. Анализ не блокирует проведение — он показывает качество для оператора и директора.</p></div></div>`
            : `<div class="card"><div class="card-body">${U.alert("info", "Выберите спецификацию — подставятся поставщик, цена, валюта и условия поставки.")}</div></div>`}
          </div>
        </div>`;
    },
    mount(root, no) {
      const sh = U.ship(no);
      if (!sh) return;
      const parse = (v) => parseFloat(String(v).replace(/[\s ]/g, "").replace(",", ".")) || 0;
      const upd = () => {
        const inputs = [...root.querySelectorAll("[data-wkg]")];
        const sum = U.sum(inputs, (i) => parse(i.value));
        const count = inputs.filter((i) => parse(i.value) > 0).length;
        const headKg = parse(root.querySelector("#sh-kg").value);
        const headW = parse(root.querySelector("#sh-wagons").value);
        root.querySelector("#sh-sum").textContent = U.fmt(sum);
        root.querySelector("#sh-check").innerHTML = sum === headKg && count === headW
          ? U.alert("ok", `Сверено: ${count} вагонов и ${U.kg(sum)} совпадают с документами.`, "check")
          : U.alert("warn", `Не совпадает: в строках ${count} ваг. и ${U.kg(sum)}, в заголовке ${headW} ваг. и ${U.kg(headKg)}. Провести нельзя, записать черновик можно.`);
      };
      root.querySelectorAll("[data-wkg], #sh-kg, #sh-wagons").forEach((i) => i.addEventListener("input", upd));
    },
  };
})();
