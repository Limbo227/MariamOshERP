/* Sales (кассир): new sale with debt check, journal, waybill (накладная), customers and debts, prices. */
(function () {
  const App = window.App, DB = window.DB, U = window.U;

  const daysAgo = (d) => {
    const [dd, mm, yy] = d.split(".").map(Number);
    const [td, tm, ty] = DB.today.split(".").map(Number);
    return Math.round((Date.UTC(ty, tm - 1, td) - Date.UTC(yy, mm - 1, dd)) / 86400000);
  };
  const custState = (c) => {
    if (c.retail) return U.badge("Розница", "");
    if (c.limit && c.debt > c.limit) return U.badge("Выше ориентира", "bad");
    if (c.debt && daysAgo(c.lastPay) > 14) return U.badge(`Не платил ${daysAgo(c.lastPay)} дн.`, "warn");
    if (c.limit && c.debt / c.limit >= 0.85) return U.badge("Близко к ориентиру", "warn");
    return c.debt ? U.badge("В пределах", "ok") : U.badge("Долга нет", "ok");
  };
  const payState = (s, t) => (s.payNow >= t.total ? U.badge("Оплачено", "ok") : s.payNow > 0 ? U.badge("Частично", "warn") : U.badge("В долг", "accent"));
  const linesShort = (t) => t.lines.map((l) => `${l.bulk ? l.p.name : l.p.brand + " " + l.p.kg} ×${U.fmt(l.qty)}${l.bulk ? " кг" : ""}`).join(", ");

  /* Russian amount in words (integer part), for the waybill. */
  U.words = function (n) {
    const u = ["", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"];
    const uf = ["", "одна", "две", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"];
    const teen = ["десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать", "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать"];
    const tens = ["", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто"];
    const hund = ["", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот"];
    const form = (x, f) => { const a = x % 100, b = x % 10; if (a > 10 && a < 20) return f[2]; if (b === 1) return f[0]; if (b >= 2 && b <= 4) return f[1]; return f[2]; };
    const tri = (x, fem) => { const w = []; w.push(hund[Math.floor(x / 100)]); const r = x % 100; if (r >= 10 && r < 20) w.push(teen[r - 10]); else { w.push(tens[Math.floor(r / 10)]); w.push((fem ? uf : u)[r % 10]); } return w.filter(Boolean).join(" "); };
    if (n === 0) return "ноль";
    const mil = Math.floor(n / 1e6), th = Math.floor((n % 1e6) / 1000), rest = n % 1000;
    const out = [];
    if (mil) out.push(tri(mil) + " " + form(mil, ["миллион", "миллиона", "миллионов"]));
    if (th) out.push(tri(th, true) + " " + form(th, ["тысяча", "тысячи", "тысяч"]));
    if (rest) out.push(tri(rest));
    const s = out.join(" ");
    return s.charAt(0).toUpperCase() + s.slice(1);
  };

  /* ---------- New sale ---------- */
  App.screens["sale-new"] = {
    title: "Новая продажа",
    render(param, st) {
      const d = DB.draftSale;
      const c = U.customer(d.customer);
      const canPrice = st.role === "director" || st.role === "admin";
      const allProducts = [...DB.products.map((p) => [p.id, `${p.brand} ${p.grade} ${p.kg} кг`]), ...DB.byproducts.map((p) => [p.id, `${p.name} (на кг)`])];
      const lineRow = ([pid, qty, price], i) => {
        const p = U.product(pid);
        const bulk = U.isBulk(pid);
        return `<tr data-line>
          <td class="col-n">${i + 1}</td>
          <td style="min-width:200px">${U.select(allProducts, pid, "data-prod")}</td>
          <td class="num small muted">${bulk ? U.kg(p.stockKg) : U.fmt(p.stock) + " меш."}</td>
          <td style="width:130px">${U.withAddon(U.input(U.fmt(qty), { num: true, attrs: "data-qty" }), bulk ? "кг" : "меш.")}</td>
          <td style="width:140px">${U.withAddon(U.input(U.fmt(price, bulk ? 2 : 0), { num: true, attrs: "data-price", readonly: !canPrice }), "сом")}</td>
          <td class="num strong" data-amount></td>
          <td><button class="btn btn-ghost btn-sm icon-btn" title="Удалить">${U.icon("x", "i-sm")}</button></td></tr>`;
      };
      return `
        ${U.pageHead({ title: `Продажа ${d.no}`, chips: U.badge("Новая", ""), note: "new", sub: `Кассир Осмонов Д. · ${DB.today}, 13:35 · отгрузка со склада готовой продукции` })}
        <div class="cmdbar">
          ${U.btn("Провести и напечатать накладную", { kind: "primary", icon: "print", attrs: `data-toast="Прототип: продажа проведена, мешки списаны со склада, оплата — в кассу, остаток — в долг покупателя. Откроется накладная."` })}
          ${U.btn("Записать")}
          ${U.btn("Отмена", { kind: "ghost", href: "#/sales" })}
        </div>
        <div class="main-side wide-side">
          <div class="stack">
            <div class="card"><div class="card-body">
              <div class="form-grid">
                ${U.field("Покупатель", U.select(DB.customers.map((x) => [x.id, x.name]), c.id, 'id="sn-cust"'), { req: true, span: 2 })}
                ${U.field("Телефон", U.input(c.phone, { readonly: true, attrs: 'id="sn-phone"' }))}
                ${U.field("Где торгует", U.input(c.place, { readonly: true, attrs: 'id="sn-place"' }))}
              </div>
              <div id="sn-cust-box" style="margin-top:14px;padding-top:14px;border-top:1px solid var(--border)"></div>
            </div></div>
            <div class="card"><div class="card-head"><h3>Товары</h3><span class="sub">цены на ${DB.today}${canPrice ? "" : " · " + U.icon("lock", "i-sm") + " цену меняет директор"}</span></div>
              <div class="table-wrap"><table class="table table-dense">
                <thead><tr><th class="col-n">N</th><th>Товар</th><th class="num">На складе</th><th>Количество</th><th>Цена</th><th class="num">Сумма</th><th></th></tr></thead>
                <tbody id="sn-lines">${d.lines.map(lineRow).join("")}</tbody>
                <tfoot><tr><td></td><td colspan="2">Итого</td><td colspan="2" class="nowrap" id="sn-qty-total"></td><td class="num" id="sn-total"></td><td></td></tr></tfoot>
              </table></div>
              <div class="card-body row" style="padding-top:10px"><span class="small muted">Быстро добавить:</span>
                ${["bars50", "mariyam50", "elita50", "tandyr50", "bran"].map((id) => `<button class="btn btn-sm" data-add="${id}">${U.icon("plus", "i-sm")}${U.productName(id).replace(" в/с", "").replace(" 1 с", "")}</button>`).join("")}
              </div>
            </div>
            <div class="card"><div class="card-head"><h3>Отгрузка</h3></div><div class="card-body">
              <div class="form-grid">
                ${U.field("Водитель", U.input(d.driver))}
                ${U.field("Госномер машины", U.input(d.car))}
                ${U.field("Доверенность №", U.input("", { placeholder: "если забирает не сам покупатель" }))}
                <div class="field"><span class="label">&nbsp;</span><label class="check"><input type="checkbox">Покупатель забирает сам</label></div>
              </div>
            </div></div>
          </div>
          <div class="stack">
            <div class="card"><div class="card-head"><h3>Оплата</h3><a class="small" href="#/customers">Все долги →</a></div><div class="card-body">
              <div class="seg seg-lg" id="sn-pay-mode"><button data-seg="full">Сразу всё</button><button class="on" data-seg="part">Частично</button><button data-seg="credit">Под реализацию</button></div>
              <div class="mt">${U.field("Оплачено сейчас в кассу", U.withAddon(U.input(U.fmt(d.payNow), { num: true, attrs: 'id="sn-paid"' }), "сом"))}</div>
              <dl class="dl mt" id="sn-pay-sum"></dl>
              <div class="mt-s" id="sn-limit"></div>
            </div></div>
          </div>
        </div>`;
    },
    mount(root) {
      const parse = (v) => parseFloat(String(v).replace(/[\s ]/g, "").replace(",", ".")) || 0;
      let mode = "part";
      const recalc = () => {
        const c = U.customer(root.querySelector("#sn-cust").value);
        let total = 0, bags = 0, kg = 0;
        root.querySelectorAll("tr[data-line]").forEach((tr) => {
          const pid = tr.querySelector("[data-prod]").value;
          const p = U.product(pid);
          const q = parse(tr.querySelector("[data-qty]").value);
          const pr = parse(tr.querySelector("[data-price]").value);
          const a = q * pr;
          tr.querySelector("[data-amount]").textContent = U.money(a);
          total += a;
          if (U.isBulk(pid)) kg += q; else { bags += q; kg += q * p.kg; }
        });
        root.querySelector("#sn-total").textContent = U.money(total);
        root.querySelector("#sn-qty-total").textContent = `${U.fmt(bags)} меш. · ${U.kg(kg)}`;
        const paidInput = root.querySelector("#sn-paid");
        if (mode === "full") paidInput.value = U.fmt(total);
        if (mode === "credit") paidInput.value = "0";
        const paid = parse(paidInput.value);
        const credit = Math.max(0, total - paid);
        const after = c.debt + credit;
        root.querySelector("#sn-pay-sum").innerHTML = `<dt>Сумма продажи</dt><dd class="num">${U.money(total)}</dd><dt>В кассу</dt><dd class="num">${U.money(paid)}</dd><dt>В долг (под реализацию)</dt><dd class="num strong">${U.money(credit)}</dd><dt class="strong" style="color:var(--text)">Долг после продажи</dt><dd class="num strong">${U.money(after)}</dd>`;
        const ratio = c.limit ? (after / c.limit) * 100 : 0;
        root.querySelector("#sn-limit").innerHTML = c.retail ? "" : `${U.progress(ratio)}<div class="progress-label"><span>${U.pct(ratio, 0)} от ориентира ${U.money(c.limit)}</span></div>
          <div class="mt-s">${after > c.limit ? U.alert("bad", "Выше ориентира. Отгрузку в долг подтверждает директор.") : ratio >= 85 ? U.alert("warn", "Близко к ориентиру. Можно провести.") : U.alert("ok", "В пределах ориентира.", "check")}</div>`;
        const days = daysAgo(c.lastPay);
        root.querySelector("#sn-cust-box").innerHTML = `<div class="facts">
            ${U.fact("Долг сейчас", `<span style="font-size:18px">${U.money(c.debt)}</span>`)}
            ${U.fact("Ориентир по долгу", c.limit ? U.money(c.limit) : "—")}
            ${U.fact("Последняя оплата", `${c.lastPay} <span class="${days > 14 ? "delta-down" : "muted"} small">${days ? days + " дн. назад" : "сегодня"}</span>`)}
            ${U.fact("Купил за ноябрь", U.money(c.monthSales))}
          </div>${days > 14 && c.debt ? `<div class="mt-s">${U.alert("warn", `Давно не было оплаты — ${days} дней. Напомните о долге.`)}</div>` : ""}${c.limit && c.debt > c.limit ? `<div class="mt-s">${U.alert("bad", "Долг уже выше ориентира. Продажа в долг — только с разрешения директора.")}</div>` : ""}`;
        root.querySelector("#sn-phone").value = c.phone;
        root.querySelector("#sn-place").value = c.place;
      };
      root.addEventListener("input", (e) => { if (e.target.matches("[data-qty],[data-price],#sn-paid")) recalc(); });
      root.addEventListener("change", (e) => {
        if (e.target.matches("[data-prod]")) {
          const p = U.product(e.target.value);
          e.target.closest("tr").querySelector("[data-price]").value = U.fmt(p.price, U.isBulk(p.id) ? 2 : 0);
        }
        recalc();
      });
      root.querySelector("#sn-pay-mode").addEventListener("segchange", (e) => { mode = e.detail; recalc(); });
      root.querySelectorAll("[data-add]").forEach((b) => b.addEventListener("click", () => {
        const p = U.product(b.dataset.add);
        const tbody = root.querySelector("#sn-lines");
        const tmp = document.createElement("tbody");
        const i = tbody.children.length;
        tmp.innerHTML = tbody.children[0].outerHTML;
        const tr = tmp.firstElementChild;
        tr.querySelector(".col-n").textContent = i + 1;
        tr.querySelector("[data-prod]").value = p.id;
        tr.querySelector("[data-qty]").setAttribute("value", U.isBulk(p.id) ? "100" : "10");
        tr.querySelector("[data-price]").setAttribute("value", U.fmt(p.price, U.isBulk(p.id) ? 2 : 0));
        tbody.appendChild(tr);
        tr.querySelector("[data-prod]").value = p.id;
        recalc();
      }));
      recalc();
    },
  };

  /* ---------- Sales journal ---------- */
  App.screens.sales = {
    title: "Продажи и отгрузки",
    render(param, st) {
      const ts = DB.sales.map((s) => ({ s, t: U.saleTotals(s) }));
      const total = U.sum(ts, (x) => x.t.total), paid = U.sum(ts, (x) => Math.min(x.s.payNow, x.t.total));
      const bags = U.sum(ts, (x) => x.t.bags), kg = U.sum(ts, (x) => x.t.kg);
      const rows = ts.slice().reverse().map(({ s, t }) => {
        const c = U.customer(s.customer);
        return `<tr class="clickable" data-href="#/waybill/${s.no}">
          <td>${U.state("posted")}</td><td><a class="strong" href="#/waybill/${s.no}">${s.no}</a></td><td>${s.time}</td>
          <td>${U.esc(c.name)}</td><td class="small" style="max-width:260px">${linesShort(t)}</td>
          <td class="num">${U.fmt(t.bags)}</td><td class="num">${U.fmt(t.kg)}</td>
          <td class="num strong">${U.money(t.total, "KGS", { noCur: true })}</td><td class="num">${U.money(s.payNow, "KGS", { noCur: true })}</td>
          <td class="num">${t.total - s.payNow ? U.money(t.total - s.payNow, "KGS", { noCur: true }) : "—"}</td>
          <td class="small two-line">${s.driver ? `${s.driver}<div class="muted">${s.car}</div>` : '<span class="muted">—</span>'}</td>
          <td>${payState(s, t)}</td>
          <td><a class="btn btn-sm" href="#/waybill/${s.no}">${U.icon("print", "i-sm")}Накладная</a></td></tr>`;
      }).join("");
      return `
        ${U.pageHead({ title: "Продажи и отгрузки", note: "new", sub: `${DB.today} · одна продажа = одна накладная: мешки уходят со склада, оплата — в кассу, остаток — в долг покупателя`, actions: App.can(st.role, "sale-new") ? U.btn("Продажа", { kind: "primary", icon: "plus", href: "#/sale-new" }) : "" })}
        <div class="grid g4">
          ${U.kpi({ label: "Продано сегодня", icon: "cart", value: U.fmt(total), unit: "сом", sub: `${DB.sales.length} накладных` })}
          ${U.kpi({ label: "Оплачено сразу", icon: "cash", value: U.fmt(paid), unit: "сом", sub: "в кассу" })}
          ${U.kpi({ label: "Под реализацию", icon: "users", value: U.fmt(total - paid), unit: "сом", sub: "добавилось к долгам покупателей" })}
          ${U.kpi({ label: "Отгружено", icon: "truck", value: U.fmt(bags), unit: "мешков", sub: `${U.t(kg)} с отрубями` })}
        </div>
        <div class="card mt">
          <div class="list-toolbar">
            ${U.select(["Сегодня, 28.11.2026", "Вчера", "Эта неделя", "Ноябрь"], "Сегодня, 28.11.2026", 'style="width:190px"')}
            ${U.select(["Все покупатели", ...DB.customers.map((c) => c.name)], "Все покупатели", 'style="width:200px"')}
            <div class="row chip-group"><span class="chip-filter on">Все</span><span class="chip-filter">Оплачено</span><span class="chip-filter">Частично</span><span class="chip-filter">В долг</span></div>
            <span style="flex:1"></span>${U.btn("Excel", { size: "sm", icon: "download" })}
          </div>
          <div class="table-wrap"><table class="table">
            <thead><tr><th class="col-state"></th><th>Накладная</th><th>Время</th><th>Покупатель</th><th>Товары</th><th class="num">Мешков</th><th class="num">Вес, кг</th><th class="num">Сумма, сом</th><th class="num">Оплачено</th><th class="num">В долг</th><th>Водитель</th><th>Оплата</th><th></th></tr></thead>
            <tbody>${rows}</tbody>
            <tfoot><tr><td></td><td colspan="4">Итого за день</td><td class="num">${U.fmt(bags)}</td><td class="num">${U.fmt(kg)}</td><td class="num">${U.fmt(total)}</td><td class="num">${U.fmt(paid)}</td><td class="num">${U.fmt(total - paid)}</td><td colspan="3"></td></tr></tfoot>
          </table></div>
        </div>`;
    },
  };

  /* ---------- Waybill (printable) ---------- */
  App.screens.waybill = {
    title: "Накладная",
    crumb: (no) => `Накладная ${no || "РН-000412"}`,
    render(no) {
      const s = DB.sales.find((x) => x.no === no) || DB.sales[4];
      const t = U.saleTotals(s);
      const c = U.customer(s.customer);
      const debtBefore = s.debtBefore !== undefined ? s.debtBefore : c.debt - (t.total - s.payNow);
      const rows = t.lines.map((l, i) => `<tr><td class="num">${i + 1}</td><td>${l.bulk ? l.p.name : `Мука «${l.p.brand}» ${l.p.grade === "в/с" ? "высший сорт" : "первый сорт"}, мешок ${l.p.kg} кг`}</td><td>${l.bulk ? "кг" : "мешок"}</td><td class="num">${U.fmt(l.qty)}</td><td class="num">${U.fmt(l.kg)}</td><td class="num">${U.fmt(l.price, l.bulk ? 2 : 2)}</td><td class="num">${U.fmt(l.amount, 2)}</td></tr>`).join("");
      return `
        ${U.pageHead({ title: `Накладная ${s.no}`, chips: U.badge("Проведена", "ok"), note: "new", actions: `${U.btn("Печать", { kind: "primary", icon: "print", attrs: 'onclick="window.print()"' })}${U.btn("PDF", { icon: "download" })}${U.btn("К продажам", { kind: "ghost", href: "#/sales" })}` })}
        <div class="paper">
          <h2>РАСХОДНАЯ НАКЛАДНАЯ № ${s.no}</h2>
          <div class="center-sub">от 28 ноября 2026 г., ${s.time}</div>
          <div class="parties">
            <span>Поставщик:</span><b>${DB.org}, ${DB.orgAddress}</b>
            <span>Покупатель:</span><b>${c.name}, ${c.place}${c.phone ? ", " + c.phone : ""}</b>
            <span>Склад:</span><span>Склад готовой продукции</span>
            <span>Водитель, авто:</span><span>${s.driver || "—"}${s.car ? ", " + s.car : ""}</span>
          </div>
          <table>
            <thead><tr><th>№</th><th>Товар</th><th>Ед.</th><th>Кол-во</th><th>Вес, кг</th><th>Цена, сом</th><th>Сумма, сом</th></tr></thead>
            <tbody>${rows}</tbody>
            <tfoot><tr><td colspan="3"><b>Итого</b></td><td class="num"><b>${U.fmt(t.bags)}</b></td><td class="num"><b>${U.fmt(t.kg)}</b></td><td></td><td class="num"><b>${U.fmt(t.total, 2)}</b></td></tr></tfoot>
          </table>
          <p>Всего на сумму: <b>${U.words(Math.round(t.total))} сом 00 тыйын</b></p>
          <table style="width:auto;margin-top:10px">
            <tr><td>Оплачено наличными</td><td class="num">${U.fmt(s.payNow, 2)}</td></tr>
            <tr><td>Под реализацию (в долг)</td><td class="num">${U.fmt(t.total - s.payNow, 2)}</td></tr>
            <tr><td>Долг покупателя до отгрузки</td><td class="num">${U.fmt(debtBefore, 2)}</td></tr>
            <tr><td><b>Долг покупателя после отгрузки</b></td><td class="num"><b>${U.fmt(debtBefore + t.total - s.payNow, 2)}</b></td></tr>
          </table>
          <div class="signs">
            <div>Отпустил (кассир): Осмонов Д.<div class="sign-line"></div></div>
            <div>Получил (водитель / покупатель):<div class="sign-line"></div></div>
          </div>
          <p style="margin-top:22px;color:#555;font-size:12px">Товар получен в полном количестве, претензий по количеству и упаковке нет.</p>
        </div>`;
    },
  };

  /* ---------- Customers and debts ---------- */
  App.screens.customers = {
    title: "Покупатели и долги",
    render(param, st) {
      const list = DB.customers.slice().sort((a, b) => b.debt - a.debt);
      const total = U.sum(list, (c) => c.debt);
      const over = list.filter((c) => c.limit && c.debt > c.limit).length;
      const late = list.filter((c) => c.debt && daysAgo(c.lastPay) > 14).length;
      const rows = list.map((c) => {
        const ratio = c.limit ? (c.debt / c.limit) * 100 : 0;
        const d = daysAgo(c.lastPay);
        return `<tr>
          <td class="two-line" style="min-width:240px"><span class="strong">${U.esc(c.name)}</span><div class="muted">${U.esc(c.place)}${c.phone ? " · " + c.phone : ""}</div></td>
          <td class="num strong">${c.debt ? U.money(c.debt, "KGS", { noCur: true }) : "—"}</td>
          <td class="num">${c.limit ? U.money(c.limit, "KGS", { noCur: true }) : "—"}</td>
          <td style="width:130px">${c.limit ? `${U.progress(ratio)}<div class="progress-label"><span>${U.pct(ratio, 0)}</span></div>` : ""}</td>
          <td class="nowrap">${c.lastSale}</td>
          <td class="nowrap">${c.lastPay} <span class="small ${d > 14 ? "delta-down" : "muted"}">${d ? d + " дн." : "сегодня"}</span></td>
          <td class="num">${U.money(c.monthSales, "KGS", { noCur: true })}</td>
          <td>${custState(c)}</td>
          <td class="nowrap">${App.can(st.role, "cash-doc") && c.debt ? U.btn("Оплата", { size: "sm", icon: "in", href: "#/cash-doc?tab=in" }) : ""}</td></tr>`;
      }).join("");
      return `
        ${U.pageHead({ title: "Покупатели и долги", note: "new", sub: "Продажа под реализацию увеличивает долг, оплата в кассу или банк — уменьшает. Ориентир по долгу — неписаный лимит, его задаёт директор." })}
        <div class="grid g4">
          ${U.kpi({ label: "Нам должны всего", icon: "users", value: U.fmt(total), unit: "сом", sub: `${list.filter((c) => c.debt).length} покупателей` })}
          ${U.kpi({ label: "Выше ориентира", icon: "alert", value: over, sub: "ОсОО «Нан-Ордо»" })}
          ${U.kpi({ label: "Не платили больше 14 дней", icon: "clock", value: late, sub: "ИП Сыдыкова А." })}
          ${U.kpi({ label: "Оплаты сегодня", icon: "cash", value: U.fmt(U.sum(DB.cashBook.filter((r) => r.dir === "in"), (r) => r.amount)), unit: "сом", sub: "касса; банк — по выписке" })}
        </div>
        <div class="card mt">
          <div class="list-toolbar">
            <div class="input-group" style="width:240px"><input class="input" placeholder="Покупатель, телефон, рынок"><span class="addon">${U.icon("search", "i-sm")}</span></div>
            <div class="row chip-group"><span class="chip-filter on">Все</span><span class="chip-filter">С долгом</span><span class="chip-filter">Выше ориентира</span><span class="chip-filter">Давно не платили</span></div>
            <span style="flex:1"></span>${U.btn("Акт сверки", { size: "sm", icon: "doc" })}${U.btn("Покупатель", { size: "sm", icon: "plus" })}${U.btn("Excel", { size: "sm", icon: "download" })}
          </div>
          <div class="table-wrap"><table class="table">
            <thead><tr><th>Покупатель</th><th class="num">Долг, сом</th><th class="num">Ориентир</th><th>Заполнение</th><th>Посл. продажа</th><th>Посл. оплата</th><th class="num">За ноябрь</th><th>Оценка</th><th></th></tr></thead>
            <tbody>${rows}</tbody>
            <tfoot><tr><td>Итого</td><td class="num">${U.fmt(total)}</td><td colspan="7"></td></tr></tfoot>
          </table></div>
        </div>`;
    },
  };

  /* ---------- Prices ---------- */
  App.screens.prices = {
    title: "Цены",
    render(param, st) {
      const canEdit = st.role === "director" || st.role === "admin";
      const rows = DB.products.map((p) => {
        const d = p.price - p.yesterday;
        const sp = DB.specialPrices.filter((x) => x.product === p.id).length;
        return `<tr><td><span class="strong">${p.brand}</span> ${U.tag(p.grade, "accent")}</td><td>${p.kg} кг</td>
          <td class="num muted">${U.fmt(p.yesterday)}</td>
          <td style="width:130px">${canEdit ? U.input(U.fmt(p.price), { num: true }) : `<div class="num strong right">${U.fmt(p.price)}</div>`}</td>
          <td class="num">${d ? `<span class="delta-up">+${U.fmt(d)}</span>` : '<span class="muted">—</span>'}</td>
          <td class="num">${U.fmt(p.price / p.kg, 2)}</td><td class="num">${sp ? U.tag(sp + " особ.", "accent") : ""}</td></tr>`;
      }).join("") + DB.byproducts.map((p) => `<tr><td><span class="strong">${p.name}</span></td><td>на кг</td><td class="num muted">${U.fmt(p.yesterday, 2)}</td><td style="width:130px">${canEdit ? U.input(U.fmt(p.price, 2), { num: true }) : `<div class="num strong right">${U.fmt(p.price, 2)}</div>`}</td><td class="num"><span class="muted">—</span></td><td class="num">${U.fmt(p.price, 2)}</td><td></td></tr>`).join("");
      const special = DB.specialPrices.map((x) => `<tr><td>${U.esc(U.customer(x.customer).name)}</td><td>${U.productName(x.product)}</td><td class="num strong">${U.fmt(x.price)}</td><td class="small muted">с ${x.from} · ${x.note}</td></tr>`).join("");
      return `
        ${U.pageHead({
          title: "Цены на сегодня",
          note: "new",
          sub: "Действуют с 28.11.2026, 08:00 · за мешок, отруби и отходы — за кг · цена в продаже подставляется сама",
          actions: canEdit ? `${U.btn("Сохранить новые цены", { kind: "primary", icon: "check", attrs: `data-toast="Прототип: новые цены начнут действовать сразу. Старые сохранятся в истории."` })}${U.btn("Цены с другой даты")}` : "",
        })}
        ${canEdit ? "" : U.alert("info", `${U.icon("lock", "i-sm")} Цены меняет директор. Кассир видит их и не может изменить в продаже.`)}
        <div class="main-side wide-side mt">
          <div class="card"><div class="table-wrap"><table class="table">
            <thead><tr><th>Продукт</th><th>Фасовка</th><th class="num">Вчера</th><th class="num">Сегодня, сом</th><th class="num">Изменение</th><th class="num">За 1 кг</th><th></th></tr></thead>
            <tbody>${rows}</tbody>
          </table></div></div>
          <div class="stack">
            <div class="card"><div class="card-head"><h3>Особые цены покупателей</h3>${canEdit ? U.btn("Добавить", { size: "sm", icon: "plus" }) : ""}</div>
              <div class="table-wrap"><table class="table table-dense"><tbody>${special}</tbody></table></div></div>
            <div class="card"><div class="card-head"><h3>История изменений</h3></div>
              <ul class="tasks">${DB.priceHistory.map((h) => `<li><span class="dot accent"></span><div class="t-main"><div class="t-title">${h.date} · ${h.who}</div><div class="t-meta">${h.change}</div></div></li>`).join("")}</ul></div>
          </div>
        </div>`;
    },
  };
})();
