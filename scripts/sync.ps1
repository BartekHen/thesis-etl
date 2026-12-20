# Uruchamia pelna synchronizacje (wszystkie kanaly + koszty + kontrole) i zapisuje log.
# Uzywany przez Harmonogram zadan Windows (scripts/zaplanuj_synchronizacje.ps1).
# Kod wyjscia 0 = sukces, 1 = blad (widoczny w Harmonogramie jako "Ostatni wynik").
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
New-Item -ItemType Directory -Force -Path "$root\logs" | Out-Null
$env:LOG_FILE = "$root\logs\sync_$(Get-Date -Format yyyy-MM-dd).log"
& "$root\venv\Scripts\python.exe" -m app.cli sync --all
$code = $LASTEXITCODE
& "$root\venv\Scripts\python.exe" -m app.cli validate
exit $code
