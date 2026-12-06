param(
    [string]$Python = 'python',
    [string]$OutputDirectory = (Join-Path $PSScriptRoot 'dist')
)

$ErrorActionPreference = 'Stop'
$buildCache = Join-Path $PSScriptRoot '.build'
$env:PYINSTALLER_CONFIG_DIR = Join-Path $buildCache 'pyinstaller-cache'
Push-Location -LiteralPath $PSScriptRoot
try {
    $layers = (Resolve-Path -LiteralPath 'Layers').Path
    $art = (Resolve-Path -LiteralPath 'companion-art').Path
    & $Python -B -m PyInstaller --noconfirm --onefile --windowed --name 'Dungeon Map Companion Tracker' `
        --distpath $OutputDirectory --workpath (Join-Path $buildCache 'work') --specpath $buildCache `
        --icon (Join-Path $art 'portal.png') --add-data ($layers + ':Layers') --add-data ($art + ':companion-art') `
        main.py
    if ($LASTEXITCODE -ne 0) { throw 'Dungeon Map Companion Tracker build failed.' }
} finally {
    Pop-Location
}
