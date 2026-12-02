# Tapebox

A modern personal desktop video and audio downloader powered by [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) and `ffmpeg` — with built-in YouTube search, quality selection, clip trimming, and playback, all without command-line flags.

## Install (Windows)

1. Go to [**Releases**](https://github.com/dwapang/tapebox/releases/latest).
2. Download either:
   - **`Tapebox-Setup-v1.0.1.exe`** — Standard Windows installer (bundles FFmpeg, creates Start Menu & Desktop shortcuts, no extra setup required).
   - **`Tapebox-Portable-v1.0.1-win64.zip`** — Extract anywhere and run `Tapebox.exe`.
3. Open **Tapebox** — it runs quietly in the background without any command-prompt window. Use the power button in the top-left of the sidebar to stop the background service.

## Features

- **YouTube Search:** Switch to **Search YouTube** (or type keywords directly into the main link bar) to search videos, scroll automatically for more results, watch inline previews, or download as MP4/MP3 in one click.
- **Paste & Drag-and-Drop:** Paste any link from YouTube, Vimeo, TikTok, Instagram, X, Twitch, and more — or drag a link straight from your browser onto the window.
- **Quick Save & Studio Quality Picker:** Use **Quick save** (`Best MP4`, `1080p MP4`, `MP3 Audio`) for 1-click queueing, or click **Load** to pick exact resolutions (up to 4K/8K), audio codecs (`MP3`, `M4A`, `FLAC`, `WAV`), cover art, tags, and subtitles.
- **Optional Clip Trim:** Grab only a portion of a video using `Start` and `End` timestamps (e.g. `0:15` to `1:30`).
- **Playlists & Batch Mode:** Select individual tracks from playlists or switch to **Multiple links** to queue a whole list at once.
- **Live Transfers & Built-in Player:** Filter transfers (`All`, `Active`, `Completed`, `Failed`), preview completed files inside Tapebox via **Play**, or click **Folder** to reveal them in Windows Explorer.
- **Browser Cookies & Themes:** Configure browser cookies in **Settings** for private/age-gated videos, choose System/Light/Dark appearance, and set file naming rules or speed limits.

## Run or Build from Source

### Requirements
- Python 3.11+ (`pip install -r requirements.txt`)
- `ffmpeg` and `ffprobe` on `PATH`

### Run
- Double-click **`Launch Tapebox.vbs`** or **`Launch Tapebox.bat`** (runs silently via `pythonw.exe` without leaving a console window open), or run `python app.py` in a terminal.

### Build Installer & Portable ZIP
Requires `pyinstaller`, `7zip`, and `Inno Setup` (`iscc`):
```powershell
.\build_release.ps1
```
Outputs are written to `release/`.

## License

[MIT](LICENSE)
