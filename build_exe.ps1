# build_exe.ps1 - turns Slideshow Made Simple into one double-click .exe
#
# Run from this folder in PowerShell:   .\build_exe.ps1
# The finished app appears as  dist\SlideshowMadeSimple.exe

# (PyInstaller prints its progress on the error stream, so check exit codes instead.)
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

# 1. Make the Python environment the first time (Python 3.11 works best with these libraries).
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    py -3.11 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install --upgrade pip
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
}

# 2. Put a copy of FFmpeg in .\bin so it can be bundled inside the .exe.
if (-not (Test-Path "bin\ffmpeg.exe")) {
    $ffmpeg = (Get-Command ffmpeg -ErrorAction SilentlyContinue).Source
    if (-not $ffmpeg) { throw "FFmpeg was not found. Install it with:  winget install Gyan.FFmpeg" }
    New-Item -ItemType Directory -Force bin | Out-Null
    Copy-Item $ffmpeg "bin\ffmpeg.exe"
}

# 3. Draw the icon.
.\.venv\Scripts\python.exe make_icon.py

# 4. Build. --onefile = a single .exe, --windowed = no black console window.
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name SlideshowMadeSimple --icon icon.ico `
    --add-binary "bin\ffmpeg.exe;." `
    --add-binary "bin\dvd\*;dvd" `
    --add-data "icon.ico;." `
    --add-data "Slideshow Made Simple - Step by Step Guide.pdf;." `
    --add-data "THIRD_PARTY.md;." `
    --add-data "LICENSE;." `
    --exclude-module tkinter `
    app.py 2>&1 | ForEach-Object { "$_" }
if ($LASTEXITCODE -ne 0) { throw "The build failed - see the messages above." }

Write-Host ""
Write-Host "Done: dist\SlideshowMadeSimple.exe" -ForegroundColor Green
