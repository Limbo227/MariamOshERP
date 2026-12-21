# Puts a new version on the Windows server for every company with one command.
# Run as administrator in Windows PowerShell 5.1.
#
#   scripts\deploy.ps1                  the latest main from GitHub
#   scripts\deploy.ps1 -Ref <commit>    a given version
#   scripts\deploy.ps1 -Resume          after an error on a real database: migrate the rest, start
#   scripts\deploy.ps1 -Rollback        after an error on a real database: back to the backups
#                                       of that update and the previous code, start
#
# The steps:
#   1. checks: administrator, no local changes, every installed company has its service
#   2. every service stops
#   3. a backup of every database
#   4. the new code and its libraries
#   5. trial: each database is copied from its new backup and the copy is migrated, then dropped
#   6. the real databases are migrated one by one
#   7. static files, every service starts, the sign-in page of every company is checked
#
# An error before step 6: the previous code comes back, the databases are not touched and
# the services start again. An error in step 6: every service stays stopped (the old code
# must not run on a migrated database, the new code not on one left behind) and
# deploy-state.json keeps what happened until -Resume or -Rollback finishes.
param(
    [string]$Ref = 'origin/main',
    [string]$BackupDirectory = 'C:\Backups\MariamERP',
    [string]$StateFile = 'C:\MariamERP-logs\deploy\deploy-state.json',
    [string]$PgBin = '',
    [switch]$Resume,
    [switch]$Rollback
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Import-Module (Join-Path $PSScriptRoot 'ErpServer.psm1') -Force -DisableNameChecking
Initialize-ErpConsole
$root = Get-ErpRoot
$python = Get-ErpPython
$stamp = Get-Date -Format 'yyyyMMddHHmmss'

function Install-Version([string]$Commit) {
    Invoke-Program 'git checkout' { git -c advice.detachedHead=false checkout --quiet --detach $Commit | Out-Host }
    Invoke-Program 'pip install' { & $python -m pip install --disable-pip-version-check --quiet -r requirements.txt | Out-Host }
}

# The static files are one folder for every company; any installed company can collect them
# (without ERP_COMPANY Django would look for .env, which a multi-company server has not).
function Update-Static($Company) { Invoke-ErpManage $Company @('collectstatic', '--noinput') }

function Get-Head { Invoke-Program 'git rev-parse' { git rev-parse HEAD } }

# Installed companies with their service; a half-installed one stops the update.
function Get-DeployCompanies {
    $ready = @()
    foreach ($company in @(Get-ErpCompanies)) {
        $secrets = Test-Path -LiteralPath $company.Secrets
        $service = Get-ErpServiceStatus $company.Service
        if (-not $secrets -and -not $service) {
            Write-Host "  $($company.Code): не установлено на этом сервере, пропускаю." -ForegroundColor DarkGray
            continue
        }
        if (-not $secrets) { throw "$($company.Code): служба $($company.Service) есть, а файла секретов $($company.Secrets) нет. Сначала: scripts\add-company.ps1 -Company $($company.Code) -Adopt" }
        if (-not $service) { throw "$($company.Code): файл секретов есть, а службы $($company.Service) нет." }
        $ready += $company
    }
    if ($ready.Count -eq 0) { throw 'На сервере не установлено ни одного предприятия. Для Мариам-Ош: scripts\add-company.ps1 -Company mo -Adopt' }
    $ready
}

# The state and the logs of updates. The services write their logs one level up; this folder
# is for administrators only, so that no service can change what -Resume and -Rollback read.
function Initialize-DeployFolder {
    $folder = Split-Path $StateFile -Parent
    if (Test-Path -LiteralPath $folder) { return }
    New-Item -ItemType Directory -Force $folder | Out-Null
    Invoke-Program 'Права на папку обновлений' {
        icacls $folder /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' | Out-Null
    }
}

function Save-State($State) {
    $State | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $StateFile -Encoding UTF8
}

function Read-State {
    if (-not (Test-Path -LiteralPath $StateFile)) { throw "Нет $StateFile`: незавершённого обновления нет." }
    Get-Content -LiteralPath $StateFile -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Show-State($State) {
    $labels = @{ pending = 'не тронута'; migrating = 'миграция прервана'; migrated = 'обновлена'; failed = 'ошибка миграции'; restored = 'восстановлена из бэкапа' }
    foreach ($row in $State.companies) {
        Write-Host ('  {0,-6} {1,-26} бэкап: {2}' -f $row.code, $labels[$row.status], $row.backup)
    }
}

function Get-StateCompanies($State) { @($State.companies | ForEach-Object { Get-ErpCompany $_.code }) }

# The real databases, in order, those not yet migrated. Any error leaves every service stopped.
function Invoke-RealMigrations($State) {
    foreach ($row in $State.companies) {
        if ($row.status -eq 'migrated') { continue }
        $row.status = 'migrating'
        $State.phase = 'migrating'
        Save-State $State
        try {
            Invoke-ErpManage (Get-ErpCompany $row.code) @('migrate', '--noinput')
        } catch {
            $row.status = 'failed'
            $State.phase = 'failed'
            $State.error = "$($row.code): $($_.Exception.Message)"
            Save-State $State
            Write-Host "`nОШИБКА МИГРАЦИИ РАБОЧЕЙ БАЗЫ. $($State.error)" -ForegroundColor Red
            Write-Host 'Все службы остановлены и не запускаются, пока базы в разном состоянии:' -ForegroundColor Yellow
            Show-State $State
            Write-Host "`nДальше одно из двух (как администратор):" -ForegroundColor Yellow
            Write-Host '  scripts\deploy.ps1 -Resume    устранить причину (место на диске, связь, блокировка), затем дообновить остальные и запустить'
            Write-Host '  scripts\deploy.ps1 -Rollback  вернуть затронутые базы из бэкапов этого обновления и прежний код, запустить'
            Write-Host "Состояние записано в $StateFile."
            throw "Обновление остановлено на базе $($row.code)."
        }
        $row.status = 'migrated'
        Save-State $State
    }
    $State.phase = 'migrated'
    Save-State $State
}

# Static files, start, check. The databases are new by now: no going back to the old code.
function Complete-Update($State, $Companies) {
    $problems = @()
    try {
        Write-Step 'Статика'
        Update-Static $Companies[0]
        Write-Step 'Запуск и проверка'
        Start-ErpServices $Companies
    } catch { $problems += $_.Exception.Message }
    if ($problems.Count -eq 0) {
        foreach ($company in $Companies) {
            try { Test-ErpSite $company } catch { $problems += $_.Exception.Message }
        }
    }
    if ($problems.Count -gt 0) {
        $State.phase = 'check-failed'
        $State.error = $problems -join ' '
        Save-State $State
        Write-Host "`nБазы обновлены до новой версии, но запуск или проверка не прошли:" -ForegroundColor Red
        $problems | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
        Write-Host "`nЖурналы служб в C:\MariamERP-logs. Дальше одно из двух (как администратор):" -ForegroundColor Yellow
        Write-Host '  scripts\deploy.ps1 -Resume    после исправления: ещё раз статика, запуск и проверка'
        Write-Host '  scripts\deploy.ps1 -Rollback  вернуть базы из бэкапов этого обновления и прежний код, запустить'
        throw 'Проверка после обновления не прошла.'
    }
    Remove-Item -LiteralPath $StateFile -Force
    Write-Host "`nГотово. Работает версия $($State.new.Substring(0, 7)) у предприятий: $(($Companies | ForEach-Object { $_.Code }) -join ', ')." -ForegroundColor Green
}

# Before step 6 nothing in the databases changed: the old code comes back and runs again.
function Restore-PreviousVersion([string]$Old, $Companies, [bool]$CodeChanged) {
    Write-Step "Возврат версии $($Old.Substring(0, 7))"
    # Every step runs even if the one before it failed: the services must start.
    $steps = @({ Stop-ErpServices $Companies })
    if ($CodeChanged) { $steps += { Install-Version $Old }, { Update-Static $Companies[0] } }
    $steps += { Start-ErpServices $Companies }, { foreach ($company in $Companies) { Test-ErpSite $company } }
    $restored = $true
    foreach ($step in $steps) {
        try { & $step } catch { $restored = $false; Write-Host $_.Exception.Message -ForegroundColor Red }
    }
    if ($restored) { Write-Host 'Прежняя версия снова работает. Рабочие базы не менялись.' -ForegroundColor Yellow }
    else { Write-Host 'Прежняя версия вернулась не полностью: смотрите ошибки выше и журналы служб.' -ForegroundColor Red }
}

function Invoke-Update {
    $companies = @(Get-DeployCompanies)
    $old = Get-Head
    Write-Step 'Загрузка новой версии'
    Invoke-Program 'git fetch' { git fetch --quiet --prune origin | Out-Host }
    $new = Invoke-Program "Версия $Ref" { git rev-parse --verify --quiet "$Ref^{commit}" }
    if ($new -eq $old) {
        Write-Host "Уже стоит эта версия: $($old.Substring(0, 7)). Обновлять нечего."
        return
    }
    Write-Host "$($old.Substring(0, 7)) -> $($new.Substring(0, 7)), предприятия: $(($companies | ForEach-Object { $_.Code }) -join ', ')"
    $bin = Find-ErpPgBin $PgBin
    $logins = @{}
    foreach ($company in $companies) { $logins[$company.Code] = Read-DatabaseSettings $company.Secrets }
    $first = $logins[$companies[0].Code]
    $admin = Get-PgAdmin $bin $first.Host $first.Port

    $codeChanged = $false
    $backups = @{}
    try {
        # Windows does not replace library files while a service holds them, and a backup
        # taken with every service stopped misses nothing typed afterwards.
        Write-Step 'Остановка служб'
        Stop-ErpServices $companies
        Write-Step 'Бэкап баз'
        foreach ($company in $companies) {
            $backups[$company.Code] = Backup-ErpDatabase $logins[$company.Code] $bin (Join-Path $BackupDirectory $company.Code)
            Write-Host "  $($company.Code): $($backups[$company.Code])"
        }
        Write-Step 'Код и библиотеки'
        $codeChanged = $true
        Install-Version $new
        Write-Step 'Пробная миграция на копиях'
        foreach ($company in $companies) {
            $login = $logins[$company.Code]
            $trial = Assert-SqlName "$($login.Database)_trial_$stamp"
            try {
                New-ErpDatabase $admin $bin $trial $login.User
                Restore-ErpDump $login $bin $trial $backups[$company.Code]
                Invoke-ErpManage $company @('migrate', '--noinput') @{ ERP_TRIAL_DATABASE = $trial }
                Write-Host "  $($company.Code): копия обновилась."
            } catch {
                throw "Пробная миграция $($company.Code) не прошла: $($_.Exception.Message)"
            } finally {
                try { Remove-ErpDatabase $admin $bin $trial } catch { Write-Host "Копия $trial не удалена: $($_.Exception.Message)" -ForegroundColor Yellow }
            }
        }
    } catch {
        $reason = $_.Exception.Message
        Write-Host "`nОБНОВЛЕНИЕ НЕ УДАЛОСЬ. $reason" -ForegroundColor Red
        Restore-PreviousVersion $old $companies $codeChanged
        throw "Обновление не удалось: $reason"
    }

    Write-Step 'Миграция рабочих баз'
    $state = [pscustomobject]@{
        old       = $old
        new       = $new
        started   = (Get-Date).ToString('s')
        phase     = 'migrating'
        error     = ''
        companies = @($companies | ForEach-Object { [pscustomobject]@{ code = $_.Code; status = 'pending'; backup = $backups[$_.Code] } })
    }
    Save-State $state
    Invoke-RealMigrations $state
    Complete-Update $state $companies
}

function Invoke-Resume {
    $state = Read-State
    $companies = Get-StateCompanies $state
    Write-Host "Продолжение обновления $($state.old.Substring(0, 7)) -> $($state.new.Substring(0, 7)), начато $($state.started):"
    Show-State $state
    if (@($state.companies | Where-Object { $_.status -eq 'restored' }).Count -gt 0) {
        throw 'Часть баз уже возвращена из бэкапа (-Rollback начат). Закончите его: scripts\deploy.ps1 -Rollback'
    }
    Write-Step 'Остановка служб'
    Stop-ErpServices $companies
    if ((Get-Head) -ne $state.new) {
        Write-Step 'Код и библиотеки'
        Install-Version $state.new
    }
    Write-Step 'Миграция рабочих баз'
    Invoke-RealMigrations $state
    Complete-Update $state $companies
}

function Invoke-Rollback {
    $state = Read-State
    $companies = Get-StateCompanies $state
    Write-Host "Откат обновления $($state.old.Substring(0, 7)) -> $($state.new.Substring(0, 7)), начато $($state.started):"
    Show-State $state
    $touched = @($state.companies | Where-Object { $_.status -in 'migrating', 'migrated', 'failed' })
    if ($state.phase -eq 'check-failed') {
        Write-Host 'Службы уже работали на новой версии. Всё, что внесли после обновления, уйдёт из рабочих баз; оно останется в базах с суффиксом _failed_.' -ForegroundColor Yellow
    }
    foreach ($row in $touched) {
        if (-not (Test-Path -LiteralPath $row.backup)) { throw "$($row.code): нет файла бэкапа $($row.backup). Ничего не менялось." }
    }
    $bin = Find-ErpPgBin $PgBin
    $first = Read-DatabaseSettings $companies[0].Secrets
    $admin = Get-PgAdmin $bin $first.Host $first.Port

    Write-Step 'Остановка служб'
    Stop-ErpServices $companies
    $state.phase = 'rolling-back'
    Save-State $state
    foreach ($row in $touched) {
        $login = Read-DatabaseSettings (Get-ErpCompany $row.code).Secrets
        $database = Assert-SqlName $login.Database
        $fresh = Assert-SqlName "$($database)_restore_$stamp"
        $failed = Assert-SqlName "$($database)_failed_$stamp"
        Write-Step "$($row.code): база $database из бэкапа $($row.backup)"
        try {
            New-ErpDatabase $admin $bin $fresh $login.User
            Restore-ErpDump $login $bin $fresh $row.backup
        } catch {
            try { Remove-ErpDatabase $admin $bin $fresh } catch { }
            throw "$($row.code): бэкап не восстановился, база $database осталась как была. $($_.Exception.Message)"
        }
        # Both names change in one transaction: the company never stays without its database.
        Invoke-ErpPsql $admin $bin 'postgres' @"
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('$database', '$fresh') AND pid <> pg_backend_pid();
BEGIN;
ALTER DATABASE "$database" RENAME TO "$failed";
ALTER DATABASE "$fresh" RENAME TO "$database";
COMMIT;
"@ "Замена базы $database" | Out-Null
        $row.status = 'restored'
        Save-State $state
        Write-Host "  $($row.code): база из бэкапа на месте. Неудачная оставлена как $failed."
    }
    Write-Step "Код $($state.old.Substring(0, 7))"
    Install-Version $state.old
    Update-Static $companies[0]
    Write-Step 'Запуск и проверка'
    Start-ErpServices $companies
    foreach ($company in $companies) { Test-ErpSite $company }
    Remove-Item -LiteralPath $StateFile -Force
    Write-Host "`nОткат закончен: прежняя версия $($state.old.Substring(0, 7)) работает." -ForegroundColor Green
    if ($touched.Count -gt 0) { Write-Host "Неудачные базы оставлены с суффиксом _failed_$stamp; удалите их в pgAdmin, когда разберётесь." }
}

Push-Location $root
$transcript = $false
try {
    if ($Resume -and $Rollback) { throw 'Укажите что-то одно: -Resume или -Rollback.' }
    # Nothing is changed until these checks pass.
    if (-not (Test-ErpAdministrator)) { throw 'Запустите PowerShell от имени администратора.' }
    Initialize-DeployFolder
    try { Start-Transcript -Path (Join-Path (Split-Path $StateFile -Parent) "deploy_$stamp.log") | Out-Null; $transcript = $true } catch { }
    if (-not (Test-Path -LiteralPath $python)) { throw "Не найден $python." }
    if ($Resume) { Invoke-Resume; return }
    if ($Rollback) { Invoke-Rollback; return }
    if (Test-Path -LiteralPath $StateFile) {
        $previous = Read-State
        $why = ''
        if ($previous.error) { $why = " $($previous.error)" }
        throw "Прошлое обновление не закончено (этап $($previous.phase)).$why Сначала scripts\deploy.ps1 -Resume или -Rollback."
    }
    $changes = @(Invoke-Program 'git status' { git status --porcelain })
    if ($changes.Count -gt 0) {
        $changes | Out-Host
        throw 'На сервере есть незакоммиченные правки или лишние файлы (список выше). Обновление остановлено.'
    }
    Invoke-Update
} finally {
    if ($transcript) { try { Stop-Transcript | Out-Null } catch { } }
    Pop-Location
}
