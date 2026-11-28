/* Roles, menu sections and screen access.
   A role sees only the sections and screens listed for it here. */
(function () {
  const App = (window.App = window.App || { screens: {} });

  App.roles = {
    director: { name: "Директор", user: "u1", mode: "desktop", home: "dashboard", about: "Смотрит всё, меняет цены, утверждает отмены" },
    operator: { name: "Оператор", user: "u2", mode: "desktop", home: "home", about: "Спецификации, долги и оплаты поставщикам, расходы, может вносить поставки" },
    priemshik: { name: "Приёмщик", user: "u3", mode: "desktop", home: "home", about: "Приёмка поставок: вагоны, вес по документам, таможенные расходы" },
    lab: { name: "Лаборант", user: "u4", mode: "tablet", home: "home", about: "Анализы вагонов и ежедневный контроль муки" },
    tech: { name: "Технолог", user: "u5", mode: "tablet", home: "home", about: "Выпуск за день, остатки готовой продукции, расход пшеницы за месяц" },
    cashier: { name: "Кассир", user: "u6", mode: "desktop", home: "home", about: "Продажи и накладные, касса: приход, расход, сдача в банк" },
    accountant: { name: "Бухгалтер", user: "u7", mode: "desktop", home: "home", about: "Банк: выписки, поступления и списания, конвертация" },
    admin: { name: "Администратор", user: "u8", mode: "desktop", home: "users", about: "Пользователи и права" },
  };
  App.roleOrder = ["director", "operator", "priemshik", "lab", "tech", "cashier", "accountant", "admin"];

  const ALL = Object.keys(App.roles);
  // screen -> roles that can open it
  App.access = {
    home: ALL.filter((r) => r !== "director" && r !== "admin"),
    dashboard: ["director", "admin"],
    svod: ["director", "operator", "priemshik", "accountant", "admin"],
    spec: ["director", "operator", "priemshik", "accountant", "admin"],
    "spec-new": ["operator", "admin"],
    contracts: ["director", "operator", "accountant", "admin"],
    shipments: ["director", "operator", "priemshik", "lab", "accountant", "admin"],
    shipment: ["director", "operator", "priemshik", "admin"],
    lab: ["director", "operator", "priemshik", "lab", "tech", "admin"],
    "lab-wagon": ["director", "lab", "admin"],
    "lab-flour": ["director", "lab", "tech", "admin"],
    "prod-day": ["director", "tech", "admin"],
    "prod-month": ["director", "tech", "accountant", "admin"],
    sales: ["director", "cashier", "accountant", "admin"],
    "sale-new": ["cashier", "admin"],
    waybill: ["director", "cashier", "accountant", "admin"],
    customers: ["director", "cashier", "accountant", "admin"],
    prices: ["director", "cashier", "accountant", "admin"],
    cash: ["director", "cashier", "accountant", "admin"],
    "cash-doc": ["cashier", "admin"],
    bank: ["director", "accountant", "admin"],
    convert: ["operator", "accountant", "admin"],
    "supplier-debts": ["director", "operator", "accountant", "admin"],
    "pay-supplier": ["operator", "accountant", "admin"],
    stock: ["director", "operator", "priemshik", "tech", "cashier", "accountant", "admin"],
    moves: ["director", "operator", "tech", "accountant", "admin"],
    products: ["director", "operator", "accountant", "admin"],
    parties: ["director", "operator", "cashier", "accountant", "admin"],
    "expense-items": ["director", "operator", "accountant", "admin"],
    users: ["director", "admin"],
  };
  App.can = (role, screen) => (App.access[screen] || []).includes(role);

  // Sidebar sections, 1C "Такси" style: a section, then its lists and its "Создать" actions.
  App.sections = [
    { id: "home", label: "Главная", icon: "home", home: true },
    { id: "wheat", label: "Закупка пшеницы", icon: "wheat", items: [["svod", "Свод и спецификации"], ["shipments", "Поставки и вагоны"], ["contracts", "Договоры"]], create: [["spec-new", "Спецификация"], ["shipment", "Поставка"]] },
    { id: "lab", label: "Лаборатория", icon: "flask", items: [["lab", "Анализы вагонов"], ["lab-flour", "Контроль муки"]], create: [["lab-wagon", "Анализ вагона"]] },
    { id: "prod", label: "Производство", icon: "factory", items: [["prod-day", "Выпуск за день"], ["prod-month", "Выход муки за месяц"]] },
    { id: "sales", label: "Продажи", icon: "cart", items: [["sales", "Продажи и отгрузки"], ["customers", "Покупатели и долги"], ["prices", "Цены"]], create: [["sale-new", "Продажа"]] },
    { id: "cash", label: "Касса", icon: "cash", items: [["cash", "Кассовая книга"]], create: [["cash-doc", "Приход / расход"]] },
    { id: "bank", label: "Банк", icon: "bank", items: [["bank", "Выписки банка"], ["convert", "Конвертация валют"]] },
    { id: "fin", label: "Расчёты с поставщиками", icon: "wallet", items: [["supplier-debts", "Долги и авансы"]], create: [["pay-supplier", "Оплата поставщику"]] },
    { id: "stock", label: "Склад", icon: "box", items: [["stock", "Остатки"], ["moves", "Движения"]] },
    { id: "dirs", label: "Справочники", icon: "book", items: [["products", "Номенклатура"], ["parties", "Контрагенты"], ["expense-items", "Статьи расходов"]] },
    { id: "admin", label: "Администрирование", icon: "users", items: [["users", "Пользователи и права"]] },
  ];

  // Which section a screen belongs to (for the active menu item and breadcrumbs)
  App.sectionOf = {
    home: "home", dashboard: "home",
    svod: "wheat", spec: "wheat", "spec-new": "wheat", contracts: "wheat", shipments: "wheat", shipment: "wheat",
    lab: "lab", "lab-wagon": "lab", "lab-flour": "lab",
    "prod-day": "prod", "prod-month": "prod",
    sales: "sales", "sale-new": "sales", waybill: "sales", customers: "sales", prices: "sales",
    cash: "cash", "cash-doc": "cash",
    bank: "bank", convert: "bank",
    "supplier-debts": "fin", "pay-supplier": "fin",
    stock: "stock", moves: "stock",
    products: "dirs", parties: "dirs", "expense-items": "dirs",
    users: "admin",
  };

  /* Permission matrix shown on the users screen.
     Levels: 0 нет · 1 смотрит · 2 вводит · 3 проводит · 4 отменяет проведённое */
  App.permAreas = [
    ["Договоры и спецификации", { director: 1, operator: 4, priemshik: 1, accountant: 1, admin: 4 }],
    ["Поставки и вагоны", { director: 1, operator: 3, priemshik: 3, lab: 1, accountant: 1, admin: 4 }],
    ["Расходы по поставке", { director: 1, operator: 3, priemshik: 2, accountant: 3, admin: 4 }],
    ["Анализ вагонов", { director: 1, operator: 1, priemshik: 1, lab: 3, tech: 1, admin: 4 }],
    ["Контроль муки", { director: 1, lab: 3, tech: 2, admin: 4 }],
    ["Выпуск и остатки цеха", { director: 1, tech: 3, lab: 1, accountant: 1, admin: 4 }],
    ["Расход пшеницы за месяц", { director: 4, tech: 3, accountant: 1, admin: 4 }],
    ["Продажи и накладные", { director: 4, cashier: 3, accountant: 1, admin: 4 }],
    ["Цены", { director: 3, cashier: 1, accountant: 1, admin: 4 }],
    ["Касса", { director: 4, cashier: 3, accountant: 1, admin: 4 }],
    ["Банк и выписки", { director: 1, accountant: 3, operator: 1, admin: 4 }],
    ["Оплата поставщикам", { director: 4, operator: 3, accountant: 3, admin: 4 }],
    ["Склад: остатки", { director: 1, operator: 1, priemshik: 1, tech: 1, cashier: 1, accountant: 1, admin: 1 }],
    ["Справочники", { director: 1, operator: 2, accountant: 2, admin: 3 }],
    ["Пользователи и права", { director: 1, admin: 3 }],
  ];
  App.permExtra = [
    ["Видит суммы денег и цены закупки", { director: 1, operator: 1, priemshik: 1, accountant: 1, cashier: 0, lab: 0, tech: 0, admin: 1 }],
    ["Меняет цену в продаже", { director: 1, cashier: 0, admin: 1 }],
    ["Продаёт в долг сверх ориентира", { director: 1, cashier: 0, admin: 1 }],
    ["Доступные кассы и счета", { director: "все", operator: "Мбанк RUB, Оптима USD", cashier: "Касса", accountant: "все банки", admin: "все" }],
  ];
})();
