# What backup.ps1, deploy.ps1 and add-company.ps1 share. Windows PowerShell 5.1.
#
# The companies come from config/companies.json; nothing here lists them. A company is
# installed on this server when its secrets file exists: <secrets>\<code>.env, where <secrets>
# is ERP_SECRETS_DIR or MariamERP-secrets next to the code folder (C:\MariamERP-secrets).
# Passwords are never printed and never put on a command line: PostgreSQL programs get them
# in PGPASSWORD of this process only.

# A module does not see the caller's preference: its functions stop on any error by themselves.
$ErrorActionPreference = 'Stop'
$script:Utf8 = New-Object Text.UTF8Encoding $false
$script:Root = Split-Path $PSScriptRoot -Parent

# Program output (Python writes UTF-8) and text piped to programs, both as UTF-8. With the
# console on code page 65001 Windows PowerShell 5.1 puts a BOM in front of piped text unless
# the console input encoding has none.
function Initialize-ErpConsole {
    try { [Console]::OutputEncoding = $script:Utf8 } catch { }
    try { [Console]::InputEncoding = $script:Utf8 } catch { }
    $global:OutputEncoding = $script:Utf8
}

# Runs a program and stops on a non-zero exit code. A program's stderr is not an
# error by itself: git and PostgreSQL report ordinary progress there.
function Invoke-Program([string]$Title, [scriptblock]$Run) {
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = 1
    & $Run
    if ($LASTEXITCODE -ne 0) { throw "$Title`: ошибка, код $LASTEXITCODE." }
}

function Write-Step([string]$Text) { Write-Host "`n== $Text" -ForegroundColor Cyan }

function Get-ErpRoot { $script:Root }

function Get-ErpPython { Join-Path $script:Root '.venv\Scripts\python.exe' }

# The same folder config/companies.py secrets_directory() picks.
function Get-ErpSecretsDirectory {
    if ($env:ERP_SECRETS_DIR -and $env:ERP_SECRETS_DIR.Trim()) { return $env:ERP_SECRETS_DIR.Trim() }
    return Join-Path (Split-Path $script:Root -Parent) 'MariamERP-secrets'
}

function Get-ErpCompanies {
    $path = Join-Path $script:Root 'config\companies.json'
    $data = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($row in @($data.companies)) {
        $service = "MariamERP-$($row.code)"
        if ($row.PSObject.Properties['service'] -and $row.service) { $service = $row.service }
        [pscustomobject]@{
            Code     = [string]$row.code
            Name     = [string]$row.name
            Port     = [int]$row.port
            Service  = $service
            Sections = @($row.sections)
            Secrets  = Join-Path (Get-ErpSecretsDirectory) "$($row.code).env"
        }
    }
}

function Get-ErpCompany([string]$Code) {
    $all = @(Get-ErpCompanies)
    $found = $all | Where-Object { $_.Code -eq $Code }
    if (-not $found) { throw "Неизвестное предприятие '$Code'. Есть: $(($all | ForEach-Object { $_.Code }) -join ', ') (config/companies.json)." }
    $found
}

# Companies of the list whose secrets file is on this server.
function Get-InstalledCompanies { @(Get-ErpCompanies | Where-Object { Test-Path -LiteralPath $_.Secrets }) }

# python-dotenv reads the file exactly as Django does: quotes, comments, '=' in a password.
function Read-EnvFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { throw "Не найден $Path." }
    $python = Get-ErpPython
    if (-not (Test-Path -LiteralPath $python)) { throw "Не найден $python." }
    $json = Invoke-Program "Чтение $([IO.Path]::GetFileName($Path))" {
        & $python -c 'import json, sys; from dotenv import dotenv_values; print(json.dumps(dotenv_values(sys.argv[1])))' $Path
    }
    $json | ConvertFrom-Json
}

function Get-EnvValue($Values, [string]$Name, [string]$Default = '') {
    $property = $Values.PSObject.Properties[$Name]
    if ($property -and $property.Value) { return [string]$property.Value }
    return $Default
}

# The database of a company or of .env: name, user, password, host, port.
function Read-DatabaseSettings([string]$Path) {
    $values = Read-EnvFile $Path
    foreach ($name in 'POSTGRES_DB', 'POSTGRES_USER', 'POSTGRES_PASSWORD') {
        if (-not (Get-EnvValue $values $name)) { throw "В $Path не задано $name." }
    }
    [pscustomobject]@{
        Database = Get-EnvValue $values 'POSTGRES_DB'
        User     = Get-EnvValue $values 'POSTGRES_USER'
        Password = Get-EnvValue $values 'POSTGRES_PASSWORD'
        Host     = Get-EnvValue $values 'POSTGRES_HOST' '127.0.0.1'
        Port     = Get-EnvValue $values 'POSTGRES_PORT' '55432'
    }
}

