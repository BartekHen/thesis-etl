# Tworzy w Harmonogramie zadan Windows codzienne zadanie synchronizacji o 6:15.
# Uruchom raz w PowerShell (w folderze projektu):  .\scripts\zaplanuj_synchronizacje.ps1
# Usuniecie zadania:  schtasks /Delete /TN "ThesisETL sync" /F
# Podglad:            schtasks /Query /TN "ThesisETL sync" /V /FO LIST
param([string]$Godzina = "06:15")
$root = Split-Path -Parent $PSScriptRoot
$cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$root\scripts\sync.ps1`""
schtasks /Create /TN "ThesisETL sync" /TR $cmd /SC DAILY /ST $Godzina /F
Write-Host "Zadanie 'ThesisETL sync' codziennie o $Godzina. Logi: $root\logs"
Write-Host "Uwaga: Docker Desktop z kontenerem thesis_db musi byc uruchomiony."
