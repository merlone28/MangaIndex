param([string]$Python = 'python')

$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    New-Item -Path 'build' -ItemType Directory -Force | Out-Null
    & $Python -c "import sys; sys.path.insert(0, 'src'); from appearance import brand_mark; brand_mark(192).save('build/MangaIndex.ico')"
    if ($LASTEXITCODE -ne 0) { throw 'Creazione icona non riuscita.' }
    $icon = (Resolve-Path -LiteralPath 'build/MangaIndex.ico').Path
    & $Python -m PyInstaller --noconfirm --windowed --onefile --name MangaIndex --icon $icon `
        --distpath dist --workpath build/pyinstaller --specpath build --exclude-module numpy `
        --collect-all tkinterdnd2 src/app.py
    if ($LASTEXITCODE -ne 0) { throw 'Compilazione non riuscita.' }
} finally {
    Pop-Location
}