function Find-ErpPgBin([string]$PgBin = '') {
    $folders = @()
    if ($PgBin) { $folders += $PgBin }
    else {
        # The newest version first: pg_dump cannot read a server newer than itself.
        $installed = Join-Path $env:ProgramFiles 'PostgreSQL'
        if (Test-Path $installed) {
            $folders += Get-ChildItem $installed -Directory | Where-Object { $_.Name -match '^\d+$' } |
                Sort-Object { [int]$_.Name } -Descending | ForEach-Object { Join-Path $_.FullName 'bin' }
        }
        $onPath = Get-Command 'pg_dump.exe' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($onPath) { $folders += Split-Path $onPath.Source -Parent }
        $folders += Join-Path $script:Root '.local\postgres\pgsql\bin'
    }
    foreach ($folder in $folders) {
        $tools = 'pg_dump.exe', 'pg_restore.exe', 'psql.exe' | ForEach-Object { Join-Path $folder $_ }
        if (@($tools | Where-Object { -not (Test-Path $_) }).Count -eq 0) { return $folder }
    }
    throw 'Не найдены pg_dump.exe, pg_restore.exe и psql.exe. Укажите папку PostgreSQL: -PgBin "C:\Program Files\PostgreSQL\18\bin".'
}

# Runs a block with PGPASSWORD set for this process only.
function Invoke-WithPassword([string]$Password, [scriptblock]$Run) {
    $previous = $env:PGPASSWORD
    $env:PGPASSWORD = $Password
    try { & $Run } finally { $env:PGPASSWORD = $previous }
}

# SQL goes to psql on its input, never on its command line.
function Invoke-ErpPsql($Login, [string]$Bin, [string]$Database, [string]$Sql, [string]$Title = 'psql') {
    $psql = Join-Path $Bin 'psql.exe'
    Invoke-WithPassword $Login.Password {
        Invoke-Program $Title {
            $Sql | & $psql -X -q -A -t -v ON_ERROR_STOP=1 --no-password -h $Login.Host -p $Login.Port -U $Login.User -d $Database -f -
        }
    }
}

# True when this login can open this database.
function Test-ErpConnection($Login, [string]$Bin, [string]$Database) {
    $psql = Join-Path $Bin 'psql.exe'
    Invoke-WithPassword $Login.Password {
        $ErrorActionPreference = 'Continue'
        & $psql -X -q -A -t --no-password -h $Login.Host -p $Login.Port -U $Login.User -d $Database -c 'SELECT 1' 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    }
}

# Names go into SQL in double quotes; only plain ones are accepted.
function Assert-SqlName([string]$Name) {
    if ($Name -notmatch '^[a-z_][a-z0-9_]{0,62}$') { throw "Недопустимое имя для PostgreSQL: '$Name'." }
    $Name
}

function New-ErpSecret {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    ([BitConverter]::ToString($bytes)).Replace('-', '').ToLowerInvariant()
}

