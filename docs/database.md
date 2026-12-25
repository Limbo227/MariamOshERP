# Схема базы

Имена таблиц — как в живой базе Django. Префикса `books_` у них нет. Старые рисунки с таким префиксом лежат в `docs/EBB-Holding-2026/architecture-2026-11-10/` и описывают целевой набросок, не эти таблицы.

Остаток склада — сумма `stock_move.qty_delta`. Остаток счёта — сумма `money_move.amount_delta`. Долг — `open_item` минус неотменённые `allocation`. Отдельной ячейки «текущий остаток» для этого нет. `stock_position` только запирает пару «место + товар» на время проводки.

```mermaid
erDiagram
    organization ||--o{ document : owns
    party ||--o{ purchase_contract : supplies
    party ||--o{ purchase_order : supplies
    party ||--o{ goods_receipt : delivers
    party ||--o{ open_item : settles
    party ||--o{ money_document : paid

    document ||--o| purchase_order : purchase
    document ||--o| goods_receipt : receipt
    document ||--o| goods_issue : issue
    document ||--o| money_document : money
    document ||--o| sale : sale
    document ||--o| document : reversal
    document ||--o{ stock_move : posts
    document ||--o{ money_move : posts
    document ||--o{ open_item : opens
    document ||--o{ allocation : matches

    purchase_contract ||--o{ purchase_order : specifications
    purchase_order ||--|{ purchase_line : lines
    purchase_order ||--o{ shipment : ships
    product ||--o{ purchase_line : ordered
    product_category ||--o{ product : "тип товара"
    product_category ||--o{ warehouse : "тип склада"

    shipment ||--o{ shipment_wagon : wagons
    shipment |o--o| goods_receipt : posts
    goods_receipt ||--|{ receipt_line : lines
    purchase_line ||--o{ receipt_line : received
    goods_issue ||--|{ issue_line : lines
    write_off_article |o--o{ goods_issue : reason
    warehouse ||--o{ storage_location : holds
    storage_location ||--o{ stock_move : at
    product ||--o{ stock_move : of

    money_account ||--o{ money_move : balance
    money_document }o--|| money_account : from
    open_item }o--o| purchase_order : about
    allocation }o--|| open_item : debt
    allocation }o--|| open_item : credit
    money_account ||--o{ bank_statement : statements
    bank_statement ||--o{ bank_line : lines
    bank_line }o--o| money_document : posted_as
    money_document }o--o| expense_category : article
    expense_group ||--o{ expense_category : articles
    shipment ||--o| quality_shipment_passport : passport
    shipment ||--o{ quality_wagon_analysis : "analysis by wagon number"
```

`bank_statement` — загруженная выписка: счёт, номер счёта в банке, период и остатки банка (на начало, поступило, списано, на конец). Один период счёта хранится один раз. У выписок, загруженных до этой таблицы, остатки пустые, пока файл не загрузят снова. `bank_line` — строка выписки (формат 1С). Одна строка хранится один раз: счёт, дата, номер, направление и сумма уникальны. Состояние: новая, проведена, уже в учёте, пропущена. Строка QR, сошедшаяся с QR-оплатами дня, отмечена «уже в учёте» без документа. `cash_operation` — вид операции: как движутся деньги и чей долг меняется. Стандартный набор лежит в `apps/finance/reference_data.py`; все его коды системные (receive-customer, pay-supplier, expense, shipment-expense, deposit-to-bank, withdraw-from-bank, transfer-bank, transfer-cash, convert, accountable-advance, accountable-return, group-out, group-in, loan-give, loan-return, loan-withhold, income): их нельзя удалить, сменить код, смысл или отключить, только переименовать. `expense_category` — статья: на что потрачены деньги или откуда пришли прочие. Статья не меняет проводку и выбирается в расходе по статье, в расходе по поставке, в отчёте по подотчёту, в удержании займа и в прочем поступлении. `expense_category.group` — группа статьи, `expense_group`: код, название, порядок и раздел отчёта «Денежный поток» (`OPERATING` — расходы предприятия, `INVESTMENT` — вложения, `OWNER` — собственник, `INCOME` — прочие поступления). Статьи группы `INCOME` идут только в прочее поступление.

`party.is_group` — предприятие группы. Расчёт с ним идёт в `open_item.lane = GROUP`: передача — «нам должны», поступление — «мы должны»; встречные позиции закрывают друг друга сами, остаток один. Заём — `lane = LOAN`: выдача — «нам должны», возврат и удержание из зарплаты — «мы должны» и закрывают заём; больше открытого займа они не проводятся. Удержание денег не двигает (`money_move` нет). Начальные остатки этих расчётов — `opening_party_line` с теми же `lane`. `money_document.payment_method` — наличными, QR или перевод; `money_document.counterparty` — кому или от кого, если это не контрагент из справочника.

`goods_issue.operation` — вид самостоятельного расхода: `GROUP` (передача предприятию группы), `MILL` (подача зерна), `WRITE_OFF` (списание). Пустой — отгрузка по продаже или выдача из 1С. Только `GROUP` создаёт `open_item` (`lane = RECEIVABLE`, «нам должны»), денег не двигает ни один вид. `write_off_article` — статьи списания; название статьи и товара копируется в накладную (`article_name`, `product_name`). `submission` не даёт записать одну форму дважды, `revision` — сохранить поверх чужой правки.

`company_stamp` — одна строка: код предприятия из `config/companies.json`, которому принадлежит база, и когда она привязана. Пустую базу привязывает первый `migrate` с `ERP_COMPANY`, старую базу Мариам-Ош — команда `bind_company mo` (один раз, с подтверждением). Перепривязки нет. При несовпадении с `ERP_COMPANY` не запускаются ни сайт, ни `migrate`. Таблицы разделов («Сырьё и вагоны», «Мука») есть во всех базах; у предприятия без раздела они пустые.

`party.inn` — ИНН контрагента, необязательный, до 20 знаков, без пробелов, буквы заглавные. Не уникален: форма только предупреждает о повторе. Есть индекс для поиска.

`quality_*` — лаборатория: паспорт поставки, анализ вагона (по номеру вагона, а не по строке `shipment_wagon`, чтобы переписанный список вагонов не терял анализы), пробы муки `quality_flour_check`. Эти таблицы не влияют на склад, деньги и долг.

Тип номенклатуры хранится в `product_category` (имя таблицы старое). Поле `product_category.kind` — как учитываются товары типа; `product.kind` всегда равен ему, `warehouse.kind` следует за типом склада.

Закупка с заполненным `purchase_contract` — спецификация. Закупка без договора — обычный заказ. У обеих один `document` вида `PURCHASE`.

```mermaid
flowchart TD
    plan["Провести закупку PUR"] --> work["В работе"]
    work --> draft["Черновик поставки"]
    work --> receipt["Приёмка заказа RCP"]
    draft --> posted["Провести поставку"]
    posted --> stock["stock_move плюс"]
    posted --> debt["open_item: мы должны"]
    posted --> rcp["Приёмка RCP этой поставки"]
    receipt --> stock
    receipt --> debt
    pay["Оплата MON"] --> cash["money_move минус"]
    pay --> advance["open_item: аванс"]
    advance --> alloc["allocation на выбранный заказ"]
    alloc --> debt
    work --> done["Выполнено"]
    done --> work
```

«Выполнено» на диаграмме только закрывает новые поставки и новые приёмки. Стрелки склада и долга оно не рисует: эти стрелки идут от проведения поставки и от приёмки.
