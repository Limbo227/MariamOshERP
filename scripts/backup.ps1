# Saves company databases to compressed files, each company in its own folder
# (<Directory>\<code>\), and deletes this script's copies older than $KeepDays.
# Prints the path of every new file. Windows PowerShell 5.1.
#
#   scripts\backup.ps1                  every company installed on this server
#   scripts\backup.ps1 -Company oil     one company
#   scripts\backup.ps1 -Directory D:\Backups -PgBin 'C:\Program Files\PostgreSQL\18\bin'
#
# A company is installed when its secrets file exists (scripts\ErpServer.psm1). When none is,
# the database of .env goes straight into <Directory>, as before multi-company.
# An error with one company does not stop the others; the script still ends with exit code 1.
param(
    [string]$Company = '',
    [string]$Directory = 'C:\Backups\MariamERP',
    [ValidateRange(1, 3650)][int]$KeepDays = 30,
    [string]$PgBin = ''
)
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'ErpServer.psm1') -Force -DisableNameChecking
Initialize-ErpConsole

$targets = @()
if ($Company) { $targets = @(Get-ErpCompany $Company) } else { $targets = @(Get-InstalledCompanies) }
$bin = Find-ErpPgBin $PgBin

if ($targets.Count -eq 0) {
    $file = Backup-ErpDatabase (Read-DatabaseSettings (Join-Path (Get-ErpRoot) '.env')) $bin $Directory $KeepDays
    Write-Host ('Бэкап готов, {0:N1} МБ:' -f ((Get-Item -LiteralPath $file).Length / 1MB))
    Write-Output $file
    exit 0
}

$failed = @()
foreach ($target in $targets) {
    try {
        $file = Backup-ErpDatabase (Read-DatabaseSettings $target.Secrets) $bin (Join-Path $Directory $target.Code) $KeepDays
        Write-Host ('{0}: бэкап готов, {1:N1} МБ' -f $target.Code, ((Get-Item -LiteralPath $file).Length / 1MB))
        Write-Output $file
    } catch {
        $failed += "$($target.Code): $($_.Exception.Message)"
        Write-Host "$($target.Code): БЭКАП НЕ СДЕЛАН. $($_.Exception.Message)" -ForegroundColor Red
    }
}
if ($failed.Count -gt 0) {
    Write-Host "`nНе удалось: $($failed.Count) из $($targets.Count)." -ForegroundColor Red
    $failed | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
    exit 1
}
