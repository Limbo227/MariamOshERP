/* Laboratory: wagon analyses (passport vs our measurement) and daily flour checks. */
(function () {
  const App = window.App, DB = window.DB, U = window.U;
  const IND = DB.wheatIndicators;
  const keyCols = ["moist", "weed", "nature", "vitr", "gluten", "idk"];

  function cellClass(ind, lab, pass) {
    if (lab === null || lab === undefined || lab === "") return "";
    if (!U.inNorm(ind.norm, lab)) return "cell-bad";
    if (pass !== undefined && Math.abs(lab - pass) > U.passportTolerance[ind.key]) return "cell-warn";
    return "";
  }

  /* ---------- Wagon analyses list ---------- */
  App.screens.lab = {
    title: "Анализы вагонов",
    render(param, st) {
      const rows = DB.wagonLab;
      const sts = rows.map(U.labStatus);
      const n = (k) => sts.filter((s) => s.kind === k).length;
      const head = keyCols.map((k) => { const ind = IND.find((i) => i.key === k); return `<th class="num" title="${ind.name}, норма ${U.normText(ind.norm, ind.dec)}">${ind.name.replace("Качество клейковины (ИДК)", "ИДК").replace("Сорная примесь", "Сорная")}<div class="xs muted" style="font-weight:400">${U.normText(ind.norm, ind.dec)} ${ind.unit}</div></th>`; }).join("");
      const body = rows.map((r, i) => {
        const s = sts[i];
        const sh = U.ship(r.ship), sp = U.spec(sh.spec), sup = U.supplier(U.contract(sp.contract).supplier);
        const vals = r.lab || r.inProgress;
        const cells = keyCols.map((k) => {
          const ind = IND.find((x) => x.key === k);
          const v = vals ? vals[k] : null;
          const cls = r.lab ? cellClass(ind, v, r.passport[k]) : "";
          return `<td class="num ${cls}">${v !== null && v !== undefined && v !== "" ? U.fmt(v, ind.dec) : "—"}<div class="xs muted" style="font-weight:400">пасп. ${U.fmt(r.passport[k], ind.dec)}</div></td>`;
        }).join("");
        const canDo = App.can(st.role, "lab-wagon");
        return `<tr class="${canDo ? "clickable" : ""}" ${canDo ? `data-href="#/lab-wagon/${r.wagon}"` : ""}>
          <td class="strong">${r.wagon}</td>
          <td class="two-line"><a href="#/shipment/${r.ship}">Поставка №${r.ship}</a><div class="muted">${U.esc(sup.name)}</div></td>
          <td>${DB.wheat[sp.product].short}</td>
          ${cells}
          <td>${U.badge(s.label, s.kind)}</td>
          <td class="small muted nowrap">${r.by ? `${r.by}<br>${r.at}` : "—"}</td>
          <td>${canDo && !r.lab ? U.btn(r.inProgress ? "Продолжить" : "Анализ", { size: "sm", kind: r.inProgress ? "primary" : "", href: `#/lab-wagon/${r.wagon}` }) : ""}</td></tr>`;
      }).join("");
      return `
        ${U.pageHead({ title: "Анализы вагонов", note: "new", sub: "Рядом — паспорт поставщика и наш замер. Вагоны принимаются по весу документов; анализ показывает качество и расхождения с паспортом." })}
        <div class="card">
          <div class="list-toolbar">
            <div class="row chip-group">
              <span class="chip-filter on">Все <span class="count">${rows.length}</span></span>
              <span class="chip-filter">Ждут анализа <span class="count">${rows.filter((r) => !r.lab).length}</span></span>
              <span class="chip-filter">Расхождение с паспортом <span class="count">${sts.filter((s) => s.label === "Расхождение с паспортом").length}</span></span>
              <span class="chip-filter">Ниже нормы <span class="count">${n("bad")}</span></span>
              <span class="chip-filter">В норме <span class="count">${n("ok")}</span></span>
            </div>
            <span style="flex:1"></span>
            <div class="input-group" style="width:200px"><input class="input" placeholder="Номер вагона"><span class="addon">${U.icon("search", "i-sm")}</span></div>
            ${U.select(["Поставки №46–47", "Поставка №47", "Поставка №46"], "Поставки №46–47", 'style="width:180px"')}
          </div>
          <div class="table-wrap"><table class="table">
            <thead><tr><th>Вагон</th><th>Поставка</th><th>Пшеница</th>${head}<th>Оценка</th><th>Кто, когда</th><th></th></tr></thead>
            <tbody>${body}</tbody>
          </table></div>
          <div class="card-foot small muted row" style="gap:16px"><span>Нормы — для пшеницы 3 класса, настраиваются в справочнике.</span><span><span class="tag" style="background:var(--bad-bg);color:var(--bad)">красным</span> вне нормы</span><span><span class="tag" style="background:var(--warn-bg);color:var(--warn)">жёлтым</span> отличается от паспорта больше допуска</span></div>
        </div>`;
    },
  };

  /* ---------- Wagon analysis form (tablet) ---------- */
  App.screens["lab-wagon"] = {
    title: "Анализ вагона",
    crumb: (w) => `Анализ вагона ${w || "94051233"}`,
    render(w) {
      const r = DB.wagonLab.find((x) => x.wagon === (w || "94051233")) || DB.wagonLab[2];
      const sh = U.ship(r.ship), sp = U.spec(sh.spec), sup = U.supplier(U.contract(sp.contract).supplier);
      const wag = (DB.wagons[sh.no] || []).find((x) => x.no === r.wagon) || {};
      const vals = r.lab || r.inProgress || {};
      const siblings = DB.wagonLab.filter((x) => x.ship === r.ship);
      const st = U.labStatus(r);
      const rows = IND.map((ind) => {
        const v = vals[ind.key];
        return `<tr data-key="${ind.key}">
          <td><div class="strong">${ind.name}</div><div class="xs muted">${ind.unit}</div></td>
          <td class="num">${U.normText(ind.norm, ind.dec)}</td>
          <td class="num">${U.fmt(r.passport[ind.key], ind.dec)}</td>
          <td style="width:170px">${U.input(v === "" || v === undefined ? "" : U.fmt(v, ind.dec), { num: true, attrs: `data-ind="${ind.key}" inputmode="decimal" style="font-size:var(--fs-lg);font-weight:600"`, placeholder: "внесите" })}</td>
          <td class="num" data-diff></td>
          <td data-eval></td></tr>`;
      }).join("");
      return `
        ${U.pageHead({ title: `Анализ вагона ${r.wagon}`, chips: U.badge(st.label, st.kind), note: "new", sub: `Поставка №${sh.no} · ${sup.name} · ${DB.wheat[sp.product].name} · паспорт ${wag.passport || "—"} · вес по документам ${wag.kg ? U.kg(wag.kg) : "—"}` })}
        <div class="row" style="margin-bottom:14px">
          <span class="small muted">Вагоны поставки №${sh.no}:</span>
          ${siblings.map((x) => { const s = U.labStatus(x); return `<a class="chip-filter ${x.wagon === r.wagon ? "on" : ""}" href="#/lab-wagon/${x.wagon}"><span class="dot ${s.kind === "accent" ? "accent" : s.kind}"></span>${x.wagon}</a>`; }).join("")}
        </div>
        <div class="main-side">
          <div class="card">
            <div class="card-head"><h3>Показатели</h3><span class="sub">норма для ${DB.wheat[sp.product].short.replace("класс", "класса")}</span></div>
            <div class="table-wrap"><table class="table">
              <thead><tr><th>Показатель</th><th class="num">Норма</th><th class="num">Паспорт поставщика</th><th>Наш замер</th><th class="num">Разница</th><th>Оценка</th></tr></thead>
              <tbody>${rows}</tbody>
            </table></div>
          </div>
          <div class="stack">
            <div class="card"><div class="card-head"><h3>Итог</h3></div><div class="card-body" id="lw-total"></div></div>
            <div class="card"><div class="card-body">
              <div class="form-grid cols-2">
                ${U.field("Проба отобрана", U.input("28.11.2026 09:30"))}
                ${U.field("Номер пробы", U.input("П-" + r.wagon.slice(-4)))}
                ${U.field("Комментарий", `<textarea class="textarea" placeholder="Например: запах нормальный, заражённость не обнаружена"></textarea>`, { span: "all" })}
              </div>
              <div class="stack" style="gap:10px;margin-top:14px">
                ${U.btn("Сохранить анализ", { kind: "primary", size: "lg", icon: "check", attrs: `style="width:100%" data-toast="Прототип: анализ сохранён. Оператор и директор увидят его в поставке и в своде."` })}
                ${U.btn("Следующий вагон →", { size: "lg", href: "#/lab-wagon/94051234", attrs: 'style="width:100%"' })}
              </div>
            </div></div>
          </div>
        </div>`;
    },
    mount(root, w) {
      const r = DB.wagonLab.find((x) => x.wagon === (w || "94051233")) || DB.wagonLab[2];
      const parse = (v) => (String(v).trim() === "" ? null : parseFloat(String(v).replace(/[\s ]/g, "").replace(",", ".")));
      const upd = () => {
        let bad = 0, drift = 0, empty = 0;
        IND.forEach((ind) => {
          const tr = root.querySelector(`tr[data-key="${ind.key}"]`);
          const input = tr.querySelector("input");
          const v = parse(input.value);
          const p = r.passport[ind.key];
          input.classList.remove("bad", "warn", "ok");
          if (v === null || isNaN(v)) {
            empty++;
            tr.querySelector("[data-diff]").textContent = "—";
            tr.querySelector("[data-eval]").innerHTML = U.badge("Не внесено", "");
            return;
          }
          const d = v - p;
          tr.querySelector("[data-diff]").textContent = (d > 0 ? "+" : d < 0 ? "−" : "") + U.fmt(Math.abs(d), ind.dec);
          if (!U.inNorm(ind.norm, v)) { bad++; input.classList.add("bad"); tr.querySelector("[data-eval]").innerHTML = U.badge("Вне нормы", "bad"); }
          else if (Math.abs(d) > U.passportTolerance[ind.key]) { drift++; input.classList.add("warn"); tr.querySelector("[data-eval]").innerHTML = U.badge("Отличается от паспорта", "warn"); }
          else { input.classList.add("ok"); tr.querySelector("[data-eval]").innerHTML = U.badge("В норме", "ok"); }
        });
        const total = root.querySelector("#lw-total");
        const status = bad ? U.badge("Ниже нормы", "bad") : drift ? U.badge("Расхождение с паспортом", "warn") : U.badge("В норме", "ok");
        total.innerHTML = `<div style="font-size:var(--fs-lg)">${status}</div>
          <p class="small muted mt-s">${empty ? `Не внесено показателей: ${empty}. ` : ""}${bad ? "Оператор и директор получат отметку в своде. " : ""}${drift ? "Отличие от паспорта больше допуска — проверьте пробу ещё раз или сообщите оператору." : ""}${!bad && !drift && !empty ? "Все показатели в норме и близки к паспорту." : ""}</p>`;
      };
      root.querySelectorAll("[data-ind]").forEach((i) => i.addEventListener("input", upd));
      upd();
    },
  };

  /* ---------- Flour quality checks ---------- */
  App.screens["lab-flour"] = {
    title: "Контроль качества муки",
    render(param, st) {
      const FI = DB.flourIndicators;
      const rows = DB.flourChecks.map((c) => {
        const s = U.flourStatus(c);
        const norms = DB.flourNorms[c.grade];
        const cells = FI.map((ind) => {
          const v = c.v ? c.v[ind.key] : null;
          const bad = v !== null && !U.inNorm(norms[ind.key], v);
          return `<td class="num ${bad ? "cell-bad" : ""}">${v !== null ? U.fmt(v, ind.dec) : "—"}</td>`;
        }).join("");
        return `<tr><td class="strong">${c.time}</td><td>${U.tag(c.grade, "accent")}</td><td class="small">${c.brands}</td>${cells}<td>${U.badge(s.label, s.kind)}</td><td class="small">${c.decision || '<span class="muted">—</span>'}</td></tr>`;
      }).join("");
      const normRows = Object.entries(DB.flourNorms).map(([g, n]) => `<tr><td>${U.tag(g, "accent")}</td>${FI.map((ind) => `<td class="num">${U.normText(n[ind.key], ind.dec)}</td>`).join("")}</tr>`).join("");
      const canAdd = st.role === "lab" || st.role === "admin";
      return `
        ${U.pageHead({ title: "Контроль качества муки", note: "new", sub: `Пробы в течение смены, ${DB.today}. Лаборант вносит замеры, технолог пишет решение, если есть отклонение.` })}
        <div class="grid g4">
          ${U.kpi({ label: "Проб сегодня", icon: "flask", value: "4", unit: "из 5", sub: "следующая — 14:00" })}
          ${U.kpi({ label: "Отклонения", icon: "alert", value: "1", sub: "в/с 12:30: зольность, белизна" })}
          ${U.kpi({ label: "Мука в/с за смену", icon: "factory", value: "40,0", unit: "т", sub: "Барс, Элита, Сонун" })}
          ${U.kpi({ label: "Мука 1 с за смену", icon: "factory", value: "37,5", unit: "т", sub: "Мариям, Тандыр, Дилора, Жания" })}
        </div>
        <div class="main-side mt">
          <div class="stack">
            <div class="card"><div class="card-head"><h3>Пробы за сегодня</h3>${U.select(["28.11.2026", "27.11.2026", "26.11.2026"], "28.11.2026", 'style="width:140px"')}</div>
              <div class="table-wrap"><table class="table">
                <thead><tr><th>Время</th><th>Сорт</th><th>Бренды</th>${FI.map((i) => `<th class="num">${i.name}<div class="xs muted" style="font-weight:400">${i.unit}</div></th>`).join("")}<th>Оценка</th><th>Решение технолога</th></tr></thead>
                <tbody>${rows}</tbody>
              </table></div>
            </div>
            <div class="card"><div class="card-head"><h3>Нормы лаборатории</h3><span class="sub">задаются в справочнике</span></div>
              <div class="table-wrap"><table class="table table-dense"><thead><tr><th>Сорт</th>${FI.map((i) => `<th class="num">${i.name}</th>`).join("")}</tr></thead><tbody>${normRows}</tbody></table></div>
            </div>
          </div>
          <div class="card"><div class="card-head"><h3>${canAdd ? "Новая проба" : "Решение технолога"}</h3></div><div class="card-body">
            ${canAdd ? `
              <div class="stack" style="gap:12px">
                ${U.field("Время пробы", U.input("14:00"))}
                <div class="field"><span class="label">Сорт</span><div class="seg seg-lg"><button class="on" data-seg="vs">в/с</button><button data-seg="1s">1 сорт</button></div></div>
                ${FI.map((i) => U.field(`${i.name}, ${i.unit}`, U.input("", { num: true, attrs: 'inputmode="decimal"', placeholder: U.normText(DB.flourNorms["в/с"][i.key], i.dec) }))).join("")}
                ${U.btn("Сохранить пробу", { kind: "primary", size: "lg", icon: "check", attrs: `style="width:100%" data-toast="Прототип: проба сохранена. При отклонении технолог получит отметку."` })}
              </div>` : `
              <p class="small muted">Проба в/с 12:30: зольность 0,56% и белизна 53 — вне нормы.</p>
              <div class="mt-s">${U.field("Что сделано", `<textarea class="textarea">Поправил отбор на в/с. Повторная проба в 14:00.</textarea>`)}</div>
              <div class="mt-s">${U.btn("Сохранить решение", { kind: "primary", size: "lg", attrs: 'style="width:100%" data-toast="Прототип: решение технолога сохранено к пробе 12:30."' })}</div>`}
          </div></div>
        </div>`;
    },
  };
})();
