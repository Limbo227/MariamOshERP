Mariam-OSH-ERP/                Django 6 + PostgreSQL ERP (wheat supply, stock, money). Russian UI
│
├── manage.py                  Django entry point
├── config/                    Django settings, root URLs, wsgi, Russian date/number formats
│
├── apps/                      the business code, one Django app per area
│   ├── core/                  shared base: User, Party, Document, posting engine, audit log, quantities
│   ├── inventory/             products, warehouses, stock moves, weights; seed_reference / seed_demo commands
│   ├── procurement/           contracts, purchases, shipments, wagons; one-off 2026 import commands
│   ├── sales/                 sales to customers, drivers, payment
│   ├── finance/               cash desk, bank accounts, open items, bank statements, expense articles
│   ├── production/            milling (grain → flour/bran). Not shown in the workplace yet
│   ├── quality/               lab: wagon analyses, flour checks, passports (no admin.py)
│   └── ui/                    the whole web workplace: ~25 view modules + urls + forms + template tags
│
├── templates/                 HTML: base, login, 403, and ui/ (85 screen templates)
├── static/                    src/app.css (Tailwind source) → css/app.css (built); js/; vendor/htmx
├── tests/                     pytest-django tests, run against PostgreSQL
├── scripts/                   local-db.ps1 (start/stop Postgres), check.ps1 (lint+tests), vendor.mjs (copies htmx)
│
├── docs/                      overview / functional / database = current rules
│   └── EBB-Holding-2026/      November design archive
├── ui-prototype/              clickable HTML mockups + 29 screenshots + a Node tools folder
├── prototypes/swod/           a single HTML mockup of the «свод»
│
├── package.json               Tailwind + htmx build
├── pyproject.toml             pytest + ruff config
├── requirements*.txt          Python dependencies
├── compose.yaml               Docker Postgres (another way to run the database)
└── .local/  (git-ignored)     Postgres binaries, database data, backups, loose scripts (1.5 GB)