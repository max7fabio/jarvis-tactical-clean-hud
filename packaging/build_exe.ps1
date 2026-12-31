# 1-Command Build Script — JARVIS Tactical Clean HUD v3.5.1
# Creates an isolated .build_venv, runs OSS audit, builds PyInstaller .exe, and runs Inno Setup if installed.
$ErrorActionPreference = "Stop"
$Root = Resolve-Path "$PSScriptRoot\.."
Set-Location $Root

Write-Host "=== 1) Auditoria Open-Source (anti-vazamento) ===" -ForegroundColor Cyan
python "$Root\scripts\audit_oss_clean.py"

Write-Host "=== 2) Preparando .build_venv isolado ===" -ForegroundColor Cyan
if (-not (Test-Path "$Root\.build_venv\Scripts\python.exe")) {
    python -m venv "$Root\.build_venv"
}
$VPy = "$Root\.build_venv\Scripts\python.exe"
& $VPy -m pip install --upgrade pip
& $VPy -m pip install -r "$Root\requirements.txt"

Write-Host "=== 3) Empacotando executavel com PyInstaller ===" -ForegroundColor Cyan
& $VPy -m PyInstaller --noconfirm --clean "$Root\packaging\jarvis_tactical.spec"

Write-Host "=== 4) Verificando Inno Setup 6 (instalador Setup.exe) ===" -ForegroundColor Cyan
$iscc = @(
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($iscc) {
    & $iscc "$Root\packaging\installer.iss"
    Write-Host "Instalador criado em dist\Setup_JarvisTacticalClean_v3.5.1.exe!" -ForegroundColor Green
} else {
    Write-Host "Inno Setup 6 nao encontrado — pasta portatil pronta em dist\JarvisTacticalClean\JarvisTacticalClean.exe!" -ForegroundColor Yellow
}
