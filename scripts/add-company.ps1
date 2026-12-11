# Installs a company of config/companies.json on this Windows server. Run as administrator
# in Windows PowerShell 5.1.
#
#   scripts\add-company.ps1 -Company oil      a new company: role and database in PostgreSQL,
#                                             secrets file, migrations, reference data, service
#   scripts\add-company.ps1 -Company mo -Adopt
#                                             the company that already runs from .env (Мариам-Ош):
#                                             its database, role and service stay; .env moves into
#                                             its secrets file, the database is bound to it
#
# A new company is refused when its service, database, role or secrets file already exists.
# If a step fails, what this run created is removed again; nothing else is touched.
# Passwords are generated here, never printed and never put on a command line. PostgreSQL
# gets a SCRAM hash of the role's password, so even its log cannot show the password.
param(
    [Parameter(Mandatory = $true)][string]$Company,
    [switch]$Adopt,
    [string]$FromEnv = '',
    [string]$PgBin = '',
    [string]$Nssm = 'nssm',
    [string]$LogsDirectory = 'C:\MariamERP-logs',
    [switch]$SkipSuperuser
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Import-Module (Join-Path $PSScriptRoot 'ErpServer.psm1') -Force -DisableNameChecking
Initialize-ErpConsole
$root = Get-ErpRoot
$python = Get-ErpPython

# 'SCRAM-SHA-256$<iterations>:<salt>$<StoredKey>:<ServerKey>', as PostgreSQL stores it (RFC 5802).
function ConvertTo-ScramVerifier([string]$Secret) {
    $iterations = 4096
    $salt = New-Object byte[] 16
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($salt) } finally { $rng.Dispose() }
    $kdf = [Security.Cryptography.Rfc2898DeriveBytes]::new([Text.Encoding]::UTF8.GetBytes($Secret), $salt, $iterations, [Security.Cryptography.HashAlgorithmName]::SHA256)
    try { $salted = $kdf.GetBytes(32) } finally { $kdf.Dispose() }
    $hmac = [Security.Cryptography.HMACSHA256]::new($salted)
    try {
        $clientKey = $hmac.ComputeHash([Text.Encoding]::ASCII.GetBytes('Client Key'))
        $serverKey = $hmac.ComputeHash([Text.Encoding]::ASCII.GetBytes('Server Key'))
    } finally { $hmac.Dispose() }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $storedKey = $sha.ComputeHash($clientKey) } finally { $sha.Dispose() }
    'SCRAM-SHA-256$' + $iterations + ':' + [Convert]::ToBase64String($salt) + '$' + [Convert]::ToBase64String($storedKey) + ':' + [Convert]::ToBase64String($serverKey)
}

function Test-RoleExists($Admin, [string]$Bin, [string]$Role) {
    (Invoke-ErpPsql $Admin $Bin 'postgres' "SELECT count(*) FROM pg_roles WHERE rolname = '$Role';" 'Проверка роли') -eq '1'
}

function Test-DatabaseExists($Admin, [string]$Bin, [string]$Database) {
    (Invoke-ErpPsql $Admin $Bin 'postgres' "SELECT count(*) FROM pg_database WHERE datname = '$Database';" 'Проверка базы') -eq '1'
}

# Only its own role connects to a company database; PUBLIC loses the right to connect.
function Protect-CompanyDatabase($Admin, [string]$Bin, [string]$Database, [string]$Role) {
    $Database = Assert-SqlName $Database
    $Role = Assert-SqlName $Role
    Invoke-ErpPsql $Admin $Bin 'postgres' @"
REVOKE CONNECT, TEMPORARY ON DATABASE "$Database" FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE "$Database" TO "$Role";
"@ "Права на базу $Database" | Out-Null
}

# Every other installed company: their database closed to this role, this database to theirs.
function Test-Isolation($Target, $Login, [string]$Bin) {
    foreach ($other in @(Get-InstalledCompanies | Where-Object { $_.Code -ne $Target.Code })) {
        $theirs = Read-DatabaseSettings $other.Secrets
        if (Test-ErpConnection $Login $Bin $theirs.Database) { throw "Роль $($Login.User) входит в базу $($theirs.Database) предприятия $($other.Code)." }
        if (Test-ErpConnection $theirs $Bin $Login.Database) { throw "Роль $($theirs.User) предприятия $($other.Code) входит в базу $($Login.Database)." }
        Write-Host "  $($other.Code): друг к другу не входят."
    }
}

