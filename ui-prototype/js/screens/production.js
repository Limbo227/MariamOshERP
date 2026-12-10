/* Production (технолог): daily output by packed bags, end-of-day count, monthly flour yield. */
(function () {
  const App = window.App, DB = window.DB, U = window.U;
  const RATIO = { bran: 0.2806, sechka: 0.0239, chan: 0.008 }; // by-products per kg of flour, from the mill's own history

  const stepper = (value, attrs) =>
    `<div class="stepper"><button type="button" data-step="-1" aria-label="Меньше">${U.icon("minus")}</button><input value="${value}" inputmode="numeric" ${attrs}><button type="button" data-step="1" aria-label="Больше">${U.icon("plus")}</button></div>`;

  /* ---------- Daily output ---------- */
  App.screens["prod-day"] = {
    title: "Выпуск за день",
    render(param, st) {
      const brandsOrder = DB.brands.map((b) => b.name);
      const prods = DB.products.slice().sort((a, b) => brandsOrder.indexOf(a.brand) - brandsOrder.indexOf(b.brand) || b.kg - a.kg);
      const flourRows = prods.map((p) => `<tr data-pid="${p.id}">
          <td><div class="strong">${p.brand}</div><div class="row" style="gap:6px;margin-top:2px">${U.tag(p.grade, "accent")}${U.tag(p.kg + " кг")}</div></td>
          <td>${stepper(p.today, `data-bags data-kg="${p.kg}" aria-label="Мешков ${p.brand} ${p.kg} кг"`)}</td>
          <td class="num strong" data-out>${U.kg(p.today * p.kg)}</td>
          <td class="num muted small">${U.fmt(p.stock)} меш.</td></tr>`).join("");
      const bran = DB.byproducts[0], sechka = DB.byproducts[1], chan = DB.byproducts[2];
      const today = DB.endOfDayCount;
      const countRows = prods.map((p) => {
        const expected = p.stock + p.today;
        const c = today[p.id];
        return `<tr data-expected="${expected}">
          <td><span class="strong">${p.brand}</span> ${U.tag(p.grade, "accent")} ${U.tag(p.kg + " кг")}</td>
          <td class="num">${U.fmt(p.stock)}</td><td class="num">+ ${U.fmt(p.today)}</td><td class="num strong">${U.fmt(expected)}</td>
          <td style="width:150px">${U.input(c === null ? "" : c, { num: true, attrs: 'data-count inputmode="numeric"', placeholder: "посчитать" })}</td>
          <td class="num" data-diff></td></tr>`;
      }).join("");
      const sackRows = prods.filter((p) => p.today).map((p) => `<tr><td>Мешок «${p.brand}» ${p.kg} кг</td><td class="num">− ${U.fmt(p.today)} шт</td></tr>`).join("");

      return `
        ${U.pageHead({
          title: `Выпуск за ${DB.today}`,
          chips: U.badge("Черновик", ""),
          note: "partial",
          sub: "Технолог вносит, сколько мешков расфасовано. Мука считается по мешкам, пустые мешки списываются со склада автоматически.",
        })}
        <div class="cmdbar">
          ${U.btn("Провести выпуск", { kind: "primary", icon: "check", attrs: `data-toast="Прототип: выпуск проведён — мешки муки на склад готовой продукции, пустые мешки списаны."` })}
          ${U.btn("Записать")}
          ${U.select(["28.11.2026, суббота", "27.11.2026, пятница", "26.11.2026, четверг"], "28.11.2026, суббота", 'style="width:200px"')}
          <span class="spacer"></span><span class="small muted">Вчера: 78,2 т муки · проведено Мамытовым Р. в 19:40</span>
        </div>
        <div class="tabs" data-tabs="pd"><button class="tab on" data-tab="out">Выпуск</button><button class="tab" data-tab="count">Остатки на конец дня</button></div>

        <div data-group="pd" data-panel="out">
          <div class="main-side">
            <div class="stack">
              <div class="card"><div class="card-head"><h3>Мука — расфасовано мешков</h3><span class="sub">склад готовой продукции</span></div>
                <div class="table-wrap"><table class="table">
                  <thead><tr><th>Бренд и мешок</th><th>Мешков за день</th><th class="num">Мука</th><th class="num">На складе</th></tr></thead>
                  <tbody>${flourRows}</tbody>
                </table></div>
              </div>
              <div class="card"><div class="card-head"><h3>Отруби и отходы</h3></div>
                <div class="table-wrap"><table class="table">
                  <thead><tr><th>Продукт</th><th>Количество</th><th class="num">Вес</th><th class="num">На складе</th></tr></thead>
                  <tbody>
                    <tr><td><div class="strong">${bran.name}</div><div class="xs muted">${bran.note}</div></td><td>${stepper(bran.todayKg / bran.bagKg, 'data-bran aria-label="Мешков отрубей"')} <span class="small muted">мешков по 25 кг</span></td><td class="num strong" data-bran-kg>${U.kg(bran.todayKg)}</td><td class="num muted small">${U.kg(bran.stockKg)}</td></tr>
                    <tr><td><div class="strong">${sechka.name}</div><div class="xs muted">${sechka.note}</div></td><td>${U.withAddon(U.input(U.fmt(sechka.todayKg), { num: true, attrs: 'data-kgin style="width:120px"' }), "кг")}</td><td class="num strong">${U.kg(sechka.todayKg)}</td><td class="num muted small">${U.kg(sechka.stockKg)}</td></tr>
                    <tr><td><div class="strong">${chan.name}</div><div class="xs muted">${chan.note}</div></td><td>${U.withAddon(U.input(U.fmt(chan.todayKg), { num: true, attrs: 'data-kgin style="width:120px"' }), "кг")}</td><td class="num strong">${U.kg(chan.todayKg)}</td><td class="num muted small">${U.kg(chan.stockKg)}</td></tr>
                  </tbody>
                </table></div>
              </div>
            </div>
            <div class="stack">
              <div class="card"><div class="card-head"><h3>Итог дня</h3></div><div class="card-body">
                <div class="kpi" style="padding:0"><div class="kpi-label">Мука</div><div class="kpi-value" id="pd-flour">—</div><div class="kpi-sub" id="pd-bags"></div></div>
                <dl class="dl mt">
                  <dt>Высший сорт</dt><dd class="num" id="pd-vs"></dd>
                  <dt>Первый сорт</dt><dd class="num" id="pd-1s"></dd>
                  <dt>Отруби</dt><dd class="num" id="pd-bran">${U.kg(bran.todayKg)}</dd>
                  <dt>Сечка и чан</dt><dd class="num">${U.kg(sechka.todayKg + chan.todayKg)}</dd>
                  <dt class="strong" style="color:var(--text)">Всего продукции</dt><dd class="num strong" id="pd-all"></dd>
                </dl>
                <div class="mt">${U.alert("info", "Выход за день не считается: пшеница списывается одной суммой в конце месяца.")}</div>
              </div></div>
              <div class="card"><div class="card-head"><h3>Спишутся пустые мешки</h3></div>
                <div class="table-wrap"><table class="table table-dense"><tbody>${sackRows}<tr><td>Мешок для отрубей 25 кг</td><td class="num">− ${U.fmt(bran.todayKg / 25)} шт</td></tr></tbody></table></div>
                <div class="card-body small">${U.alert("warn", "Мешок «Жания» 50 кг: после выпуска останется 160 шт — на 2 дня.")}</div>
              </div>
            </div>
          </div>
        </div>

        <div data-group="pd" data-panel="count" class="hidden">
          <div class="main-side">
            <div class="card"><div class="card-head"><h3>Пересчёт склада готовой продукции на конец дня</h3><span class="sub">в мешках</span></div>
              <div class="table-wrap"><table class="table">
                <thead><tr><th>Продукт</th><th class="num">На складе</th><th class="num">Выпуск</th><th class="num">Должно быть</th><th>Посчитано</th><th class="num">Разница</th></tr></thead>
                <tbody>${countRows}</tbody>
              </table></div>
            </div>
            <div class="stack">
              <div class="card"><div class="card-head"><h3>Итог пересчёта</h3></div><div class="card-body" id="pc-total"></div></div>
              <div class="card"><div class="card-body">
                ${U.alert("info", "Разница не исправляет склад сама. При проведении создаётся документ «Пересчёт» с причиной — директор видит его в журнале.")}
                <div class="mt">${U.field("Причина расхождения", `<textarea class="textarea">Порванные мешки при погрузке: Барс 50 кг — 2, Мариям 50 кг — 5.</textarea>`)}</div>
                <div class="mt">${U.btn("Провести пересчёт", { kind: "primary", size: "lg", attrs: `style="width:100%" data-toast="Прототип: пересчёт проведён, расхождения списаны с причиной."` })}</div>
              </div></div>
            </div>
          </div>
        </div>`;
    },
    mount(root) {
      const parse = (v) => parseFloat(String(v).replace(/[\s ]/g, "").replace(",", ".")) || 0;
      const recalc = () => {
        let flour = 0, bags = 0, vs = 0, s1 = 0;
        root.querySelectorAll("tr[data-pid]").forEach((tr) => {
          const p = U.product(tr.dataset.pid);
          const n = parse(tr.querySelector("[data-bags]").value);
          const kg = n * p.kg;
          tr.querySelector("[data-out]").textContent = U.kg(kg);
          flour += kg; bags += n;
          if (p.grade === "в/с") vs += kg; else s1 += kg;
        });
        const branBags = parse(root.querySelector("[data-bran]").value);
        const branKg = branBags * 25;
        root.querySelector("[data-bran-kg]").textContent = U.kg(branKg);
        root.querySelector("#pd-bran").textContent = U.kg(branKg);
        const other = DB.byproducts[1].todayKg + DB.byproducts[2].todayKg;
        root.querySelector("#pd-flour").innerHTML = `${U.fmt(flour / 1000, 1)}<span class="unit">т</span>`;
        root.querySelector("#pd-bags").textContent = `${U.fmt(bags)} мешков · ${U.kg(flour)}`;
        root.querySelector("#pd-vs").textContent = U.kg(vs);
        root.querySelector("#pd-1s").textContent = U.kg(s1);
        root.querySelector("#pd-all").textContent = U.kg(flour + branKg + other);
      };
      root.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", () => {
        const input = b.parentElement.querySelector("input");
        input.value = Math.max(0, parse(input.value) + Number(b.dataset.step) * 10);
        recalc();
      }));
      root.querySelectorAll(".stepper input").forEach((i) => i.addEventListener("input", recalc));
      recalc();

      const recount = () => {
        let counted = 0, missing = 0, diffBags = 0;
        root.querySelectorAll("tr[data-expected]").forEach((tr) => {
          const exp = Number(tr.dataset.expected);
          const input = tr.querySelector("[data-count]");
          const cell = tr.querySelector("[data-diff]");
          input.classList.remove("warn", "ok");
          if (String(input.value).trim() === "") { missing++; cell.innerHTML = `<span class="muted">не посчитано</span>`; return; }
          counted++;
          const d = parse(input.value) - exp;
          diffBags += d;
          cell.innerHTML = d === 0 ? `<span class="cell-ok">${U.icon("check", "i-sm")} 0</span>` : `<span class="delta-down">${d > 0 ? "+" : "−"}${U.fmt(Math.abs(d))}</span>`;
          input.classList.add(d === 0 ? "ok" : "warn");
        });
        root.querySelector("#pc-total").innerHTML = `<div class="facts">${U.fact("Посчитано позиций", `${counted} из ${counted + missing}`)}${U.fact("Расхождение", `${diffBags === 0 ? "0" : (diffBags > 0 ? "+" : "−") + U.fmt(Math.abs(diffBags))} мешков`)}</div>${missing ? `<div class="mt-s">${U.alert("warn", `Не посчитано: ${missing} позиции. Провести можно, они останутся по учёту.`)}</div>` : ""}`;
      };
      root.querySelectorAll("[data-count]").forEach((i) => i.addEventListener("input", recount));
      recount();
    },
  };

  /* ---------- Monthly flour yield ---------- */
  App.screens["prod-month"] = {
    title: "Выход муки за месяц",
    render() {
      const flourNov = U.sum(DB.prodNov);
      const nov = { month: "Ноябрь 2026", wheat: 2680000, flour: flourNov, bran: Math.round((flourNov * RATIO.bran) / 10) * 10, sechka: Math.round((flourNov * RATIO.sechka) / 10) * 10, chan: Math.round((flourNov * RATIO.chan) / 10) * 10, draft: true };
      const months = [...DB.prodMonths, nov];
      const workDays = DB.prodNov.filter((v) => v > 0).length;
      const rows = months.map((m) => {
        const y = (m.flour / m.wheat) * 100;
        const out = m.flour + m.bran + m.sechka + m.chan;
        const loss = m.wheat - out;
        const inTarget = y >= 72 && y <= 76;
        return `<tr class="${m.draft ? "selected" : ""}"><td>${m.month}${m.draft ? ` <span class="muted small">· расход — черновик</span>` : ""}</td>
          <td class="num">${U.fmt(m.wheat / 1000, 1)}</td><td class="num strong">${U.fmt(m.flour / 1000, 1)}</td>
          <td class="num strong">${U.pct(y)}</td>
          <td class="num">${U.fmt(m.bran / 1000, 1)} <span class="muted xs">${U.pct((m.bran / m.wheat) * 100)}</span></td>
          <td class="num">${U.fmt(m.sechka / 1000, 1)}</td><td class="num">${U.fmt(m.chan / 1000, 1)}</td>
          <td class="num">${U.fmt(loss / 1000, 1)} <span class="muted xs">${U.pct((loss / m.wheat) * 100)}</span></td>
          <td>${inTarget ? U.badge("В цели 72–76%", "ok") : U.badge("Вне цели", "bad")}</td></tr>`;
      }).join("");
      const prodRows = DB.prodNov.map((v, i) => ({ label: String(i + 1), values: { f: v }, draft: i === DB.prodNov.length - 1, tip: `${i + 1}.11: ${U.t(v)} муки${DB.prodNotes[i + 1] ? " — " + DB.prodNotes[i + 1] : ""}` }));
      const est = DB.wheatStock.opening + DB.wheatStock.receivedNov;
      return `
        ${U.pageHead({
          title: "Выход муки за месяц",
          note: "new",
          sub: "Мука считается по фасованным мешкам. Расход пшеницы технолог вносит в конце месяца, по нему считается выход.",
          actions: `<div class="seg"><button data-seg="aug">Август</button><button data-seg="sep">Сентябрь</button><button data-seg="oct">Октябрь</button><button class="on" data-seg="nov">Ноябрь</button></div>`,
        })}
        <div class="grid g4">
          ${U.kpi({ label: "Мука за ноябрь", icon: "factory", value: U.fmt(flourNov / 1000, 1), unit: "т", sub: `1–28 ноября, ${workDays} рабочих дней` })}
          ${U.kpi({ label: "В среднем за рабочий день", icon: "chart", value: U.fmt(flourNov / workDays / 1000, 1), unit: "т" })}
          ${U.kpi({ label: "Отруби", icon: "box", value: U.fmt(nov.bran / 1000, 1), unit: "т", sub: `сечка ${U.fmt(nov.sechka / 1000, 1)} т · чан ${U.fmt(nov.chan / 1000, 1)} т` })}
          ${U.kpi({ label: "Простои", icon: "clock", value: "2", unit: "дня", sub: "9.11 ремонт вальцового станка, 15.11 чистка" })}
        </div>
        <div class="main-side wide-side mt">
          <div class="stack">
            <div class="card"><div class="card-head"><h3>Мука по дням, ноябрь <span class="sub">· тонн</span></h3></div><div class="card-body">
              ${U.columns({ rows: prodRows, series: [{ key: "f", cls: "bar-1" }], tick: (v) => U.fmt(v / 1000) + " т", labelEvery: 3, height: 200 })}
              ${U.tableView(["День", "Мука, т"], DB.prodNov.map((v, i) => [`${i + 1}.11`, U.fmt(v / 1000, 1)]))}
            </div></div>
            <div class="card"><div class="card-head"><h3>По месяцам</h3><span class="sub">тонн</span></div>
              <div class="table-wrap"><table class="table">
                <thead><tr><th>Месяц</th><th class="num">Пшеница</th><th class="num">Мука</th><th class="num">Выход муки</th><th class="num">Отруби</th><th class="num">Сечка</th><th class="num">Чан</th><th class="num">Потери</th><th></th></tr></thead>
                <tbody>${rows}</tbody>
              </table></div>
            </div>
          </div>
          <div class="card"><div class="card-head"><h3>Расход пшеницы за ноябрь</h3>${U.badge("Черновик", "")}</div><div class="card-body">
            ${U.field("Израсходовано пшеницы", U.withAddon(U.input("2 680", { num: true, attrs: 'id="pm-wheat" inputmode="decimal" style="font-size:var(--fs-lg);font-weight:600"' }), "т"), { req: true, hint: "примерно, по силосам; провести 30.11" })}
            <div class="kpi" style="padding:14px 0 6px"><div class="kpi-label">Выход муки</div><div class="kpi-value" id="pm-yield">—</div></div>
            <div id="pm-meter"></div>
            <dl class="dl mt" id="pm-balance"></dl>
            <div class="mt">${U.alert("info", `Подсказка по складу: на 01.11 было ${U.t(DB.wheatStock.opening)}, принято за ноябрь ${U.t(DB.wheatStock.receivedNov)}. Всего ${U.t(est)} — остаток в силосах = ${U.t(est)} − расход.`)}</div>
            <div class="mt">${U.btn("Провести 30.11", { kind: "primary", size: "lg", attrs: `style="width:100%" data-toast="Прототип: расход пшеницы будет списан со склада сырья одной суммой за месяц."` })}</div>
          </div></div>
        </div>`;
    },
    mount(root) {
      const flourNov = U.sum(DB.prodNov);
      const by = { bran: flourNov * RATIO.bran, sechka: flourNov * RATIO.sechka, chan: flourNov * RATIO.chan };
      const upd = () => {
        const t = parseFloat(root.querySelector("#pm-wheat").value.replace(/[\s ]/g, "").replace(",", ".")) || 0;
        const kg = t * 1000;
        const y = kg ? (flourNov / kg) * 100 : null;
        root.querySelector("#pm-yield").innerHTML = y ? `${U.fmt(y, 1)}<span class="unit">%</span> ${y >= 72 && y <= 76 ? U.badge("в цели", "ok") : U.badge("вне цели 72–76%", "bad")}` : "—";
        root.querySelector("#pm-meter").innerHTML = U.yieldMeter(y);
        const loss = kg - flourNov - by.bran - by.sechka - by.chan;
        root.querySelector("#pm-balance").innerHTML = `
          <dt>Мука</dt><dd class="num">${U.t(flourNov)}</dd>
          <dt>Отруби, сечка, чан</dt><dd class="num">${U.t(by.bran + by.sechka + by.chan)}</dd>
          <dt>Потери</dt><dd class="num ${loss < 0 ? "delta-down" : ""}">${kg ? U.t(loss) + " · " + U.pct((loss / kg) * 100) : "—"}</dd>
          <dt>Останется в силосах</dt><dd class="num">${kg ? "≈ " + U.t(DB.wheatStock.opening + DB.wheatStock.receivedNov - kg) : "—"}</dd>`;
      };
      root.querySelector("#pm-wheat").addEventListener("input", upd);
      upd();
    },
  };
})();
