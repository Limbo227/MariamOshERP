# Local run on this computer: starts PostgreSQL of this workspace, then opens one window per
# company that has a secrets file, with manage.py runserver on the company's port.
# Windows PowerShell 5.1.
#
#   scripts\run-local.ps1                every company with a secrets file
#   scripts\run-local.ps1 -Company oil   one company
#
# A company stops when its window is closed (or Ctrl+C in it). Without secrets files the
# program runs as before from .env: .venv\Scripts\python manage.py runserver
param([string]$Company = '')
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'ErpServer.psm1') -Force -DisableNameChecking
$root = Get-ErpRoot
$python = Get-ErpPython
if (-not (Test-Path -LiteralPath $python)) { throw "Не найден $python." }

& (Join-Path $PSScriptRoot 'local-db.ps1') -Action start

if ($Company) { $targets = @(Get-ErpCompany $Company) } else { $targets = @(Get-InstalledCompanies) }
if ($targets.Count -eq 0) {
    throw "В $(Get-ErpSecretsDirectory) нет ни одного файла секретов. Запуск по-старому, с .env: .venv\Scripts\python manage.py runserver"
}
foreach ($target in $targets) {
    if (-not (Test-Path -LiteralPath $target.Secrets)) { throw "Нет файла секретов $($target.Secrets)." }
    if (Get-NetTCPConnection -LocalPort $target.Port -State Listen -ErrorAction SilentlyContinue) {
        Write-Host "$($target.Name): порт $($target.Port) уже занят, пропускаю." -ForegroundColor Yellow
        continue
    }
    $command = "`$host.UI.RawUI.WindowTitle = '$($target.Name) :$($target.Port)'; `$env:ERP_COMPANY = '$($target.Code)'; & '$python' manage.py runserver 127.0.0.1:$($target.Port)"
    Start-Process powershell.exe -ArgumentList '-NoExit', '-NoProfile', '-Command', $command -WorkingDirectory $root
    Write-Host "$($target.Name): http://127.0.0.1:$($target.Port)/"
}
