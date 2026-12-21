# Mariam-Osh ERP

Supply, stock and supplier debt run locally. Production screens are not part of the workplace yet.

One program serves the group's companies: Мариам-Ош, Дан-Юг, МПЗ and Комбикорм, each with its own database (see «Windows server»). Rules for changing the code: [CLAUDE.md](CLAUDE.md).

**Read first:** [overview](docs/overview.md) → [functional rules](docs/functional.md) → [database](docs/database.md).

`docs/overview.md`, `docs/functional.md` and `docs/database.md` describe the behavior the code posts now. `docs/EBB-Holding-2026/` stays as the November 2026 design archive. Where they disagree, those three files are the ones to follow.

This directory is the repository root. The application stays isolated from ERPNext. Code and these notes stay in one repository.

## Run locally
From the repository root in PowerShell. PostgreSQL for this workspace listens on `127.0.0.1:55432`. Django reads the database name, user and password from `.env`. Do not run `scripts\local-db.ps1 -Action init` again once `.local\pgdata` exists. Details are in [local setup](docs/development.md).

```
scripts\local-db.ps1 -Action start
.venv\Scripts\python manage.py migrate
npm run build
.venv\Scripts\python manage.py runserver 127.0.0.1:8000
```

Leave that last window open. Stop the site with Ctrl+C. Stop PostgreSQL later with `scripts\local-db.ps1 -Action stop`. `migrate` only applies missing migrations; it does not wipe the database. `npm run build` rebuilds `static/css/app.css` after template or style changes. Skip it when the stylesheet is already built.

`scripts\check.ps1` runs Ruff, Django checks, a migration drift check and the PostgreSQL tests, twice: as Мариам-Ош and as МПЗ, which has no «Мука» section. Tests use a separate database and do not write into the company database. `pytest --erp-company dy` runs them as another company.