# A value for a .env line, read back by python-dotenv exactly as written.
function ConvertTo-EnvValue([string]$Value) {
    '"' + $Value.Replace('\', '\\').Replace('"', '\"') + '"'
}

# Administrators and SYSTEM only. A secrets file inherits that; its service gets read on top.
function Protect-SecretsDirectory([string]$Directory) {
    if (-not (Test-Path -LiteralPath $Directory)) { New-Item -ItemType Directory -Force $Directory | Out-Null }
    Invoke-Program 'Права на папку секретов' {
        icacls $Directory /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' | Out-Null
    }
}

# Without a BOM: python-dotenv would read it as part of the first name.
function Write-SecretFile([string]$Path, [string]$Text) {
    Protect-SecretsDirectory (Split-Path $Path -Parent)
    [IO.File]::WriteAllText($Path, $Text, $script:Utf8)
}

function Grant-Read([string]$Path, [string]$Account) {
    Invoke-Program "Право чтения для $Account" { icacls $Path /grant "${Account}:R" | Out-Null }
}

# The PostgreSQL superuser, for temporary copies and new databases. Kept in a file that only
# administrators read; asked once when the file is missing.
function Get-PgAdmin([string]$Bin, [string]$PgHost = '', [string]$PgPort = '') {
    $file = Join-Path (Get-ErpSecretsDirectory) 'postgres-admin.env'
    if (Test-Path -LiteralPath $file) {
        $values = Read-EnvFile $file
        $login = [pscustomobject]@{
            User     = Get-EnvValue $values 'PGADMIN_USER' 'postgres'
            Password = Get-EnvValue $values 'PGADMIN_PASSWORD'
            Host     = Get-EnvValue $values 'PGADMIN_HOST' '127.0.0.1'
            Port     = Get-EnvValue $values 'PGADMIN_PORT' '5432'
        }
        if (-not (Test-ErpConnection $login $Bin 'postgres')) { throw "Администратор PostgreSQL из $file не входит. Исправьте или удалите файл, тогда пароль спросят заново." }
        return $login
    }
    if (-not $PgHost) { $PgHost = '127.0.0.1' }
    if (-not $PgPort) { $PgPort = '5432' }
    Write-Host "Нужен администратор PostgreSQL на ${PgHost}:$PgPort (для временных копий и новых баз)."
    Write-Host "Его сохранят в $file, этот файл читают только администраторы сервера."
    $user = Read-Host 'Пользователь (Enter — postgres)'
    if (-not $user) { $user = 'postgres' }
    $secure = Read-Host 'Пароль' -AsSecureString
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
    $login = [pscustomobject]@{ User = $user; Password = $password; Host = $PgHost; Port = $PgPort }
    if (-not (Test-ErpConnection $login $Bin 'postgres')) { throw 'Этот пользователь с этим паролем в PostgreSQL не входит.' }
    $text = "PGADMIN_USER=$(ConvertTo-EnvValue $user)`nPGADMIN_PASSWORD=$(ConvertTo-EnvValue $password)`nPGADMIN_HOST=$PgHost`nPGADMIN_PORT=$PgPort`n"
    Write-SecretFile $file $text
    $login
}

# An empty database owned by the company's role. Nobody else may connect to it.
function New-ErpDatabase($Admin, [string]$Bin, [string]$Name, [string]$Owner) {
    $Name = Assert-SqlName $Name
    $Owner = Assert-SqlName $Owner
    Invoke-ErpPsql $Admin $Bin 'postgres' @"
CREATE DATABASE "$Name" OWNER "$Owner" TEMPLATE template0 ENCODING 'UTF8';
REVOKE CONNECT, TEMPORARY ON DATABASE "$Name" FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE "$Name" TO "$Owner";
"@ "Создание базы $Name"
}

function Remove-ErpDatabase($Admin, [string]$Bin, [string]$Name) {
    $Name = Assert-SqlName $Name
    Invoke-ErpPsql $Admin $Bin 'postgres' "DROP DATABASE IF EXISTS `"$Name`" WITH (FORCE);" "Удаление базы $Name"
}

# A backup file into an empty database, as the company's own role.
function Restore-ErpDump($Login, [string]$Bin, [string]$Database, [string]$File) {
    $restore = Join-Path $Bin 'pg_restore.exe'
    Invoke-WithPassword $Login.Password {
        Invoke-Program "pg_restore в $Database" {
            & $restore --no-owner --no-privileges --exit-on-error --no-password -h $Login.Host -p $Login.Port -U $Login.User -d $Database $File
        }
    }
}

# A compressed dump into $Directory; copies of this database older than $KeepDays go after a
# good new one. Returns the file.
function Backup-ErpDatabase($Login, [string]$Bin, [string]$Directory, [int]$KeepDays = 30) {
    if (-not (Test-Path -LiteralPath $Directory)) {
        New-Item -ItemType Directory -Force $Directory | Out-Null
        # The files hold the whole company database, and by default every RDP user
        # can read a new folder on C:. Leave administrators, the system and the
        # person who runs this script.
        $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        Invoke-Program 'Права на папку бэкапов' {
            icacls $Directory /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' "*${me}:(OI)(CI)F" | Out-Null
        }
    }
    # Names go by the second; a second copy within the same second waits for the next one.
    while ($true) {
        $file = Join-Path $Directory ('{0}_{1}.dump' -f $Login.Database, (Get-Date -Format 'yyyy-MM-dd_HHmmss'))
        if (-not (Test-Path -LiteralPath $file)) { break }
        Start-Sleep -Milliseconds 300
    }
    $part = "$file.part"
    try {
        Invoke-WithPassword $Login.Password {
            Invoke-Program "pg_dump $($Login.Database)" {
                & (Join-Path $Bin 'pg_dump.exe') -Fc --no-password -h $Login.Host -p $Login.Port -U $Login.User -d $Login.Database -f $part
            }
        }
        Invoke-Program 'Проверка архива' { & (Join-Path $Bin 'pg_restore.exe') --list $part | Out-Null }
        Move-Item -LiteralPath $part -Destination $file
    } finally {
        if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part -Force }
    }
    $limit = (Get-Date).AddDays(-$KeepDays)
    $ours = '^' + [regex]::Escape($Login.Database) + '_\d{4}-\d{2}-\d{2}_\d{6}\.dump$'
    Get-ChildItem -LiteralPath $Directory -File |
        Where-Object { $_.Name -match $ours -and $_.LastWriteTime -lt $limit } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force; Write-Host "Удалён старый бэкап: $($_.Name)" }
    $file
}

# manage.py as one company. $Environment adds variables for this run only. -Interactive leaves
# the console to the command, for questions such as createsuperuser asks.
function Invoke-ErpManage($Company, [string[]]$Arguments, [hashtable]$Environment = @{}, [switch]$Interactive) {
    $python = Get-ErpPython
    $names = @('ERP_COMPANY') + @($Environment.Keys)
    $saved = @{}
    foreach ($name in $names) { $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }
    try {
        [Environment]::SetEnvironmentVariable('ERP_COMPANY', $Company.Code, 'Process')
        foreach ($name in $Environment.Keys) { [Environment]::SetEnvironmentVariable($name, [string]$Environment[$name], 'Process') }
        Push-Location $script:Root
        try {
            $title = "manage.py $($Arguments[0]) ($($Company.Code))"
            if ($Interactive) {
                $run = Start-Process -FilePath $python -ArgumentList (@('manage.py') + $Arguments) -NoNewWindow -Wait -PassThru
                if ($run.ExitCode -ne 0) { throw "$title`: ошибка, код $($run.ExitCode)." }
            } else {
                Invoke-Program $title { & $python manage.py @Arguments | Out-Host }
            }
        }
        finally { Pop-Location }
    } finally {
        foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process') }
    }
}

