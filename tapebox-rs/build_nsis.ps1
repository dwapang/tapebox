param(
    [string]$YtDlpPath = "",
    [string]$FfmpegPath = "",
    [string]$FfprobePath = "",
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"

$RsRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$TauriDir = Join-Path $RsRoot "src-tauri"
$TauriConfPath = Join-Path $TauriDir "tauri.conf.json"
$BinStage = Join-Path $TauriDir "bin"

$TauriConf = Get-Content $TauriConfPath -Raw | ConvertFrom-Json
$Version = $TauriConf.version
if (-not $Version) {
    throw "Could not read version from $TauriConfPath"
}

$env:PATH = "$env:USERPROFILE\.cargo\bin;$env:PATH"
$env:CARGO_TARGET_DIR = Join-Path $env:LOCALAPPDATA "tapebox-rs-target"

function Resolve-RealBinary {
    param(
        [string]$ExplicitPath,
        [string[]]$Candidates,
        [string]$CommandName
    )
    $list = @()
    if ($ExplicitPath) { $list += $ExplicitPath }
    $list += $Candidates
    $cmd = Get-Command $CommandName -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { $list += $cmd.Source }

    foreach ($candidate in $list) {
        if ($candidate -and (Test-Path $candidate)) {
            $len = (Get-Item $candidate).Length
            if ($len -ge 1MB) {
                return (Resolve-Path $candidate).Path
            }
        }
    }
    throw "Could not find real $CommandName binary (>= 1 MB, non-shim). Checked: $($list -join ', ')"
}

$YtDlpSrc = Resolve-RealBinary -ExplicitPath $YtDlpPath -CommandName "yt-dlp.exe" -Candidates @(
    (Join-Path $env:USERPROFILE "scoop\apps\yt-dlp\current\yt-dlp.exe")
)
$FfmpegSrc = Resolve-RealBinary -ExplicitPath $FfmpegPath -CommandName "ffmpeg.exe" -Candidates @(
    (Join-Path $env:USERPROFILE "scoop\apps\ffmpeg\current\bin\ffmpeg.exe")
)
$FfprobeSrc = Resolve-RealBinary -ExplicitPath $FfprobePath -CommandName "ffprobe.exe" -Candidates @(
    (Join-Path $env:USERPROFILE "scoop\apps\ffmpeg\current\bin\ffprobe.exe")
)

Write-Host "Building Tapebox v$Version"
Write-Host "  yt-dlp : $YtDlpSrc ($(& $YtDlpSrc --version))"
Write-Host "  ffmpeg : $FfmpegSrc"
Write-Host "  ffprobe: $FfprobeSrc"

$ReleaseExe = Join-Path $env:CARGO_TARGET_DIR "release\tapebox.exe"
$NsisDir = Join-Path $env:CARGO_TARGET_DIR "release\bundle\nsis"
$DistDir = Join-Path $env:CARGO_TARGET_DIR "release\bundle\dist"
$PortableStage = Join-Path $env:CARGO_TARGET_DIR "release\bundle\_portable_stage"

if (-not $SkipInstaller) {
    New-Item -ItemType Directory -Force -Path $BinStage | Out-Null
    try {
        Write-Host "Staging yt-dlp.exe, ffmpeg.exe, and ffprobe.exe..."
        Copy-Item $YtDlpSrc (Join-Path $BinStage "yt-dlp.exe") -Force
        Copy-Item $FfmpegSrc (Join-Path $BinStage "ffmpeg.exe") -Force
        Copy-Item $FfprobeSrc (Join-Path $BinStage "ffprobe.exe") -Force

        Write-Host "Building NSIS installer with Tauri CLI..."
        Push-Location $RsRoot
        try {
            & npx.cmd --yes "@tauri-apps/cli@2" build --bundles nsis
            if ($LASTEXITCODE -ne 0) {
                throw "Tauri CLI build failed with exit code $LASTEXITCODE"
            }
        } finally {
            Pop-Location
        }
    } finally {
        Write-Host "Cleaning staged binaries..."
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $BinStage
    }
}

$ExpectedInstaller = Join-Path $NsisDir "Tapebox_${Version}_x64-setup.exe"
if (-not (Test-Path $ExpectedInstaller)) {
    throw "Expected NSIS installer not found: $ExpectedInstaller"
}
if (-not (Test-Path $ReleaseExe)) {
    throw "Expected release executable not found: $ReleaseExe"
}

if (Test-Path $DistDir) {
    Remove-Item -Recurse -Force $DistDir
}
New-Item -ItemType Directory -Force -Path $DistDir | Out-Null

$SetupOut = Join-Path $DistDir "Tapebox-Setup-v${Version}-win64.exe"
Copy-Item $ExpectedInstaller $SetupOut -Force

$PortableZipOut = Join-Path $DistDir "Tapebox-Portable-v${Version}-win64.zip"
if (Test-Path $PortableStage) {
    Remove-Item -Recurse -Force $PortableStage
}
$PortableRoot = Join-Path $PortableStage "Tapebox"
$PortableBin = Join-Path $PortableRoot "bin"
New-Item -ItemType Directory -Force -Path $PortableBin | Out-Null

try {
    Write-Host "Packaging portable ZIP..."
    Copy-Item $ReleaseExe (Join-Path $PortableRoot "tapebox.exe") -Force
    Copy-Item $YtDlpSrc (Join-Path $PortableBin "yt-dlp.exe") -Force
    Copy-Item $FfmpegSrc (Join-Path $PortableBin "ffmpeg.exe") -Force
    Copy-Item $FfprobeSrc (Join-Path $PortableBin "ffprobe.exe") -Force

    $SevenZip = Get-Command 7z -ErrorAction SilentlyContinue
    if ($SevenZip) {
        Push-Location $PortableStage
        try {
            & $SevenZip.Source a -tzip -mx=5 $PortableZipOut "Tapebox" | Out-Null
            if ($LASTEXITCODE -ne 0) {
                throw "7z failed with exit code $LASTEXITCODE"
            }
        } finally {
            Pop-Location
        }
    } else {
        Compress-Archive -Path $PortableRoot -DestinationPath $PortableZipOut -Force
    }
} finally {
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $PortableStage
}

Write-Host "Generating SHA256SUMS.txt..."
$ChecksumLines = @()
foreach ($artifact in @($SetupOut, $PortableZipOut)) {
    $hash = (Get-FileHash -Path $artifact -Algorithm SHA256).Hash.ToLowerInvariant()
    $name = Split-Path -Leaf $artifact
    $ChecksumLines += "$hash  $name"
}
$ChecksumPath = Join-Path $DistDir "SHA256SUMS.txt"
[System.IO.File]::WriteAllLines($ChecksumPath, $ChecksumLines, (New-Object System.Text.UTF8Encoding($false)))

Write-Host ""
Write-Host "Distribution artifacts ready in ${DistDir}:"
Get-ChildItem $DistDir | Select-Object Name, Length, @{N='MB';E={[math]::Round($_.Length/1MB,2)}} | Format-Table -AutoSize
Write-Host "SHA-256:"
$ChecksumLines | ForEach-Object { Write-Host "  $_" }