Without `ERP_COMPANY` the program runs from `.env` as one company with every section on, with no prefix in document numbers. To run as a company of `config/companies.json`, put its secrets file `<code>.env` (the same lines as `.env`) into `..\MariamERP-secrets\` or the folder named by `ERP_SECRETS_DIR`, then `$env:ERP_COMPANY = 'oil'` before `manage.py`. `scripts\run-local.ps1` starts PostgreSQL and every company that has a secrets file, each in its own window on its port (`-Company oil` for one).

Open http://127.0.0.1:8000/ for the Russian workplace and http://127.0.0.1:8000/admin/ for the technical admin.

The workplace at `/` works in tabs, like 1C «Такси»: each section or document opens in its own tab (at most 10), and a hidden tab keeps what was typed, its filters and scroll. Ctrl+click or the middle button opens a link in a new tab; Alt+← / Alt+→ switch tabs, Alt+W closes one. Open tabs come back after F5 or a new sign-in; «Выйти» closes them. «Главная» is at `/home/`. Every page still opens on its own by its address, with the usual menu. Code: `templates/ui/workspace.html`, `static/js/workspace.js`, `static/js/embedded.js`, `apps/ui/middleware.py`.

Sign in with the superuser `admin`. Its password is the one already stored on that account; it is not kept in this repository. An active superuser can open both the workplace and `/admin/`.

A normal user is not a superuser and cannot open `/admin/`. The workplace allows that user only when the account is active and belongs to the Django group named `boss`. The group is an access switch for the business screens. It does not post documents by itself and it does not grant technical admin. Add the user to `boss` from `/admin/` under Groups, or in the Django shell with `user.groups.add(Group.objects.get_or_create(name="boss")[0])`. Anyone else who reaches a workplace URL gets the Russian “no access” page.

## Windows server
One copy of the program serves every company of the group. Each company has its own database and PostgreSQL user, its own Windows service and its own port on `127.0.0.1`. The companies are listed in `config/companies.json`:

| Code | Company | Service | Address |
| --- | --- | --- | --- |
| `mo` | Мариам-Ош | `MariamERP` | http://127.0.0.1:8000 |
| `dy` | Дан-Юг | `MariamERP-dy` | http://127.0.0.1:8001 |
| `oil` | МПЗ | `MariamERP-oil` | http://127.0.0.1:8002 |
| `feed` | Комбикорм | `MariamERP-feed` | http://127.0.0.1:8003 |

People sign in to the server over RDP and open the address in Edge there; the switcher at the top of the workplace opens another company in the same window. Waitress serves the pages, WhiteNoise serves the styles and scripts. There is no IIS, Docker or HTTPS, and no port is open to the network.

The service sets `ERP_COMPANY=<code>`; the program then reads the database, its password and `DJANGO_SECRET_KEY` from `C:\MariamERP-secrets\<code>.env`. Only administrators, SYSTEM and that company's service can read that file. Nothing secret stays in the code folder. The database remembers its company: started with another company's code, neither the site nor `migrate` runs. All scripts below run in Windows PowerShell 5.1 as administrator. They never print passwords.

Every script and `manage.py` command, step by step and in Russian: [docs/commands.md](docs/commands.md).

**Moving the running server to several companies (once).** Today the server runs Мариам-Ош from `C:\MariamERP\.env`. After the merge into `main`:

1. `scripts\deploy.ps1`: the script already on the server installs the new code. Мариам-Ош keeps running from `.env`, as before.
2. `scripts\add-company.ps1 -Company mo -Adopt`: moves `.env` to `C:\MariamERP-secrets\mo.env`, binds the database to `mo` (it shows the database and asks to type `mo`), gives the service `ERP_COMPANY`, closes the database to other PostgreSQL users and deletes `.env`. The database, its user and the service stay. The first run asks once for a PostgreSQL superuser (`postgres`) and keeps it in `C:\MariamERP-secrets\postgres-admin.env`. People sign in again: cookie names change.
3. `scripts\add-company.ps1 -Company dy`, then `oil`, then `feed`: each one creates the PostgreSQL user `erp_<code>` with a generated password, the database `erp_<code>`, the secrets file, the tables, reference data and the company's station, the service and its log folder `C:\MariamERP-logs\<code>`. It checks that no company's user can open another company's database, starts the service, checks the sign-in page and asks for the first superuser. If a step fails, what that run created is removed again. A company whose service, database, user or secrets file already exists is refused.
4. In each new company: Справочники → Организация, then users in `/admin/`.

From then on `scripts\deploy.ps1` updates every company at once. A new company later: a line in `config/companies.json` (merged into `main` and installed), then `scripts\add-company.ps1 -Company <code>`.

**First installation on an empty server.** Install Git, Python 3.15 (for all users), PostgreSQL 18 and [NSSM](https://nssm.cc) 2.24-101 or newer, then:

```
git clone --branch main https://github.com/Limbo227/MariamOshERP.git C:\MariamERP
cd C:\MariamERP
py -3.15 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
icacls C:\MariamERP /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F"
scripts\add-company.ps1 -Company mo
```

and the same for `dy`, `oil`, `feed`. The `icacls` line keeps RDP users from changing the program; each service gets read access to the code from `add-company.ps1`. To bring a company's data from another computer, restore its backup into that company's empty database as shown under «Restore a backup» before people start working. Do not point the program at a database made by the old `main` (before December 2026): its migrations were rewritten.

**Backup.** `scripts\backup.ps1` saves every installed company into its own folder, `C:\Backups\MariamERP\<code>\`, and deletes its own copies older than 30 days. `-Company oil` saves one. If one company fails, the others are still saved and the script ends with exit code 1. Run it every night, and keep a copy on another computer or disk:

```
schtasks /Create /TN "MariamERP backup" /SC DAILY /ST 02:00 /RU SYSTEM /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\MariamERP\scripts\backup.ps1"
```

**Update.** `scripts\deploy.ps1` installs the latest `main` from GitHub for every company with one command:

1. It stops every service.
2. It backs up every database.
3. It installs the new code and libraries.
4. It migrates a temporary copy of each database, made from that new backup, then drops the copy.
5. It migrates the real databases one by one.
6. It collects the static files, starts every service and checks the sign-in page of every company.

The sites are down for a few minutes. It stops at once if the folder has uncommitted changes.

- If something fails before step 5, the previous code comes back, the databases are untouched and the services start again.
- If a real database fails to migrate, every service stays stopped: the old code must not run on a migrated database, nor the new code on one left behind. The state is kept in `C:\MariamERP-logs\deploy\deploy-state.json`. Then one of:
  - `scripts\deploy.ps1 -Resume`: after fixing the cause (disk space, a lock, the connection), migrates the databases left and starts everything.
  - `scripts\deploy.ps1 -Rollback`: restores every database the update touched from the backups made in step 2, puts the previous code back and starts everything. The failed databases stay as `<name>_failed_<time>`; drop them in pgAdmin once they are no longer needed.

A normal update refuses to run while that state file exists. Each run writes its log to `C:\MariamERP-logs\deploy\`. Errors of a site are in `C:\MariamERP-logs\<code>\service.log` (Мариам-Ош: `C:\MariamERP-logs\service.log`).

**Restore a backup.** Stop that company's service. In pgAdmin create a new empty database owned by the company's PostgreSQL user (`POSTGRES_USER` in its secrets file). Restore the file into it as that user, close it to everyone else with `REVOKE CONNECT, TEMPORARY ON DATABASE <name> FROM PUBLIC;` (Query Tool on the `postgres` database), put the new name into `POSTGRES_DB` in `C:\MariamERP-secrets\<code>.env` and start the service. The backup carries the company's code, so it only starts as that company. The old database stays as it was.

```
& 'C:\Program Files\PostgreSQL\18\bin\pg_restore.exe' --no-owner --no-privileges --exit-on-error -h 127.0.0.1 -p 5432 -U erp_oil -d erp_oil_restored C:\Backups\MariamERP\oil\erp_oil_2026-12-12_020000.dump
```
