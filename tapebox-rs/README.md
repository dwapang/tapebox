# Tapebox (Rust + Tauri v2)

Native Windows desktop rebuild of Tapebox built with **Rust**, **Tauri v2** (WebView2), **Axum**, and **Tokio**, preserving the Tapebox web UI (`ui/`).

## Prerequisites

- Rust toolchain (`rustc` / `cargo` via `rustup`)
- Microsoft Edge WebView2 Runtime (preinstalled on Windows 10/11)
- Node.js / `npx` (for `@tauri-apps/cli@2` when building the NSIS installer)
- Real (non-shim) `yt-dlp.exe`, `ffmpeg.exe`, and `ffprobe.exe` (Scoop, `PATH`, or passed via flags to `build_nsis.ps1`)

## Build & Package Release Artifacts

To keep the project directory small, all Rust build outputs stay in `%LOCALAPPDATA%\tapebox-rs-target`.

Build the NSIS installer, portable ZIP, and `SHA256SUMS.txt` in one command:

```powershell
.\build_nsis.ps1
```

Outputs are written to:

```text
%LOCALAPPDATA%\tapebox-rs-target\release\bundle\dist\
  Tapebox-Setup-v<version>-win64.exe
  Tapebox-Portable-v<version>-win64.zip
  SHA256SUMS.txt
```

To use custom binary locations instead of Scoop / `PATH`:

```powershell
.\build_nsis.ps1 -YtDlpPath "C:\tools\yt-dlp.exe" -FfmpegPath "C:\tools\ffmpeg.exe" -FfprobePath "C:\tools\ffprobe.exe"
```

## Test Without Staging Binaries

`src-tauri/bin/` is only staged during installer builds and removed afterward. Override `bundle.resources` when running `cargo test` directly:

```powershell
$env:CARGO_TARGET_DIR = "$env:LOCALAPPDATA\tapebox-rs-target"
$env:TAURI_CONFIG = '{"bundle":{"resources":null}}'
cargo test --manifest-path "src-tauri\Cargo.toml"
Remove-Item Env:TAURI_CONFIG
```

## Headless Server Mode

For automated testing without opening a window:

```powershell
.\tapebox.exe --headless-port=8766
```

## Data Location

- Default: `%LOCALAPPDATA%\Tapebox` (`settings.json`, `history.json`)
- Override: set `TAPEBOX_DATA_DIR` environment variable