function Get-PostgresServiceName {
    $service = Get-Service -Name 'postgresql*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1
    if ($service) { return $service.Name }
    return ''
}

function Install-CompanyService($Target, [string]$Logs) {
    $account = "NT SERVICE\$($Target.Service)"
    $secretsDirectory = Get-ErpSecretsDirectory
    Invoke-Program 'nssm install' { & $Nssm install $Target.Service $python | Out-Host }
    Invoke-Program 'nssm set' { & $Nssm set $Target.Service AppParameters "-m waitress --listen=127.0.0.1:$($Target.Port) --threads=8 config.wsgi:application" | Out-Host }
    Invoke-Program 'nssm set' { & $Nssm set $Target.Service AppDirectory $root | Out-Host }
    Invoke-Program 'nssm set' { & $Nssm set $Target.Service AppEnvironmentExtra "ERP_COMPANY=$($Target.Code)" "ERP_SECRETS_DIR=$secretsDirectory" | Out-Host }
    Invoke-Program 'nssm set' { & $Nssm set $Target.Service DisplayName "Mariam ERP — $($Target.Name)" | Out-Host }
    Invoke-Program 'nssm set' { & $Nssm set $Target.Service AppStdout (Join-Path $Logs 'service.log') | Out-Host }
    Invoke-Program 'nssm set' { & $Nssm set $Target.Service AppStderr (Join-Path $Logs 'service.log') | Out-Host }
    Invoke-Program 'nssm set' { & $Nssm set $Target.Service AppRotateFiles 1 | Out-Host }
    Invoke-Program 'nssm set' { & $Nssm set $Target.Service AppRotateBytes 10485760 | Out-Host }
    $postgres = Get-PostgresServiceName
    if ($postgres) { Invoke-Program 'nssm set' { & $Nssm set $Target.Service DependOnService $postgres | Out-Host } }
    else { Write-Host '  Служба PostgreSQL не найдена: зависимость не задана.' -ForegroundColor Yellow }
    Invoke-Program 'sc.exe config' { sc.exe config $Target.Service obj= $account | Out-Host }
    # The service reads the code, writes only its own log folder, reads only its secrets file.
    Invoke-Program 'Права на папку кода' { icacls $root /grant "${account}:(OI)(CI)RX" | Out-Null }
    Invoke-Program 'Права на журналы' {
        icacls $Logs /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' "${account}:(OI)(CI)M" | Out-Null
    }
    Grant-Read $Target.Secrets $account
}

