# Puts a new version on the Windows server: backup, new code, libraries,
# migrations, static files, service restart, check of the sign-in page.
# On an error the previous code comes back. The database is never rolled back
# here; the path to its backup is shown instead.
# Run as administrator in Windows PowerShell 5.1.
#
#   scripts\deploy.ps1                    the latest main from GitHub
#   scripts\deploy.ps1 -Ref <commit>      a given version
param(
    [string]$Ref = 'origin/main',
    [string]$ServiceName = 'MariamERP',
    [string]$Url = 'http://127.0.0.1:8000/login/',
    [string]$BackupDirectory = 'C:\Backups\MariamERP',
    [string]$PgBin = ''
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root '.venv\Scripts\python.exe'

# Runs a program and stops on a non-zero exit code. A program's stderr is not an
# error by itself: git reports ordinary progress there.
function Invoke-Program([string]$Title, [scriptblock]$Run) {
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = 1
    & $Run
    if ($LASTEXITCODE -ne 0) { throw "$Title`: ошибка, код $LASTEXITCODE." }
}

function Write-Step([string]$Text) { Write-Host "`n== $Text" -ForegroundColor Cyan }

function Install-Version([string]$Commit) {
    Invoke-Program 'git checkout' { git -c advice.detachedHead=false checkout --quiet --detach $Commit | Out-Host }
    Invoke-Program 'pip install' { & $python -m pip install --disable-pip-version-check --quiet -r requirements.txt | Out-Host }
}

function Update-Static { Invoke-Program 'collectstatic' { & $python manage.py collectstatic --noinput | Out-Host } }

# The sign-in page and its stylesheet must both open.
function Test-Site {
    $until = (Get-Date).AddSeconds(60)
    $problem = ''
    while ((Get-Date) -lt $until) {
        try {
            $page = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 10
            if ($page.Content -notmatch 'href="(/static/css/app\.css[^"]*)"') { throw 'на странице нет ссылки на app.css' }
            $css = New-Object Uri ((New-Object Uri $Url), $Matches[1])
            Invoke-WebRequest -Uri $css -UseBasicParsing -TimeoutSec 10 | Out-Null
            $state = (Get-Service -Name $ServiceName).Status
            if ($state -ne 'Running') { throw "служба в состоянии $state" }
            return
        } catch { $problem = $_.Exception.Message }
        Start-Sleep -Seconds 2
    }
    throw "Сайт не отвечает как надо: $problem"
}

Push-Location $root
try {
    # Nothing is changed until these checks, the backup and the download pass.
    $me = New-Object Security.Principal.WindowsPrincipal ([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Запустите PowerShell от имени администратора.' }
    Get-Service -Name $ServiceName | Out-Null
    if (-not (Test-Path -LiteralPath $python)) { throw "Не найден $python." }
    $changes = @(Invoke-Program 'git status' { git status --porcelain })
    if ($changes.Count -gt 0) {
        $changes | Out-Host
        throw 'На сервере есть незакоммиченные правки или лишние файлы (список выше). Обновление остановлено.'
    }
    $old = Invoke-Program 'git rev-parse' { git rev-parse HEAD }

    Write-Step 'Бэкап базы'
    $backup = & (Join-Path $PSScriptRoot 'backup.ps1') -Directory $BackupDirectory -PgBin $PgBin | Select-Object -Last 1
    Write-Host $backup

    Write-Step 'Загрузка новой версии'
    Invoke-Program 'git fetch' { git fetch --quiet --prune origin | Out-Host }
    $new = Invoke-Program "Версия $Ref" { git rev-parse --verify --quiet "$Ref^{commit}" }
    if ($new -eq $old) {
        Write-Host "Уже стоит эта версия: $($old.Substring(0, 7)). Обновлять нечего."
        return
    }
    Write-Host "$($old.Substring(0, 7)) -> $($new.Substring(0, 7))"

    $migrating = $false
    try {
        # Windows does not replace library files while the service holds them.
        Write-Step "Остановка службы $ServiceName"
        Stop-Service -Name $ServiceName
        Write-Step 'Код и библиотеки'
        Install-Version $new
        Write-Step 'Миграции'
        $migrating = $true
        Invoke-Program 'migrate' { & $python manage.py migrate --noinput | Out-Host }
        Write-Step 'Статика'
        Update-Static
        Write-Step 'Запуск и проверка'
        Start-Service -Name $ServiceName
        Test-Site
        Write-Host "`nГотово. Работает версия $($new.Substring(0, 7)). Бэкап: $backup" -ForegroundColor Green
    } catch {
        $reason = $_.Exception.Message
        Write-Host "`nОБНОВЛЕНИЕ НЕ УДАЛОСЬ. $reason" -ForegroundColor Red
        Write-Step "Возврат версии $($old.Substring(0, 7))"
        # Every step runs even if the one before it failed: the service must start.
        $steps = @(
            { Stop-Service -Name $ServiceName },
            { Install-Version $old },
            { Update-Static },
            { Start-Service -Name $ServiceName },
            { Test-Site }
        )
        $restored = $true
        foreach ($step in $steps) {
            try { & $step } catch { $restored = $false; Write-Host $_.Exception.Message -ForegroundColor Red }
        }
        if ($restored) { Write-Host 'Прежняя версия снова работает.' -ForegroundColor Yellow }
        else { Write-Host 'Прежняя версия вернулась не полностью: смотрите ошибки выше и журнал службы.' -ForegroundColor Red }
        if ($migrating) {
            Write-Host 'Миграции уже запускались. База НЕ откатывалась и может не подходить прежней версии.' -ForegroundColor Yellow
        }
        Write-Host "Бэкап базы до обновления: $backup" -ForegroundColor Yellow
        throw "Обновление не удалось: $reason"
    }
} finally { Pop-Location }
