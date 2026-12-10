# Saves the company database to a compressed file and deletes copies older than
# $KeepDays. Prints the path of the new file. Works on Windows PowerShell 5.1.
#
#   scripts\backup.ps1
#   scripts\backup.ps1 -Directory D:\Backups -PgBin 'C:\Program Files\PostgreSQL\18\bin'
param(
    [string]$Directory = 'C:\Backups\MariamERP',
    [ValidateRange(1, 3650)][int]$KeepDays = 30,
    [string]$PgBin = ''
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent

# Runs a program and stops on a non-zero exit code. A program's stderr is not an
# error by itself: PowerShell 5.1 would otherwise stop on any warning text.
function Invoke-Program([string]$Title, [scriptblock]$Run) {
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = 1
    & $Run
    if ($LASTEXITCODE -ne 0) { throw "$Title`: ошибка, код $LASTEXITCODE." }
}

function Find-PgBin {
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
        $folders += Join-Path $root '.local\postgres\pgsql\bin'
    }
    foreach ($folder in $folders) {
        if ((Test-Path (Join-Path $folder 'pg_dump.exe')) -and (Test-Path (Join-Path $folder 'pg_restore.exe'))) { return $folder }
    }
    throw 'Не найдены pg_dump.exe и pg_restore.exe. Укажите папку PostgreSQL: -PgBin "C:\Program Files\PostgreSQL\18\bin".'
}

$python = Join-Path $root '.venv\Scripts\python.exe'
$envFile = Join-Path $root '.env'
if (-not (Test-Path -LiteralPath $python)) { throw "Не найден $python." }
if (-not (Test-Path -LiteralPath $envFile)) { throw "Не найден $envFile." }

# python-dotenv reads .env exactly as Django does: quotes, comments, '=' in a password.
$json = Invoke-Program 'Чтение .env' {
    & $python -c 'import json, sys; from dotenv import dotenv_values; print(json.dumps(dotenv_values(sys.argv[1])))' $envFile
}
$config = $json | ConvertFrom-Json
foreach ($name in 'POSTGRES_DB', 'POSTGRES_USER', 'POSTGRES_PASSWORD', 'POSTGRES_HOST', 'POSTGRES_PORT') {
    if (-not $config.$name) { throw "В .env не задано $name." }
}
$bin = Find-PgBin

if (-not (Test-Path -LiteralPath $Directory)) {
    New-Item -ItemType Directory -Force $Directory | Out-Null
    # The files hold the whole company database, and by default every RDP user
    # can read a new folder on C:. Leave administrators, the system and the
    # person who runs this script.
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    Invoke-Program 'Права на папку бэкапов' {
        icacls.exe $Directory /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' "*${me}:(OI)(CI)F" | Out-Null
    }
}

$file = Join-Path $Directory ('{0}_{1}.dump' -f $config.POSTGRES_DB, (Get-Date -Format 'yyyy-MM-dd_HHmmss'))
$part = "$file.part"
$previousPassword = $env:PGPASSWORD
$env:PGPASSWORD = $config.POSTGRES_PASSWORD
try {
    Invoke-Program 'pg_dump' {
        & (Join-Path $bin 'pg_dump.exe') -Fc --no-password -h $config.POSTGRES_HOST -p $config.POSTGRES_PORT -U $config.POSTGRES_USER -d $config.POSTGRES_DB -f $part
    }
    Invoke-Program 'Проверка архива' { & (Join-Path $bin 'pg_restore.exe') --list $part | Out-Null }
    Move-Item -LiteralPath $part -Destination $file
} finally {
    $env:PGPASSWORD = $previousPassword
    if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part -Force }
}

# Old copies go only after a good new one, and only files this script made.
$limit = (Get-Date).AddDays(-$KeepDays)
$ours = '^' + [regex]::Escape($config.POSTGRES_DB) + '_\d{4}-\d{2}-\d{2}_\d{6}\.dump$'
Get-ChildItem -LiteralPath $Directory -File |
    Where-Object { $_.Name -match $ours -and $_.LastWriteTime -lt $limit } |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force; Write-Host "Удалён старый бэкап: $($_.Name)" }

Write-Host ('Бэкап готов, {0:N1} МБ:' -f ((Get-Item -LiteralPath $file).Length / 1MB))
Write-Output $file
