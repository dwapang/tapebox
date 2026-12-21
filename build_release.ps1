$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Version = "1.0.1"

Write-Host "Cleaning previous build outputs..."
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue "build", "dist", "release"
New-Item -ItemType Directory -Force -Path "release" | Out-Null

Write-Host "Building Tapebox executable with PyInstaller..."
python -m PyInstaller `
  --noconfirm `
  --clean `
  --onedir `
  --noconsole `
  --name "Tapebox" `
  --icon "static\tapebox.ico" `
  --add-data "static;static" `
  --collect-all "yt_dlp" `
  --hidden-import "tkinter" `
  --hidden-import "tkinter.filedialog" `
  "app.py"

$FfmpegDir = Join-Path $env:USERPROFILE "scoop\apps\ffmpeg\current\bin"
$FfmpegExe = Join-Path $FfmpegDir "ffmpeg.exe"
$FfprobeExe = Join-Path $FfmpegDir "ffprobe.exe"

if (-not (Test-Path $FfmpegExe)) {
    $cmd = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($cmd) { $FfmpegExe = $cmd.Source }
}

if (-not (Test-Path $FfprobeExe)) {
    $cmdProbe = Get-Command ffprobe -ErrorAction SilentlyContinue
    if ($cmdProbe) { $FfprobeExe = $cmdProbe.Source }
}

$BinDest = Join-Path $Root "dist\Tapebox\bin"
New-Item -ItemType Directory -Force -Path $BinDest | Out-Null

if (Test-Path $FfmpegExe) {
    Write-Host "Bundling ffmpeg.exe..."
    Copy-Item $FfmpegExe (Join-Path $BinDest "ffmpeg.exe") -Force
} else {
    Write-Warning "ffmpeg.exe not found; bundle skipped."
}

if (Test-Path $FfprobeExe) {
    Write-Host "Bundling ffprobe.exe..."
    Copy-Item $FfprobeExe (Join-Path $BinDest "ffprobe.exe") -Force
}

Write-Host "Creating portable ZIP..."
$ZipOut = Join-Path $Root "release\Tapebox-Portable-v$Version-win64.zip"
if (Get-Command 7z -ErrorAction SilentlyContinue) {
    Push-Location (Join-Path $Root "dist")
    & 7z a -tzip -mx=7 $ZipOut "Tapebox" | Out-Null
    Pop-Location
} else {
    Compress-Archive -Path (Join-Path $Root "dist\Tapebox") -DestinationPath $ZipOut -CompressionLevel Optimal
}

Write-Host "Compiling Windows installer with Inno Setup..."
& iscc "packaging\tapebox.iss"

Write-Host "Build complete:"
Get-ChildItem "release" | Select-Object Name, Length
