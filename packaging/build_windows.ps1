# Build portable Windows package for QuickAsk (requires: pip install pyinstaller)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location $Root
try {
    $HasPyInstaller = python -c "import importlib.util; print('1' if importlib.util.find_spec('PyInstaller') else '0')"
    if ($HasPyInstaller.Trim() -ne "1") {
        Write-Host "Installing PyInstaller..." -ForegroundColor Cyan
        python -m pip install --upgrade pyinstaller
    }
    if (-not (Test-Path (Join-Path $Root "assets\quickask.ico"))) {
        Write-Host "Generating QuickAsk icon..." -ForegroundColor Cyan
        python "packaging\generate_icon.py"
    }
    python -m PyInstaller --noconfirm --clean "packaging\quickask.spec"

    $DistDir = Join-Path $Root "dist\QuickAsk"
    $ShortcutHelper = Join-Path $Root "packaging\create_desktop_shortcut.bat"
    if (Test-Path $ShortcutHelper) {
        Copy-Item $ShortcutHelper (Join-Path $DistDir "Create Desktop Shortcut.bat") -Force
    }
    $ZipPath = Join-Path $Root "dist\QuickAsk-Windows-x64.zip"
    if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
    # 直接压缩 QuickAsk 目录本身，确保解压后包含统一外层 QuickAsk/ 文件夹而不散落平铺
    Compress-Archive -Path $DistDir -DestinationPath $ZipPath -CompressionLevel Optimal
    Write-Host "Build succeeded: $ZipPath" -ForegroundColor Green
} finally {
    Pop-Location
}
