/* Fake but consistent data for the prototype.
   Every name, number and document here is invented. Totals are computed
   from the rows below so the same shipment, wagon, sale and customer show
   the same figures on every screen. */
(function () {
  const DB = {};
  window.DB = DB;

  DB.today = "28.11.2026";
  DB.todayLong = "Сб, 28 ноября 2026";
  DB.org = "ОсОО «Мариам-Ош»";
  DB.orgAddress = "Кыргызстан, г. Ош, ул. Мельничная, 1";

  /* ---------- People (users of the system) ---------- */
  DB.users = [
    { id: "u1", name: "Абдраимов К.", role: "director", login: "k.abdraimov", last: "28.11 08:05", active: true },
    { id: "u2", name: "Садыкова А.", role: "operator", login: "a.sadykova", last: "28.11 08:40", active: true },
    { id: "u3", name: "Токтогулов Э.", role: "priemshik", login: "e.toktogulov", last: "28.11 07:55", active: true },
    { id: "u4", name: "Исакова Н.", role: "lab", login: "n.isakova", last: "28.11 08:10", active: true },
    { id: "u5", name: "Мамытов Р.", role: "tech", login: "r.mamytov", last: "28.11 07:30", active: true },
    { id: "u6", name: "Осмонов Д.", role: "cashier", login: "d.osmonov", last: "28.11 08:20", active: true },
    { id: "u7", name: "Жолдошева Ч.", role: "accountant", login: "ch.zholdosheva", last: "27.11 18:02", active: true },
    { id: "u8", name: "Администратор", role: "admin", login: "admin", last: "26.11 16:45", active: true },
  ];

  /* ---------- Wheat purchasing ---------- */
  DB.suppliers = [
    { id: "s1", name: "ТОО «Степной Колос»", country: "Казахстан" },
    { id: "s2", name: "ТОО «Нива-Есиль»", country: "Казахстан" },
    { id: "s3", name: "ООО «Алтай Нива»", country: "Россия" },
  ];

  // Delivery terms: where the supplier's responsibility ends. Our side costs start there.
  DB.terms = {
    factory: { name: "До завода", full: "До завода (станция Ош / Жалал-Абад)", ours: "Наши расходы: разгрузка, фитоконтроль" },
    border: { name: "До границы КР", full: "До границы Кыргызстана (ст. Кара-Суу)", ours: "Наши расходы: ЖД тариф по КР, таможня, разгрузка" },
    uz: { name: "До Узбекистана", full: "До Узбекистана (ст. Келес)", ours: "Наши расходы: транзит по Узбекистану, ЖД тариф по КР, таможня, разгрузка" },
  };

  DB.wheat = {
    w3: { name: "Пшеница 3 класс", short: "3 класс" },
    w4: { name: "Пшеница 4 класс", short: "4 класс" },
  };

  DB.contracts = [
    { id: "c1", no: "KZ-2026/07", supplier: "s1", date: "15.08.2026", cur: "RUB", term: "factory", volumeT: 3500, until: "31.03.2027", payTerms: "10 банковских дней после прибытия" },
    { id: "c2", no: "NE-14/2026", supplier: "s2", date: "02.09.2026", cur: "USD", term: "border", volumeT: 2000, until: "28.02.2027", payTerms: "Предоплата 30%, остаток после прибытия" },
    { id: "c3", no: "AN-2026/03", supplier: "s3", date: "20.09.2026", cur: "RUB", term: "uz", volumeT: 1300, until: "31.01.2027", payTerms: "Предоплата 20%, остаток 5 дней после прибытия" },
  ];

  // rate = average KGS per 1 unit of currency for this specification's payments (like "средний курс за партию" in the свод)
  DB.specs = [
    { id: "sp1", contract: "c1", no: "1", date: "18.08.2026", product: "w3", planKg: 1400000, price: 19.6, tol: 2, status: "COMPLETED", dest: "Ош", rate: 1.119 },
    { id: "sp2", contract: "c1", no: "2", date: "10.09.2026", product: "w3", planKg: 1050000, price: 19.9, tol: 2, status: "COMPLETED", dest: "Ош", rate: 1.124 },
    { id: "sp3", contract: "c1", no: "3", date: "27.10.2026", product: "w3", planKg: 700000, price: 20.4, tol: 2, status: "IN_PROGRESS", dest: "Ош", rate: 1.128 },
    { id: "sp4", contract: "c2", no: "1", date: "05.09.2026", product: "w4", planKg: 1260000, price: 0.236, tol: 3, status: "IN_PROGRESS", dest: "Жалал-Абад", rate: 87.4 },
    { id: "sp5", contract: "c3", no: "1", date: "25.09.2026", product: "w3", planKg: 630000, price: 18.75, tol: 2, status: "IN_PROGRESS", dest: "Ош", rate: 1.135 },
  ];

  // Supplier payments allocated to specifications (in the contract currency).
  DB.supplierPayments = [
    { date: "08.09.2026", doc: "MON-000212", spec: "sp1", amount: 12000000, account: "Мбанк RUB" },
    { date: "16.10.2026", doc: "MON-000287", spec: "sp1", amount: 15395900, account: "Мбанк RUB" },
    { date: "30.09.2026", doc: "MON-000251", spec: "sp2", amount: 5544140, account: "Мбанк RUB" },
    { date: "11.11.2026", doc: "MON-000331", spec: "sp2", amount: 15257330, account: "Мбанк RUB" },
    { date: "20.11.2026", doc: "MON-000352", spec: "sp3", amount: 3500000, account: "Мбанк RUB" },
    { date: "12.09.2026", doc: "MON-000219", spec: "sp4", amount: 80000, account: "Оптима USD" },
    { date: "18.11.2026", doc: "MON-000347", spec: "sp4", amount: 80000, account: "Оптима USD" },
    { date: "29.09.2026", doc: "MON-000248", spec: "sp5", amount: 2362500, account: "Мбанк RUB", note: "Предоплата 20%" },
    { date: "10.11.2026", doc: "MON-000329", spec: "sp5", amount: 3000000, account: "Мбанк RUB" },
  ];

  // Shipments (поставки). status: POSTED = принята, DRAFT = черновик (в пути или прибыла, ещё не проведена).
  DB.shipments = [
    { no: 36, spec: "sp1", from: "Есиль", to: "Ош", dep: "25.08.2026", arr: "06.09.2026", wagons: 4, kg: 279200, status: "POSTED" },
    { no: 37, spec: "sp1", from: "Атбасар", to: "Ош", dep: "03.09.2026", arr: "15.09.2026", wagons: 5, kg: 349850, status: "POSTED" },
    { no: 38, spec: "sp2", from: "Атбасар", to: "Ош", dep: "14.09.2026", arr: "27.09.2026", wagons: 4, kg: 278600, status: "POSTED" },
    { no: 39, spec: "sp1", from: "Есиль", to: "Ош", dep: "20.09.2026", arr: "02.10.2026", wagons: 6, kg: 419100, status: "POSTED" },
    { no: 40, spec: "sp1", from: "Атбасар", to: "Ош", dep: "01.10.2026", arr: "13.10.2026", wagons: 5, kg: 349600, status: "POSTED" },
    { no: 41, spec: "sp2", from: "Есиль", to: "Ош", dep: "02.10.2026", arr: "16.10.2026", wagons: 3, kg: 210300, status: "POSTED" },
    { no: 42, spec: "sp4", from: "Кокшетау-1", to: "Жалал-Абад", dep: "08.10.2026", arr: "23.10.2026", wagons: 5, kg: 348900, status: "POSTED" },
    { no: 43, spec: "sp5", from: "Рубцовск", to: "Ош", dep: "12.10.2026", arr: "03.11.2026", wagons: 4, kg: 278400, status: "POSTED" },
    { no: 44, spec: "sp2", from: "Есиль", to: "Ош", dep: "22.10.2026", arr: "05.11.2026", wagons: 8, kg: 556400, status: "POSTED" },
    { no: 45, spec: "sp4", from: "Кокшетау-1", to: "Жалал-Абад", dep: "28.10.2026", arr: "12.11.2026", wagons: 6, kg: 417900, status: "POSTED" },
    { no: 46, spec: "sp3", from: "Атбасар", to: "Ош", dep: "06.11.2026", arr: "19.11.2026", wagons: 5, kg: 349600, status: "POSTED", gtd: "41713/191126/0045102" },
    { no: 47, spec: "sp3", from: "Есиль", to: "Ош", dep: "12.11.2026", arr: "26.11.2026", wagons: 5, kg: 348650, status: "DRAFT", gtd: "41713/261126/0045821" },
    { no: 48, spec: "sp5", from: "Рубцовск", to: "Ош", dep: "15.11.2026", arr: "", wagons: 4, kg: 276000, status: "DRAFT", eta: "02.12.2026" },
    { no: 49, spec: "sp4", from: "Петропавловск", to: "Жалал-Абад", dep: "18.11.2026", arr: "", wagons: 6, kg: 419400, status: "DRAFT", eta: "04.12.2026" },
  ];

  // Wagon details for the shipments shown in detail.
  DB.wagons = {
    46: [
      { no: "94050811", smgs: "30551871", kg: 69900, passport: "ПК-1183" },
      { no: "94050812", smgs: "30551872", kg: 70200, passport: "ПК-1184" },
      { no: "94050813", smgs: "30551873", kg: 69700, passport: "ПК-1185" },
      { no: "94050814", smgs: "30551874", kg: 70100, passport: "ПК-1186" },
      { no: "94050815", smgs: "30551875", kg: 69700, passport: "ПК-1187" },
    ],
    47: [
      { no: "94051231", smgs: "30558410", kg: 69800, passport: "ПК-1241" },
      { no: "94051232", smgs: "30558411", kg: 70150, passport: "ПК-1242" },
      { no: "94051233", smgs: "30558412", kg: 69400, passport: "ПК-1243" },
      { no: "94051234", smgs: "30558413", kg: 69950, passport: "ПК-1244" },
      { no: "94051235", smgs: "30558414", kg: 69350, passport: "ПК-1245" },
    ],
  };

  // Side costs (боковые) per shipment. amount in cur.
  DB.shipmentExpenses = [
    { ship: 36, item: "Разгрузка вагонов", amount: 21600, cur: "KGS", paidFrom: "Касса" },
    { ship: 37, item: "Разгрузка вагонов", amount: 27000, cur: "KGS", paidFrom: "Касса" },
    { ship: 39, item: "Разгрузка вагонов", amount: 32400, cur: "KGS", paidFrom: "Касса" },
    { ship: 40, item: "Разгрузка вагонов", amount: 27000, cur: "KGS", paidFrom: "Касса" },
    { ship: 36, item: "Фитосанитарный контроль", amount: 24000, cur: "KGS", paidFrom: "Мбанк KGS" },
    { ship: 38, item: "Разгрузка вагонов", amount: 22000, cur: "KGS", paidFrom: "Касса" },
    { ship: 41, item: "Разгрузка вагонов", amount: 16500, cur: "KGS", paidFrom: "Касса" },
    { ship: 44, item: "Разгрузка вагонов", amount: 44000, cur: "KGS", paidFrom: "Касса" },
    { ship: 44, item: "Фитосанитарный контроль", amount: 18000, cur: "KGS", paidFrom: "Мбанк KGS" },
    { ship: 42, item: "ЖД тариф по КР", amount: 80000, cur: "KGS", paidFrom: "Мбанк KGS" },
    { ship: 42, item: "Таможенное оформление", amount: 32000, cur: "KGS", paidFrom: "Подотчёт: Токтогулов Э." },
    { ship: 42, item: "Разгрузка вагонов", amount: 28000, cur: "KGS", paidFrom: "Касса" },
    { ship: 45, item: "ЖД тариф по КР", amount: 96000, cur: "KGS", paidFrom: "Мбанк KGS" },
    { ship: 45, item: "Таможенное оформление", amount: 38500, cur: "KGS", paidFrom: "Подотчёт: Токтогулов Э." },
    { ship: 45, item: "Разгрузка вагонов", amount: 33600, cur: "KGS", paidFrom: "Касса" },
    { ship: 43, item: "ЖД тариф по Узбекистану", amount: 2480, cur: "USD", paidFrom: "Оптима USD" },
    { ship: 43, item: "ЖД тариф по КР", amount: 64000, cur: "KGS", paidFrom: "Мбанк KGS" },
    { ship: 43, item: "Таможенное оформление", amount: 31000, cur: "KGS", paidFrom: "Подотчёт: Токтогулов Э." },
    { ship: 43, item: "Разгрузка вагонов", amount: 22400, cur: "KGS", paidFrom: "Касса" },
    { ship: 46, item: "Разгрузка вагонов", amount: 28000, cur: "KGS", paidFrom: "Касса", doc: "РКО-001842 от 20.11" },
    { ship: 46, item: "Фитосанитарный контроль", amount: 6000, cur: "KGS", paidFrom: "Подотчёт: Токтогулов Э.", doc: "АО-000118 от 20.11" },
    { ship: 47, item: "Разгрузка вагонов", amount: 28000, cur: "KGS", paidFrom: "Касса", doc: "РКО-001907 от 28.11" },
    { ship: 47, item: "Фитосанитарный контроль", amount: 6000, cur: "KGS", paidFrom: "Подотчёт: Токтогулов Э.", doc: "черновик" },
    { ship: 48, item: "ЖД тариф по Узбекистану", amount: 2460, cur: "USD", paidFrom: "Оптима USD", doc: "MON-000350 от 20.11" },
  ];
  DB.usdRate = 87.45; // KGS per USD, used only to show USD side costs in som

  /* ---------- Laboratory ---------- */
  DB.wheatIndicators = [
    { key: "moist", name: "Влажность", unit: "%", norm: { max: 14.0 }, dec: 1 },
    { key: "weed", name: "Сорная примесь", unit: "%", norm: { max: 2.0 }, dec: 1 },
    { key: "grain", name: "Зерновая примесь", unit: "%", norm: { max: 5.0 }, dec: 1 },
    { key: "nature", name: "Натура", unit: "г/л", norm: { min: 730 }, dec: 0 },
    { key: "vitr", name: "Стекловидность", unit: "%", norm: { min: 40 }, dec: 0 },
    { key: "gluten", name: "Клейковина", unit: "%", norm: { min: 23.0 }, dec: 1 },
    { key: "idk", name: "Качество клейковины (ИДК)", unit: "ед.", norm: { min: 45, max: 100 }, dec: 0 },
  ];

  // passport = supplier's quality certificate, lab = our measurement (null = not done yet)
  DB.wagonLab = [
    { wagon: "94051231", ship: 47, passport: { moist: 13.1, weed: 0.8, grain: 2.0, nature: 768, vitr: 54, gluten: 25.2, idk: 74 }, lab: { moist: 13.4, weed: 0.9, grain: 2.2, nature: 764, vitr: 52, gluten: 24.6, idk: 77 }, by: "Исакова Н.", at: "27.11 10:20" },
    { wagon: "94051232", ship: 47, passport: { moist: 12.9, weed: 0.7, grain: 1.9, nature: 770, vitr: 55, gluten: 25.6, idk: 72 }, lab: { moist: 13.6, weed: 1.4, grain: 2.6, nature: 752, vitr: 48, gluten: 23.9, idk: 81 }, by: "Исакова Н.", at: "27.11 11:05" },
    { wagon: "94051233", ship: 47, passport: { moist: 13.2, weed: 0.9, grain: 2.1, nature: 765, vitr: 52, gluten: 24.5, idk: 78 }, lab: null, inProgress: { moist: 13.6, weed: 1.1, grain: 2.4, nature: 758, vitr: 50, gluten: 23.1, idk: "" } },
    { wagon: "94051234", ship: 47, passport: { moist: 13.0, weed: 0.8, grain: 2.0, nature: 767, vitr: 53, gluten: 25.0, idk: 75 }, lab: null },
    { wagon: "94051235", ship: 47, passport: { moist: 13.3, weed: 1.0, grain: 2.2, nature: 762, vitr: 51, gluten: 24.4, idk: 79 }, lab: null },
    { wagon: "94050811", ship: 46, passport: { moist: 13.0, weed: 0.9, grain: 2.3, nature: 762, vitr: 50, gluten: 24.8, idk: 76 }, lab: { moist: 13.3, weed: 1.0, grain: 2.4, nature: 759, vitr: 49, gluten: 24.3, idk: 78 }, by: "Исакова Н.", at: "20.11 09:40" },
    { wagon: "94050812", ship: 46, passport: { moist: 12.8, weed: 0.8, grain: 2.1, nature: 766, vitr: 52, gluten: 25.1, idk: 73 }, lab: { moist: 13.0, weed: 0.9, grain: 2.3, nature: 763, vitr: 51, gluten: 24.7, idk: 75 }, by: "Исакова Н.", at: "20.11 10:15" },
    { wagon: "94050813", ship: 46, passport: { moist: 13.1, weed: 0.9, grain: 2.2, nature: 760, vitr: 49, gluten: 24.0, idk: 80 }, lab: { moist: 13.9, weed: 1.6, grain: 3.1, nature: 741, vitr: 44, gluten: 21.8, idk: 88 }, by: "Исакова Н.", at: "20.11 11:00" },
    { wagon: "94050814", ship: 46, passport: { moist: 12.9, weed: 0.8, grain: 2.0, nature: 768, vitr: 53, gluten: 25.3, idk: 72 }, lab: { moist: 13.1, weed: 0.9, grain: 2.1, nature: 765, vitr: 52, gluten: 25.0, idk: 74 }, by: "Исакова Н.", at: "20.11 11:40" },
    { wagon: "94050815", ship: 46, passport: { moist: 13.0, weed: 0.9, grain: 2.1, nature: 764, vitr: 51, gluten: 24.9, idk: 75 }, lab: { moist: 13.2, weed: 1.0, grain: 2.3, nature: 761, vitr: 50, gluten: 24.5, idk: 77 }, by: "Исакова Н.", at: "20.11 12:20" },
  ];

  DB.flourIndicators = [
    { key: "moist", name: "Влажность", unit: "%", dec: 1 },
    { key: "ash", name: "Зольность", unit: "%", dec: 2 },
    { key: "white", name: "Белизна", unit: "ед. РЗ-БПЛ", dec: 0 },
    { key: "gluten", name: "Клейковина", unit: "%", dec: 1 },
    { key: "idk", name: "ИДК", unit: "ед.", dec: 0 },
  ];
  DB.flourNorms = {
    "в/с": { moist: { max: 15.0 }, ash: { max: 0.55 }, white: { min: 54 }, gluten: { min: 28 }, idk: { min: 45, max: 100 } },
    "1 с": { moist: { max: 15.0 }, ash: { max: 0.75 }, white: { min: 36 }, gluten: { min: 30 }, idk: { min: 45, max: 100 } },
  };
  DB.flourChecks = [
    { time: "08:30", grade: "в/с", brands: "Барс, Элита, Сонун", v: { moist: 14.2, ash: 0.53, white: 55, gluten: 28.6, idk: 72 }, by: "Исакова Н.", decision: "" },
    { time: "08:45", grade: "1 с", brands: "Мариям, Тандыр, Дилора, Жания", v: { moist: 14.3, ash: 0.71, white: 44, gluten: 30.4, idk: 78 }, by: "Исакова Н.", decision: "" },
    { time: "12:30", grade: "в/с", brands: "Барс, Элита, Сонун", v: { moist: 14.6, ash: 0.56, white: 53, gluten: 28.1, idk: 75 }, by: "Исакова Н.", decision: "Технолог: поправил отбор на в/с. Повторная проба в 14:00 (Мамытов Р.)" },
    { time: "12:45", grade: "1 с", brands: "Мариям, Тандыр, Дилора, Жания", v: { moist: 14.4, ash: 0.70, white: 45, gluten: 30.1, idk: 80 }, by: "Исакова Н.", decision: "" },
    { time: "14:00", grade: "в/с", brands: "Барс, Элита, Сонун", v: null, by: "", decision: "Повторная проба" },
  ];

  /* ---------- Products (brands × bag sizes) ---------- */
  DB.brands = [
    { name: "Барс", grade: "в/с", sizes: { 5: "on", 10: "on", 25: "", 50: "on" } },
    { name: "Элита", grade: "в/с", sizes: { 5: "", 10: "", 25: "plan", 50: "on" } },
    { name: "Сонун", grade: "в/с", sizes: { 5: "", 10: "", 25: "", 50: "on" } },
    { name: "Мариям", grade: "1 с", sizes: { 5: "on", 10: "on", 25: "", 50: "on" } },
    { name: "Тандыр", grade: "1 с", sizes: { 5: "", 10: "", 25: "", 50: "on" } },
    { name: "Дилора", grade: "1 с", sizes: { 5: "", 10: "", 25: "plan", 50: "on" } },
    { name: "Жания", grade: "1 с", sizes: { 5: "", 10: "", 25: "", 50: "on" } },
  ];

  // Finished products. price = KGS per bag today (per kg for by-products).
  DB.products = [
    { id: "bars50", brand: "Барс", grade: "в/с", kg: 50, price: 2150, yesterday: 2100, stock: 1240, today: 420 },
    { id: "bars10", brand: "Барс", grade: "в/с", kg: 10, price: 450, yesterday: 450, stock: 860, today: 300 },
    { id: "bars5", brand: "Барс", grade: "в/с", kg: 5, price: 235, yesterday: 235, stock: 1150, today: 400 },
    { id: "elita50", brand: "Элита", grade: "в/с", kg: 50, price: 2250, yesterday: 2200, stock: 310, today: 180 },
    { id: "sonun50", brand: "Сонун", grade: "в/с", kg: 50, price: 2100, yesterday: 2050, stock: 220, today: 100 },
    { id: "mariyam50", brand: "Мариям", grade: "1 с", kg: 50, price: 1950, yesterday: 1950, stock: 980, today: 360 },
    { id: "mariyam10", brand: "Мариям", grade: "1 с", kg: 10, price: 410, yesterday: 410, stock: 540, today: 200 },
    { id: "mariyam5", brand: "Мариям", grade: "1 с", kg: 5, price: 215, yesterday: 215, stock: 620, today: 0 },
    { id: "tandyr50", brand: "Тандыр", grade: "1 с", kg: 50, price: 1900, yesterday: 1900, stock: 260, today: 150 },
    { id: "dilora50", brand: "Дилора", grade: "1 с", kg: 50, price: 1920, yesterday: 1900, stock: 190, today: 120 },
    { id: "zhaniya50", brand: "Жания", grade: "1 с", kg: 50, price: 1880, yesterday: 1880, stock: 140, today: 80 },
  ];
  DB.byproducts = [
    { id: "bran", name: "Отруби", bagKg: 25, price: 14.5, yesterday: 14.5, stockKg: 38400, todayKg: 21750, note: "в мешках по 25 кг, продажа на кг" },
    { id: "sechka", name: "Сечка", bagKg: 0, price: 11, yesterday: 11, stockKg: 4300, todayKg: 1850, note: "продажа на кг" },
    { id: "chan", name: "Чан (мучная пыль)", bagKg: 0, price: 8, yesterday: 8, stockKg: 1900, todayKg: 620, note: "продажа на кг" },
  ];
  // Counted at end of day by the technologist (null = not counted yet)
  // Expected = stock now + today's output. null = not counted yet.
  DB.endOfDayCount = { bars50: 1658, bars10: 1160, bars5: 1550, elita50: 490, sonun50: 320, mariyam50: 1335, mariyam10: 740, mariyam5: 620, tandyr50: 410, dilora50: null, zhaniya50: null };

  DB.sacks = [
    { name: "Мешок «Барс» 50 кг", stock: 6400, perDay: 420 },
    { name: "Мешок «Барс» 10 кг", stock: 3200, perDay: 300 },
    { name: "Пакет «Барс» 5 кг", stock: 4100, perDay: 400 },
    { name: "Мешок «Элита» 50 кг", stock: 1850, perDay: 180 },
    { name: "Мешок «Сонун» 50 кг", stock: 1100, perDay: 100 },
    { name: "Мешок «Мариям» 50 кг", stock: 5300, perDay: 360 },
    { name: "Мешок «Мариям» 10 кг", stock: 2900, perDay: 200 },
    { name: "Пакет «Мариям» 5 кг", stock: 3600, perDay: 150 },
    { name: "Мешок «Тандыр» 50 кг", stock: 2200, perDay: 150 },
    { name: "Мешок «Дилора» 50 кг", stock: 1700, perDay: 120 },
    { name: "Мешок «Жания» 50 кг", stock: 240, perDay: 80 },
    { name: "Мешок для отрубей 25 кг", stock: 7800, perDay: 870 },
  ];

  // Wheat on the raw warehouse "по учёту" (book). November usage is written off at month end.
  DB.wheatStock = { w3: 3486200, w4: 830700, opening: 2714600, receivedNov: 1602300 };

  /* ---------- Production ---------- */
  // Flour packed per day, November 1–28 (kg). 28.11 is today's draft.
  DB.prodNov = [72300, 76100, 75400, 77900, 74600, 76800, 71200, 75500, 31400, 73900, 77200, 76400, 75800, 72600, 0, 74100, 77600, 76900, 75300, 78100, 73400, 74800, 76200, 77400, 75900, 76600, 78200, 77500];
  DB.prodNotes = { 9: "Простой 7 ч: ремонт вальцового станка №3", 15: "Плановая остановка: чистка и профилактика" };
  DB.prodMonths = [
    { month: "Август 2026", wheat: 2640000, flour: 1948300, bran: 585000, sechka: 61200, chan: 18400 },
    { month: "Сентябрь 2026", wheat: 2810000, flour: 2096300, bran: 600500, sechka: 64600, chan: 20100 },
    { month: "Октябрь 2026", wheat: 2950000, flour: 2212500, bran: 624000, sechka: 66800, chan: 21000 },
  ];

  /* ---------- Sales ---------- */
  DB.customers = [
    { id: "k1", name: "ИП Абдыкадыров Т.", place: "Ош, рынок «Келечек», конт. 34", phone: "+996 555 10-20-31", debt: 486400, limit: 600000, lastSale: "28.11.2026", lastPay: "28.11.2026", monthSales: 2640000 },
    { id: "k2", name: "ИП Маматова Г.", place: "Кара-Суу, рынок", phone: "+996 770 44-18-02", debt: 212000, limit: 400000, lastSale: "28.11.2026", lastPay: "28.11.2026", monthSales: 1180000 },
    { id: "k3", name: "ОсОО «Нан-Ордо»", place: "Жалал-Абад, оптовый склад", phone: "+996 312 90-11-45", debt: 1140500, limit: 1000000, lastSale: "28.11.2026", lastPay: "27.11.2026", monthSales: 4950000 },
    { id: "k4", name: "ИП Турсунов Б.", place: "Ош, рынок «Жапалак»", phone: "+996 707 32-55-90", debt: 0, limit: 300000, lastSale: "28.11.2026", lastPay: "28.11.2026", monthSales: 860000 },
    { id: "k5", name: "ИП Эшматов Р.", place: "Узген, магазин «Береке»", phone: "+996 552 71-03-66", debt: 95800, limit: 250000, lastSale: "21.11.2026", lastPay: "28.11.2026", monthSales: 512000 },
    { id: "k6", name: "ИП Сыдыкова А.", place: "Ноокат, рынок", phone: "+996 999 20-47-13", debt: 318250, limit: 400000, lastSale: "24.11.2026", lastPay: "03.11.2026", monthSales: 742000 },
    { id: "k7", name: "Розничный покупатель", place: "Касса завода", phone: "", debt: 0, limit: 0, lastSale: "28.11.2026", lastPay: "28.11.2026", monthSales: 96500, retail: true },
  ];

  // Today's sales. payNow = paid in cash right away; the rest goes to the customer's debt.
  DB.sales = [
    { no: "РН-000408", time: "08:40", customer: "k4", lines: [["bars50", 60, 2150], ["mariyam50", 40, 1950]], payNow: 207000, driver: "Турсунов Б. (сам)", car: "02 KG 771 ABK", status: "POSTED" },
    { no: "РН-000409", time: "09:15", customer: "k3", lines: [["bars50", 200, 2120], ["bran", 2500, 14.5]], payNow: 0, driver: "Касымов Н.", car: "03 KG 205 AMA", status: "POSTED" },
    { no: "РН-000410", time: "10:05", customer: "k2", lines: [["mariyam50", 80, 1950], ["mariyam10", 50, 410]], payNow: 100000, driver: "Маматов Ж.", car: "02 KG 118 ACN", status: "POSTED" },
    { no: "РН-000411", time: "11:30", customer: "k7", lines: [["bars5", 20, 235], ["mariyam10", 5, 410]], payNow: 6750, driver: "", car: "", status: "POSTED" },
    { no: "РН-000412", time: "12:10", customer: "k1", lines: [["bars50", 120, 2150], ["elita50", 40, 2250], ["tandyr50", 30, 1900]], payNow: 150000, driver: "Алымкулов У.", car: "02 KG 418 AKM", status: "POSTED", debtBefore: 231400 },
  ];
  // The sale the cashier is entering right now.
  DB.draftSale = { no: "РН-000413", customer: "k6", lines: [["mariyam50", 50, 1950], ["bars10", 30, 450]], payNow: 60000, driver: "Абдраев К.", car: "03 KG 552 ABN" };

  DB.specialPrices = [
    { customer: "k3", product: "bars50", price: 2120, from: "01.11.2026", note: "опт от 200 мешков" },
    { customer: "k5", product: "mariyam50", price: 1920, from: "20.11.2026", note: "дальняя доставка, Узген" },
  ];
  DB.priceHistory = [
    { date: "28.11.2026", who: "Абдраимов К.", change: "Барс 50 кг: 2 100 → 2 150; Элита 50 кг: 2 200 → 2 250; Сонун 50 кг: 2 050 → 2 100; Дилора 50 кг: 1 900 → 1 920" },
    { date: "21.11.2026", who: "Абдраимов К.", change: "Мариям 50 кг: 1 900 → 1 950; Барс 50 кг: 2 080 → 2 100" },
    { date: "12.11.2026", who: "Абдраимов К.", change: "Отруби: 13,50 → 14,50 за кг" },
  ];
  DB.salesByBrandNov = [
    ["Барс", 18400000], ["Мариям", 14100000], ["Элита", 6200000], ["Тандыр", 4900000],
    ["Дилора", 3800000], ["Отруби", 3300000], ["Сонун", 3100000], ["Жания", 2600000], ["Сечка и чан", 400000],
  ];

  /* ---------- Money ---------- */
  DB.accounts = [
    { name: "Касса", kind: "Касса", cur: "KGS", balance: 313150 },
    { name: "Мбанк KGS", kind: "Банк", cur: "KGS", balance: 2840300, mask: "···4417" },
    { name: "Мбанк RUB", kind: "Банк", cur: "RUB", balance: 3905640, mask: "···4425" },
    { name: "Оптима USD", kind: "Банк", cur: "USD", balance: 21380, mask: "···0932" },
    { name: "Оптима KZT", kind: "Банк", cur: "KZT", balance: 1250000, mask: "···0940" },
  ];

  DB.cashOpening = 384200;
  DB.cashBook = [
    { time: "08:40", doc: "ПКО-002611", dir: "in", op: "Продажа", who: "ИП Турсунов Б.", basis: "РН-000408", amount: 207000 },
    { time: "09:00", doc: "РКО-001907", dir: "out", op: "Расход поставки", who: "Бригада грузчиков", basis: "Разгрузка 5 вагонов, поставка №47", amount: 28000 },
    { time: "09:50", doc: "ПКО-002612", dir: "in", op: "Оплата долга покупателя", who: "ИП Эшматов Р.", basis: "долг 145 800 → 95 800", amount: 50000 },
    { time: "10:05", doc: "ПКО-002613", dir: "in", op: "Продажа", who: "ИП Маматова Г.", basis: "РН-000410, частично", amount: 100000 },
    { time: "10:40", doc: "РКО-001908", dir: "out", op: "Расход", who: "АЗС «Ак-Жол»", basis: "ГСМ: дизель для погрузчика, 120 л", amount: 12500 },
    { time: "11:00", doc: "РКО-001909", dir: "out", op: "Расход", who: "Хозмаг «Уста»", basis: "Хозяйственные: лампы, замки", amount: 4300 },
    { time: "11:30", doc: "ПКО-002614", dir: "in", op: "Продажа", who: "Розничный покупатель", basis: "РН-000411", amount: 6750 },
    { time: "12:10", doc: "ПКО-002615", dir: "in", op: "Продажа", who: "ИП Абдыкадыров Т.", basis: "РН-000412, частично", amount: 150000 },
    { time: "13:00", doc: "РКО-001910", dir: "out", op: "Сдача в банк", who: "Мбанк KGS", basis: "Взнос наличных", amount: 500000 },
    { time: "13:20", doc: "РКО-001911", dir: "out", op: "Выдача под отчёт", who: "Токтогулов Э.", basis: "Таможенное оформление, поставка №48", amount: 40000 },
  ];

  DB.expenseItems = [
    "Разгрузка вагонов", "ГСМ", "Хозяйственные расходы", "Ремонт оборудования", "Запчасти", "Электричество",
    "Вода", "Связь и интернет", "Питание сотрудников", "Аванс по зарплате", "Транспорт", "Банковская комиссия", "Налоги", "Прочее",
  ];

  // Bank statement lines for 27.11.2026, Мбанк KGS (loaded from the bank's 1C-format file)
  DB.bankOpening = 4289150;
  DB.bankLines = [
    { n: 1, dir: "in", amount: 300000, party: "ОсОО «Нан-Ордо»", purpose: "Оплата за муку по накладной РН-000371", match: "Поступление от покупателя", target: "ОсОО «Нан-Ордо» · долг уменьшится", state: "ok" },
    { n: 2, dir: "in", amount: 450000, party: "Взнос наличных", purpose: "Взнос наличными в кассу банка", match: "Сдача в банк из кассы", target: "Касса · РКО-001896 от 27.11", state: "ok" },
    { n: 3, dir: "out", amount: 2000000, party: "Мбанк", purpose: "Покупка RUB по курсу 1,1350", match: "Конвертация валют", target: "→ Мбанк RUB +1 762 114,54 RUB", state: "ok" },
    { n: 4, dir: "out", amount: 214600, party: "ОсОО «ЭнергоСбыт Юг»", purpose: "За электроэнергию за октябрь 2026", match: "Расход", target: "Статья: Электричество", state: "ok" },
    { n: 5, dir: "out", amount: 18000, party: "ОсОО «ТрансЛогистик Юг»", purpose: "Экспедирование 4 ваг., Келес — Ош", match: "Расход поставки", target: "Поставка №48? — проверьте", state: "check" },
    { n: 6, dir: "in", amount: 35000, party: "Перевод от физ. лица Т. А.", purpose: "Перевод по номеру телефона", match: "", target: "Выберите покупателя", state: "unknown" },
    { n: 7, dir: "out", amount: 1250, party: "Мбанк", purpose: "Комиссия за обслуживание счёта", match: "Расход", target: "Статья: Банковская комиссия", state: "ok" },
  ];

  // Last 14 days of money in KGS (cash + bank, without transfers between our own accounts)
  DB.moneyDays = [
    ["15.11", 612000, 284000], ["16.11", 488000, 156000], ["17.11", 934000, 412000], ["18.11", 702000, 1260000],
    ["19.11", 846000, 318000], ["20.11", 1104000, 2210000], ["21.11", 653000, 274000], ["22.11", 721000, 198000],
    ["23.11", 398000, 96000], ["24.11", 876000, 352000], ["25.11", 942000, 486000], ["26.11", 811000, 305000],
    ["27.11", 1235000, 233850], ["28.11", 513750, 84800],
  ];
})();