function Test-ErpAdministrator {
    $me = New-Object Security.Principal.WindowsPrincipal ([Security.Principal.WindowsIdentity]::GetCurrent())
    $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# '' when there is no such service.
function Get-ErpServiceStatus([string]$Name) {
    $service = Get-Service -Name $Name -ErrorAction SilentlyContinue
    if ($service) { return [string]$service.Status }
    return ''
}

function Stop-ErpServices($Companies) {
    foreach ($company in @($Companies)) {
        if ((Get-ErpServiceStatus $company.Service) -ne 'Stopped') {
            Write-Host "  Остановка $($company.Service)"
            Stop-Service -Name $company.Service
        }
    }
}

function Start-ErpServices($Companies) {
    foreach ($company in @($Companies)) {
        Write-Host "  Запуск $($company.Service)"
        Start-Service -Name $company.Service
    }
}

# The sign-in page of the company answers on its port, names that same company and its
# stylesheet opens.
function Test-ErpSite($Company, [int]$Seconds = 60) {
    $url = "http://127.0.0.1:$($Company.Port)/login/"
    $until = (Get-Date).AddSeconds($Seconds)
    $problem = ''
    while ((Get-Date) -lt $until) {
        try {
            $page = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 10
            if ($page.Content -notmatch '<meta name="erp-company" content="([^"]*)"') { throw 'на странице нет кода предприятия' }
            if ($Matches[1] -ne $Company.Code) { throw "на порту $($Company.Port) отвечает предприятие '$($Matches[1])', а не $($Company.Code)" }
            if ($page.Content -notmatch 'href="(/static/css/app\.css[^"]*)"') { throw 'на странице нет ссылки на app.css' }
            $css = New-Object Uri ((New-Object Uri $url), $Matches[1])
            Invoke-WebRequest -Uri $css -UseBasicParsing -TimeoutSec 10 | Out-Null
            $state = Get-ErpServiceStatus $Company.Service
            if ($state -ne 'Running') { throw "служба в состоянии '$state'" }
            Write-Host "  $($Company.Code): вход открывается на $url"
            return
        } catch { $problem = $_.Exception.Message }
        Start-Sleep -Seconds 2
    }
    throw "$($Company.Code): сайт не отвечает как надо: $problem"
}

Export-ModuleMember -Function *
