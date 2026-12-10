# Mariam-Osh ERP

Supply, stock and supplier debt run locally. Production screens are not part of the workplace yet.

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

`scripts\check.ps1` runs Ruff, Django checks, a migration drift check and the PostgreSQL tests. Tests use a separate database and do not write into the company database.

Open http://127.0.0.1:8000/ for the Russian workplace and http://127.0.0.1:8000/admin/ for the technical admin.

The workplace at `/` works in tabs, like 1C «Такси»: each section or document opens in its own tab (at most 10), and a hidden tab keeps what was typed, its filters and scroll. Ctrl+click or the middle button opens a link in a new tab; Alt+← / Alt+→ switch tabs, Alt+W closes one. Open tabs come back after F5 or a new sign-in; «Выйти» closes them. «Главная» is at `/home/`. Every page still opens on its own by its address, with the usual menu. Code: `templates/ui/workspace.html`, `static/js/workspace.js`, `static/js/embedded.js`, `apps/ui/middleware.py`.

Sign in with the superuser `admin`. Its password is the one already stored on that account; it is not kept in this repository. An active superuser can open both the workplace and `/admin/`.

A normal user is not a superuser and cannot open `/admin/`. The workplace allows that user only when the account is active and belongs to the Django group named `boss`. The group is an access switch for the business screens. It does not post documents by itself and it does not grant technical admin. Add the user to `boss` from `/admin/` under Groups, or in the Django shell with `user.groups.add(Group.objects.get_or_create(name="boss")[0])`. Anyone else who reaches a workplace URL gets the Russian “no access” page.

## Windows server
The program runs on Windows Server 2022 as the service `MariamERP` at http://127.0.0.1:8000. People sign in to the server over RDP and open that address in Edge there. Waitress serves the pages, WhiteNoise serves the styles and scripts. There is no IIS, Docker or HTTPS, and port 8000 is not open to the network.

**First installation.** Install Git, Python 3.15 (for all users), PostgreSQL 18 and [NSSM](https://nssm.cc) 2.24-101 or newer, which turns Waitress into a service. Then in PowerShell as administrator:

```
git clone --branch main https://github.com/Limbo227/MariamOshERP.git C:\MariamERP
cd C:\MariamERP
py -3.15 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
.venv\Scripts\python -c "import secrets; print(secrets.token_hex(32))"
notepad .env
```

Put the printed key into `DJANGO_SECRET_KEY`, set `DJANGO_DEBUG=false`, `DJANGO_HTTPS=false`, `DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost`, and the database name, user, password and port. Create that empty database and its owner in pgAdmin. To bring the data of another computer, run `scripts\backup.ps1` there, copy the file over and restore it before `migrate`:

```
& 'C:\Program Files\PostgreSQL\18\bin\pg_restore.exe' --no-owner --no-privileges --exit-on-error -h 127.0.0.1 -p 5432 -U ebb_app -d ebb_erp C:\path\file.dump
```

Do not point the program at a database made by the old `main` (before December 2026): its migrations were rewritten. With an empty database also run `manage.py createsuperuser` after `migrate`.

```
.venv\Scripts\python manage.py migrate
.venv\Scripts\python manage.py collectstatic --noinput

nssm install MariamERP C:\MariamERP\.venv\Scripts\python.exe
nssm set MariamERP AppParameters "-m waitress --listen=127.0.0.1:8000 --threads=8 config.wsgi:application"
nssm set MariamERP AppDirectory C:\MariamERP
nssm set MariamERP AppStderr C:\MariamERP-logs\service.log
nssm set MariamERP AppRotateFiles 1
nssm set MariamERP AppRotateBytes 10485760
sc.exe config MariamERP obj= "NT SERVICE\MariamERP"

mkdir C:\MariamERP-logs
icacls C:\MariamERP /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "NT SERVICE\MariamERP:(OI)(CI)RX"
icacls C:\MariamERP-logs /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "NT SERVICE\MariamERP:(OI)(CI)M"
Start-Service MariamERP
```

The two `icacls` lines matter: without them every RDP user can read the passwords in `.env` and change the program. Errors of the site are in `C:\MariamERP-logs\service.log`. After a change in `.env` run `Restart-Service MariamERP`.

**Backup.** `scripts\backup.ps1` writes the database to `C:\Backups\MariamERP` and deletes its own copies older than 30 days. Run it every night, and keep a copy on another computer or disk:

```
schtasks /Create /TN "MariamERP backup" /SC DAILY /ST 02:00 /RU SYSTEM /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\MariamERP\scripts\backup.ps1"
```

**Update.** `scripts\deploy.ps1`, as administrator, installs the latest `main` from GitHub: backup, new code, libraries, migrations, static files, restart, check of the sign-in page. The site is down for a minute or so. It stops at once if the folder has uncommitted changes. If something fails, the previous code comes back and the service starts again. The database is not rolled back: the script shows the backup made before the update.

**Restore a backup.** Stop the service, create a new empty database in pgAdmin, restore the file into it with the `pg_restore` command above, put its name into `POSTGRES_DB` in `.env`, and start the service. The old database stays as it was.
