/* Directories and administration: products (brand × bag size), users and permissions. */
(function () {
  const App = window.App, DB = window.DB, U = window.U;

  /* ---------- Products ---------- */
  App.screens.products = {
    title: "Номенклатура",
    render() {
      const sizes = [5, 10, 25, 50];
      const matrix = DB.brands.map((b) => `<tr>
          <td><span class="strong">${b.name}</span> ${U.tag(b.grade === "в/с" ? "высший сорт" : "первый сорт", "accent")}</td>
          ${sizes.map((kg) => {
            const st = b.sizes[kg];
            const p = DB.products.find((x) => x.brand === b.name && x.kg === kg);
            if (st === "on") return `<td class="${b.name === "Барс" && kg === 50 ? "cell-ok" : ""}" style="${b.name === "Барс" && kg === 50 ? "background:var(--row-selected)" : ""}"><span class="strong">${U.icon("check", "i-sm")} в продаже</span><div class="xs muted">${p ? U.fmt(p.price) + " сом · " + U.fmt(p.stock) + " меш." : ""}</div></td>`;
            if (st === "plan") return `<td>${U.badge("планируется", "warn")}</td>`;
            return `<td><button class="btn btn-ghost btn-sm" title="Добавить фасовку">${U.icon("plus", "i-sm")}</button></td>`;
          }).join("")}</tr>`).join("");
      const by = DB.byproducts.map((p) => `<tr><td class="strong">${p.name}</td><td>Готовая продукция</td><td>кг</td><td>${p.bagKg ? "мешок " + p.bagKg + " кг" : "навалом"}</td><td class="small muted">${p.note}</td></tr>`).join("");
      return `
        ${U.pageHead({ title: "Номенклатура", note: "improved", sub: "Мука: бренд × фасовка. Каждая фасовка — отдельный товар со своим пустым мешком, который списывается при выпуске.", actions: `${U.btn("Бренд", { kind: "primary", icon: "plus" })}${U.btn("Товар", { icon: "plus" })}` })}
        <div class="main-side">
          <div class="stack">
            <div class="card"><div class="card-head"><h3>Мука — бренды и фасовки</h3><span class="sub">${DB.products.length} товаров в продаже, 2 планируются</span></div>
              <div class="table-wrap"><table class="table">
                <thead><tr><th>Бренд</th>${sizes.map((s) => `<th>${s} кг</th>`).join("")}</tr></thead>
                <tbody>${matrix}</tbody>
              </table></div>
            </div>
            <div class="card"><div class="card-head"><h3>Отруби и отходы помола</h3></div>
              <div class="table-wrap"><table class="table"><thead><tr><th>Товар</th><th>Тип</th><th>Единица</th><th>Упаковка</th><th>Заметка</th></tr></thead><tbody>${by}</tbody></table></div>
            </div>
            <div class="card"><div class="card-head"><h3>Сырьё и тара</h3></div>
              <div class="table-wrap"><table class="table"><thead><tr><th>Товар</th><th>Тип</th><th>Единица</th><th>Как покупается</th></tr></thead><tbody>
                <tr><td class="strong">Пшеница 3 класс</td><td>Зерно</td><td>кг</td><td>по договору, спецификациями, вагонами</td></tr>
                <tr><td class="strong">Пшеница 4 класс</td><td>Зерно</td><td>кг</td><td>по договору, спецификациями, вагонами</td></tr>
                <tr><td class="strong">Мешки и пакеты с брендом</td><td>Тара</td><td>шт</td><td>обычным заказом, ${DB.sacks.length} видов</td></tr>
              </tbody></table></div>
            </div>
          </div>
          <div class="card"><div class="card-head"><h3>Барс, высший сорт, 50 кг</h3>${U.badge("В продаже", "ok")}</div><div class="card-body">
            <div class="form-grid cols-2">
              ${U.field("Название", U.input("Мука «Барс» в/с 50 кг"), { span: "all" })}
              ${U.field("Код", U.input("FLOUR-BARS-VS-50", { readonly: true }))}
              ${U.field("Тип", U.input("Готовая продукция", { readonly: true }))}
              ${U.field("Бренд", U.select(DB.brands.map((b) => b.name), "Барс"))}
              ${U.field("Сорт", U.select(["высший", "первый"], "высший"))}
              ${U.field("Единица", U.input("мешок", { readonly: true }))}
              ${U.field("Масса мешка", U.withAddon(U.input("50", { num: true, readonly: true }), "кг"))}
              ${U.field("Пустой мешок", U.select(DB.sacks.map((s) => s.name), "Мешок «Барс» 50 кг"), { span: "all" })}
            </div>
            <div class="mt">${U.alert("info", "После первого движения фасовку, массу и мешок менять нельзя: новая фасовка — новый товар. Название и бренд менять можно.")}</div>
          </div></div>
        </div>`;
    },
  };

  App.placeholder("parties", "Контрагенты", "/parties/", ["Поставщики, покупатели и сотрудники в одном списке; у одной карточки может быть несколько ролей", "Нельзя отключить, пока открыт долг или аванс", "Новое для продаж: телефон, рынок, ориентир по долгу покупателя"]);
  App.placeholder("expense-items", "Статьи расходов", "/directories/expenses/", ["Статьи для расходов кассы, банка и расходов поставки", "Создание, правка и отключение статьи", `Предлагаемый список для кассы: ${DB.expenseItems.join(", ")}`]);

  /* ---------- Users and permissions ---------- */
  App.screens.users = {
    title: "Пользователи и права",
    render(param, st) {
      const roles = App.roleOrder;
      const lvl = ["—", "смотрит", "вводит", "проводит", "отменяет"];
      const cell = (v) => {
        if (typeof v === "string") return `<td class="small">${v}</td>`;
        if (!v) return `<td class="muted center">—</td>`;
        return `<td class="center">${U.tag(lvl[v], v >= 2 ? "accent" : "")}</td>`;
      };
      const yes = (v) => (v === 1 ? `<td class="center cell-ok">${U.icon("check", "i-sm")}</td>` : v === 0 ? `<td class="center muted">—</td>` : v ? `<td class="small">${v}</td>` : `<td class="center muted">—</td>`);
      const users = DB.users.map((u) => `<tr class="${u.role === "cashier" ? "selected" : ""}">
          <td><span class="row" style="flex-wrap:nowrap"><span class="avatar">${u.name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2)}</span><span class="strong">${u.name}</span></span></td>
          <td class="small muted">${u.login}</td><td>${U.tag(App.roles[u.role].name, "accent")}</td>
          <td class="small">${App.roles[u.role].about}</td>
          <td class="small nowrap">${u.last}</td><td>${U.badge("Активен", "ok")}</td>
          <td>${st.role === "admin" ? U.btn("Изменить", { size: "sm" }) : ""}</td></tr>`).join("");
      const matrix = App.permAreas.map(([area, m]) => `<tr><td class="strong">${area}</td>${roles.map((r) => cell(m[r] || 0)).join("")}</tr>`).join("");
      const extra = App.permExtra.map(([area, m]) => `<tr><td>${area}</td>${roles.map((r) => yes(m[r])).join("")}</tr>`).join("");
      return `
        ${U.pageHead({ title: "Пользователи и права", note: "new", sub: "Роль задаёт, какие разделы человек видит и что может делать. Права можно уточнить для одного сотрудника.", actions: st.role === "admin" ? `${U.btn("Сотрудник", { kind: "primary", icon: "plus" })}${U.btn("Роль", { icon: "plus" })}` : "" })}
        <div class="card"><div class="card-head"><h3>Сотрудники</h3><span class="sub">${DB.users.length} учётных записей</span></div>
          <div class="table-wrap"><table class="table">
            <thead><tr><th>Сотрудник</th><th>Логин</th><th>Роль</th><th>Что делает</th><th>Последний вход</th><th>Состояние</th><th></th></tr></thead>
            <tbody>${users}</tbody>
          </table></div>
        </div>
        <div class="card mt"><div class="card-head"><h3>Права ролей</h3>
          <div class="legend"><span>${U.tag("смотрит")} только просмотр</span><span>${U.tag("вводит", "accent")} создаёт черновики</span><span>${U.tag("проводит", "accent")} проводит документы</span><span>${U.tag("отменяет", "accent")} отменяет проведённое</span></div></div>
          <div class="table-wrap"><table class="table table-dense">
            <thead><tr><th>Раздел</th>${roles.map((r) => `<th class="center">${App.roles[r].name}</th>`).join("")}</tr></thead>
            <tbody>${matrix}<tr class="group"><td colspan="${roles.length + 1}">Дополнительные права</td></tr>${extra}</tbody>
          </table></div>
          <div class="card-foot small muted">Сейчас в системе один уровень доступа (группа «boss» и суперпользователь). Роли и эта таблица — новое. Отмену проведённых документов предлагается оставить директору и тем, кто их проводит.</div>
        </div>`;
    },
  };
})();
