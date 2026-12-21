# Tapebox

[![Latest Release](https://img.shields.io/github/v/release/dwapang/tapebox?label=release)](https://github.com/dwapang/tapebox/releases/latest)
![Platform: Windows x64](https://img.shields.io/badge/platform-Windows%20x64-0078D4)
![Built with Rust + Tauri v2](https://img.shields.io/badge/built%20with-Rust%20%2B%20Tauri%20v2-DEA584)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

A native Windows desktop video and audio downloader built with **Rust** and **Tauri v2**, powered by [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) and `ffmpeg` — with built-in YouTube search, quality selection, clip trimming, and playback, all without command-line flags or a console window.

## Download (Windows x64)

Get the latest release from [**GitHub Releases**](https://github.com/dwapang/tapebox/releases/latest), or use a direct link for **v2.0.0**:

| Edition | Download | Best for |
| :--- | :--- | :--- |
| **Installer (Recommended)** | [Tapebox-Setup-v2.0.0-win64.exe](https://github.com/dwapang/tapebox/releases/download/v2.0.0/Tapebox-Setup-v2.0.0-win64.exe) | Per-user install (no admin required), Start Menu & Windows Search shortcut, built-in uninstaller |
| **Portable ZIP** | [Tapebox-Portable-v2.0.0-win64.zip](https://github.com/dwapang/tapebox/releases/download/v2.0.0/Tapebox-Portable-v2.0.0-win64.zip) | Extract anywhere and run `tapebox.exe` |
| **Checksums** | [SHA256SUMS.txt](https://github.com/dwapang/tapebox/releases/download/v2.0.0/SHA256SUMS.txt) | Verify download integrity (`Get-FileHash -Algorithm SHA256` / `sha256sum -c`) |

### What's included
- **Zero extra setup:** Bundles `yt-dlp`, `ffmpeg`, and `ffprobe` directly inside `bin/` — no Python or separate FFmpeg install needed.
- **Native desktop app:** Single-instance WebView2 window with no background command prompt.
- **Windows 10 / 11 (x64):** Uses the preinstalled Microsoft Edge WebView2 Runtime.
- **SmartScreen note:** Because releases are currently unsigned, Windows SmartScreen may show *"Windows protected your PC"* on first launch. Click **More info → Run anyway** (and verify against `SHA256SUMS.txt` if you like).

### Keeping `yt-dlp` up to date
YouTube changes extractors often. Whenever a download fails with `HTTP 403` or an extraction error, open **Settings** in Tapebox and update `yt-dlp` in place (works out of the box with both the per-user installer and portable ZIP).

## Features

- **YouTube Search:** Switch to **Search YouTube** (or type keywords directly into the link bar) to search videos, scroll automatically for more results, watch inline previews, or download as MP4/MP3 in one click.
- **Paste & Drag-and-Drop:** Paste any link from YouTube, Vimeo, TikTok, Instagram, X, Twitch, and more — or drag a link straight from your browser onto the window.
- **Quick Save & Quality Picker:** Use **Quick save** (`Best MP4`, `1080p MP4`, `MP3 Audio`) for 1-click queueing, or click **Load** to choose exact resolutions (up to 4K/8K), audio codecs (`MP3`, `M4A`, `FLAC`, `WAV`), cover art, tags, and subtitles.
- **Fast Clip Trimming:** Download only a range of a video using `Start` and `End` timestamps (e.g. `2:10:00` to `2:13:00`) with live FFmpeg progress and instant cancellation.
- **Playlists & Batch Mode:** Pick individual tracks from playlists or switch to **Multiple links** to queue a whole list at once.
- **Live Transfers & Built-in Player:** Filter transfers (`All`, `Active`, `Completed`, `Failed`), play completed files inline with HTTP range streaming, or click **Folder** to reveal them in Windows Explorer.
- **Browser Cookies & Themes:** Configure browser cookies in **Settings** for private/age-gated videos, choose System/Light/Dark appearance, and set file naming rules or speed limits.

## Build from Source (Rust + Tauri v2)

### Prerequisites
- Rust toolchain (`rustc` / `cargo` via `rustup`)
- Node.js / `npx` (for `@tauri-apps/cli@2`)
- Real (non-shim) Windows binaries for `yt-dlp.exe`, `ffmpeg.exe`, and `ffprobe.exe` (automatically detected from Scoop or `PATH`, or pass `-YtDlpPath`, `-FfmpegPath`, `-FfprobePath`)

### Build Installer, Portable ZIP & Checksums
```powershell
.\tapebox-rs\build_nsis.ps1
```

This keeps the repository directory small by building in `%LOCALAPPDATA%\tapebox-rs-target`, staging `bin/` only during compilation, and outputting ready-to-publish artifacts to:

```text
%LOCALAPPDATA%\tapebox-rs-target\release\bundle\dist\
  Tapebox-Setup-v<version>-win64.exe
  Tapebox-Portable-v<version>-win64.zip
  SHA256SUMS.txt
```

See [tapebox-rs/README.md](tapebox-rs/README.md) for testing and headless server details.

## Data Location

- **Default:** `%LOCALAPPDATA%\Tapebox` (`settings.json`, `history.json`)
- **Override:** Set the `TAPEBOX_DATA_DIR` environment variable

## Legacy Python Version

The original Python edition (`app.py`, `static/`, `build_release.ps1`) remains in the repository root for reference and is available as prebuilt binaries on the [v1.0.1 release](https://github.com/dwapang/tapebox/releases/tag/v1.0.1). New releases are built from `tapebox-rs/`.

## License

[MIT](LICENSE)