function Add-NewCompany($Target) {
    $bin = Find-ErpPgBin $PgBin
    $installed = @(Get-InstalledCompanies)
    $near = $null
    if ($installed.Count -gt 0) { $near = Read-DatabaseSettings $installed[0].Secrets }
    if (Test-Path -LiteralPath (Join-Path $root '.env')) {
        Write-Host 'В папке кода ещё лежит .env. Сначала переведите Мариам-Ош: scripts\add-company.ps1 -Company mo -Adopt' -ForegroundColor Yellow
        throw '.env в папке кода: сначала -Adopt.'
    }
    $pgHost = '127.0.0.1'; $pgPort = '5432'
    if ($near) { $pgHost = $near.Host; $pgPort = $near.Port }
    $admin = Get-PgAdmin $bin $pgHost $pgPort
    $name = Assert-SqlName "erp_$($Target.Code)"
    $logs = Join-Path $LogsDirectory $Target.Code

    Write-Step "Проверки: $($Target.Code), $($Target.Name), порт $($Target.Port), служба $($Target.Service)"
    if (Get-ErpServiceStatus $Target.Service) { throw "Служба $($Target.Service) уже есть. Ничего не менялось." }
    if (Test-Path -LiteralPath $Target.Secrets) { throw "Файл секретов $($Target.Secrets) уже есть. Ничего не менялось." }
    if (Test-RoleExists $admin $bin $name) { throw "Роль $name в PostgreSQL уже есть. Ничего не менялось." }
    if (Test-DatabaseExists $admin $bin $name) { throw "База $name в PostgreSQL уже есть. Ничего не менялось." }
    $busy = Get-NetTCPConnection -LocalPort $Target.Port -State Listen -ErrorAction SilentlyContinue
    if ($busy) { throw "Порт $($Target.Port) уже занят. Ничего не менялось." }

    $created = @()
    try {
        Write-Step "Роль и база $name"
        $password = New-ErpSecret
        $verifier = ConvertTo-ScramVerifier $password
        # The statements of this session stay out of the server log either way.
        Invoke-ErpPsql $admin $bin 'postgres' @"
SET log_statement = 'none';
SET log_min_error_statement = 'panic';
CREATE ROLE "$name" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD '$verifier';
"@ 'Создание роли' | Out-Null
        $created += 'role'
        New-ErpDatabase $admin $bin $name $name | Out-Null
        $created += 'database'
        foreach ($other in $installed) {
            $theirs = Read-DatabaseSettings $other.Secrets
            Protect-CompanyDatabase $admin $bin $theirs.Database $theirs.User
        }

        Write-Step "Файл секретов $($Target.Secrets)"
        $text = @(
            "# $($Target.Name). Written by scripts\add-company.ps1. Not in Git."
            "DJANGO_SECRET_KEY=$(New-ErpSecret)"
            'DJANGO_DEBUG=false'
            'DJANGO_HTTPS=false'
            'DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost'
            "POSTGRES_DB=$name"
            "POSTGRES_USER=$name"
            "POSTGRES_PASSWORD=$password"
            "POSTGRES_HOST=$pgHost"
            "POSTGRES_PORT=$pgPort"
        ) -join "`n"
        Write-SecretFile $Target.Secrets ($text + "`n")
        $created += 'secrets'
        $login = Read-DatabaseSettings $Target.Secrets

        Write-Step 'Таблицы и справочники'
        Invoke-ErpManage $Target @('migrate', '--noinput')
        Invoke-ErpManage $Target @('seed_reference')
        Invoke-ErpManage $Target @('seed_company_station')
        # On a fresh server nobody has collected the shared static files yet.
        Invoke-ErpManage $Target @('collectstatic', '--noinput')

        Write-Step 'Отдельность баз'
        Test-Isolation $Target $login $bin

        Write-Step "Служба $($Target.Service)"
        if (-not (Test-Path -LiteralPath $logs)) { New-Item -ItemType Directory -Force $logs | Out-Null }
        $created += 'service'
        Install-CompanyService $Target $logs
        Start-Service -Name $Target.Service
        Test-ErpSite $Target
    } catch {
        $reason = $_.Exception.Message
        Write-Host "`nНЕ УДАЛОСЬ: $reason" -ForegroundColor Red
        Write-Step 'Уборка того, что создано в этом запуске'
        if ($created -contains 'service') {
            try {
                if (Get-ErpServiceStatus $Target.Service) {
                    Stop-Service -Name $Target.Service -ErrorAction SilentlyContinue
                    # While the service exists Windows still knows its account by name.
                    icacls $root /remove "NT SERVICE\$($Target.Service)" | Out-Null
                    & $Nssm remove $Target.Service confirm | Out-Host
                }
            } catch { Write-Host $_.Exception.Message -ForegroundColor Red }
        }
        if ($created -contains 'secrets') { try { Remove-Item -LiteralPath $Target.Secrets -Force } catch { Write-Host $_.Exception.Message -ForegroundColor Red } }
        if ($created -contains 'database') { try { Remove-ErpDatabase $admin $bin $name | Out-Null } catch { Write-Host $_.Exception.Message -ForegroundColor Red } }
        if ($created -contains 'role') { try { Invoke-ErpPsql $admin $bin 'postgres' "DROP ROLE IF EXISTS `"$name`";" 'Удаление роли' | Out-Null } catch { Write-Host $_.Exception.Message -ForegroundColor Red } }
        throw "Предприятие $($Target.Code) не установлено: $reason"
    }

    Write-Host "`nПредприятие $($Target.Code) работает: http://127.0.0.1:$($Target.Port)/" -ForegroundColor Green
    Add-Superuser $Target
    Write-Host "Дальше в программе: Справочники → Организация (название и валюта), пользователи в /admin/."
}

function Add-Superuser($Target) {
    $command = "`$env:ERP_COMPANY='$($Target.Code)'; .venv\Scripts\python manage.py createsuperuser"
    if ($SkipSuperuser) { Write-Host "Первого пользователя создайте так: $command"; return }
    Write-Step 'Первый пользователь (суперпользователь), пароль вводите вы'
    try { Invoke-ErpManage $Target @('createsuperuser') -Interactive }
    catch { Write-Host "Пользователь не создан. Потом: $command" -ForegroundColor Yellow }
}

# Мариам-Ош runs from .env today. Its database, role and service stay as they are.
function Add-ExistingCompany($Target) {
    if (-not $FromEnv) { $FromEnv = Join-Path $root '.env' }
    Write-Step "Перевод $($Target.Code) ($($Target.Name)) с $FromEnv на файл секретов"
    $status = Get-ErpServiceStatus $Target.Service
    if (-not $status) { throw "Службы $($Target.Service) нет: это не установленное предприятие, -Adopt не подходит." }
    if (Test-Path -LiteralPath $Target.Secrets) { throw "Файл секретов $($Target.Secrets) уже есть. Ничего не менялось." }
    $login = Read-DatabaseSettings $FromEnv
    $bin = Find-ErpPgBin $PgBin
    $admin = Get-PgAdmin $bin $login.Host $login.Port
    if (-not (Test-ErpConnection $login $bin $login.Database)) { throw "С настройками из $FromEnv база $($login.Database) не открывается. Ничего не менялось." }

    # The same lines as .env, in the secrets file that only administrators and this service read.
    # With ERP_COMPANY the program refuses to start without its own key.
    $text = (Get-Content -LiteralPath $FromEnv -Raw -Encoding UTF8).TrimStart([char]0xFEFF)
    if (-not (Get-EnvValue (Read-EnvFile $FromEnv) 'DJANGO_SECRET_KEY')) {
        $text = $text.TrimEnd() + "`nDJANGO_SECRET_KEY=$(New-ErpSecret)`n"
        Write-Host '  В .env не было DJANGO_SECRET_KEY: в файл секретов записан новый.'
    }
    Write-SecretFile $Target.Secrets $text
    $moved = $false
    try {
        Write-Step "Остановка $($Target.Service)"
        Stop-Service -Name $Target.Service
        Write-Step 'Привязка базы к предприятию'
        Invoke-ErpManage $Target @('bind_company', $Target.Code) -Interactive
        Protect-CompanyDatabase $admin $bin $login.Database $login.User
        Invoke-Program 'nssm set' { & $Nssm set $Target.Service AppEnvironmentExtra "ERP_COMPANY=$($Target.Code)" "ERP_SECRETS_DIR=$(Get-ErpSecretsDirectory)" | Out-Host }
        Grant-Read $Target.Secrets "NT SERVICE\$($Target.Service)"
        # The code folder is read by every company's service: no password may stay in it.
        Remove-Item -LiteralPath $FromEnv -Force
        $moved = $true
        Write-Step "Запуск $($Target.Service)"
        Start-Service -Name $Target.Service
        Test-ErpSite $Target
    } catch {
        $reason = $_.Exception.Message
        Write-Host "`nНЕ УДАЛОСЬ: $reason" -ForegroundColor Red
        if (-not $moved) {
            Remove-Item -LiteralPath $Target.Secrets -Force -ErrorAction SilentlyContinue
            try { Start-Service -Name $Target.Service } catch { Write-Host $_.Exception.Message -ForegroundColor Red }
            Write-Host "Служба снова запущена по-старому, с $FromEnv." -ForegroundColor Yellow
        } else {
            Write-Host "Секреты уже в $($Target.Secrets), .env удалён. Смотрите журнал службы." -ForegroundColor Yellow
        }
        throw "Перевод $($Target.Code) не закончен: $reason"
    }
    Write-Host "`n$($Target.Name) работает с файлом секретов $($Target.Secrets). Пользователям нужно войти заново: у cookies новые имена." -ForegroundColor Green
}

Push-Location $root
try {
    if (-not (Test-ErpAdministrator)) { throw 'Запустите PowerShell от имени администратора.' }
    if (-not (Test-Path -LiteralPath $python)) { throw "Не найден $python." }
    $target = Get-ErpCompany $Company
    if ($Adopt) { Add-ExistingCompany $target } else { Add-NewCompany $target }
} finally { Pop-Location }
