@echo off
setlocal
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
set "EXE_PATH=%APP_DIR%\QuickAsk.exe"

if not exist "%EXE_PATH%" (
  echo QuickAsk.exe not found in "%APP_DIR%".
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "$WshShell = New-Object -ComObject WScript.Shell; $Desktop = [Environment]::GetFolderPath('Desktop'); $Lnk = Join-Path $Desktop 'QuickAsk.lnk'; $Sc = $WshShell.CreateShortcut($Lnk); $Sc.TargetPath = $env:EXE_PATH; $Sc.WorkingDirectory = $env:APP_DIR; $Sc.IconLocation = ($env:EXE_PATH + ',0'); $Sc.Description = 'QuickAsk - Floating Desktop AI Assistant'; $Sc.Save(); Write-Host ('Desktop shortcut created: ' + $Lnk) -ForegroundColor Green"
if %errorlevel% neq 0 (
  echo Failed to create desktop shortcut.
  pause
  exit /b 1
)
timeout /t 2 /nobreak >nul
