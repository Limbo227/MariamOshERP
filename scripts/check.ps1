$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Push-Location $root
try {
    $pythonExe = Join-Path $root '.venv/Scripts/python.exe'
    & $pythonExe -m ruff check .
    if ($LASTEXITCODE -ne 0) { throw 'Ruff failed' }
    & $pythonExe manage.py check
    if ($LASTEXITCODE -ne 0) { throw 'Django checks failed' }
    & $pythonExe manage.py makemigrations --check --dry-run
    if ($LASTEXITCODE -ne 0) { throw 'Migrations are missing' }
    # Once as Мариам-Ош, once as a company without the «Мука» section (config/companies.json).
    # Both runs go even if the first fails.
    $failed = @()
    foreach ($company in 'mo', 'oil') {
        Write-Host "`n== Tests as company $company" -ForegroundColor Cyan
        & $pythonExe -m pytest "--erp-company=$company"
        if ($LASTEXITCODE -ne 0) { $failed += $company }
    }
    if ($failed.Count -gt 0) { throw "Tests failed for company: $($failed -join ', ')" }
} finally { Pop-Location }
