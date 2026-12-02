"""Tapebox — Modern personal desktop media downloader powered by yt-dlp and ffmpeg."""

from __future__ import annotations

import json
import mimetypes
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

APP_NAME = "Tapebox"
APP_VERSION = "1.0.1"
DEFAULT_PORT = 8765
IS_FROZEN = getattr(sys, "frozen", False)

if IS_FROZEN:
    BASE_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Tapebox"
else:
    BASE_DIR = Path(__file__).resolve().parent
    RESOURCE_DIR = BASE_DIR
    DATA_DIR = BASE_DIR / "data"

# Under pythonw.exe or --noconsole on Windows, stdout/stderr are None; redirect to a local log file.
if sys.stdout is None or sys.stderr is None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _log_file = open(DATA_DIR / "app.log", "w", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = _log_file
    if sys.stderr is None:
        sys.stderr = _log_file

import yt_dlp

STATIC_DIR = RESOURCE_DIR / "static"
SETTINGS_FILE = DATA_DIR / "settings.json"
HISTORY_FILE = DATA_DIR / "history.json"
RUNTIME_FILE = DATA_DIR / "runtime.json"


def _find_ffmpeg() -> str | None:
    """Locate bundled ffmpeg.exe first, then fall back to system PATH."""
    exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    candidates = [
        BASE_DIR / exe_name,
        BASE_DIR / "bin" / exe_name,
        RESOURCE_DIR / exe_name,
        RESOURCE_DIR / "bin" / exe_name,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ffmpeg")

FILENAME_TEMPLATES = {
    "clean": "%(title)s.%(ext)s",
    "channel_title": "%(uploader)s - %(title)s.%(ext)s",
    "title_quality": "%(title)s [%(resolution)s].%(ext)s",
    "title_id": "%(title)s [%(id)s].%(ext)s",
}

ALLOWED_BROWSERS = {"none", "chrome", "edge", "firefox", "brave", "opera", "vivaldi"}

DEFAULT_SETTINGS: dict[str, Any] = {
    "download_dir": str(Path.home() / "Downloads" / "Tapebox"),
    "filename_style": "clean",
    "cookies_browser": "none",
    "concurrent_downloads": 2,
    "embed_metadata": True,
    "embed_thumbnail": True,
    "subtitles_lang": "en",
    "speed_limit_kbps": 0,
    "prefer_h264": False,
}


class DownloadCancelled(Exception):
    """Raised inside yt-dlp progress hook when a user cancels a job."""


def _ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def _format_duration(seconds: float | int | None) -> str:
    if seconds is None:
        return ""
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _format_bytes(size: float | int | None) -> str:
    if not size or size <= 0:
        return ""
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return ""


def _format_views(count: int | float | None) -> str:
    if count is None or count < 0:
        return ""
    n = float(count)
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.1f}B views"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M views"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K views"
    return f"{int(n)} views"


def _clean_title(raw_title: Any, fallback: str = "Untitled media") -> str:
    """Return a visible title, falling back when a video uses blank/invisible characters."""
    text = str(raw_title or "").strip()
    visible = re.sub(r"[\s\u2800\u200b-\u200f\u202a-\u202e\ufeff]+", "", text)
    if not visible:
        return fallback
    return text


def _parse_timecode(raw: Any) -> float | None:
    """Parse seconds or MM:SS / HH:MM:SS into float seconds."""
    text = str(raw or "").strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    parts = text.split(":")
    if len(parts) not in {2, 3}:
        raise ValueError(f"Invalid timecode '{text}'. Use MM:SS or HH:MM:SS.")
    try:
        nums = [float(p) for p in parts]
    except ValueError as exc:
        raise ValueError(f"Invalid timecode '{text}'. Use MM:SS or HH:MM:SS.") from exc
    if any(n < 0 for n in nums):
        raise ValueError("Clip times cannot be negative.")
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return nums[0] * 3600 + nums[1] * 60 + nums[2]


def _friendly_error(raw_message: str) -> str:
    """Translate common yt-dlp error strings into clear, actionable guidance."""
    msg = raw_message.strip()
    lower = msg.lower()
    if "sign in to confirm you" in lower or "cookies" in lower or "login" in lower or "age" in lower:
        return (
            "This video requires sign-in or age verification. Open Settings and choose your "
            "browser under 'Browser Cookies', then try again."
        )
    if "private video" in lower:
        return "This video is private and cannot be downloaded without authorized browser cookies."
    if "video unavailable" in lower or "not available" in lower:
        return "This video is unavailable, removed, or restricted in your region."
    if "unsupported url" in lower or "is not a valid url" in lower:
        return "That link isn't supported or appears incomplete. Double-check the URL and try again."
    if "http error 429" in lower or "too many requests" in lower:
        return "The site temporarily rate-limited requests (HTTP 429). Wait a minute and retry."
    if "ffmpeg" in lower and ("not found" in lower or "not installed" in lower):
        return "FFmpeg was not found on your system, which is needed to merge video and audio."
    if "getaddrinfo" in lower or "timed out" in lower or "connection" in lower:
        return "Network connection error while reaching the site. Check your internet connection and retry."
    cleaned = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*)?", "", msg)
    return cleaned or "Download failed. Expand technical details for more information."


class EventBus:
    """Thread-safe Server-Sent Events pub/sub hub."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue[str]] = []

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=200)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event: str, payload: Any) -> None:
        data = json.dumps({"event": event, "data": payload}, ensure_ascii=False)
        with self._lock:
            dead: list[queue.Queue[str]] = []
            for q in self._subscribers:
                try:
                    q.put_nowait(data)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self._subscribers.remove(q)


class YtDlpSilentLogger:
    """Suppress noisy console output while capturing last error lines."""

    def __init__(self) -> None:
        self.errors: list[str] = []

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        pass

    def error(self, msg: str) -> None:
        self.errors.append(msg)


class DownloadManager:
    """Coordinates settings, media inspection, job queue, and yt-dlp execution."""

    def __init__(self, bus: EventBus) -> None:
        _ensure_data_dir()
        self.bus = bus
        self._lock = threading.RLock()
        self.settings = self._load_settings()
        self.jobs: dict[str, dict[str, Any]] = {}
        self.job_order: list[str] = []
        self._cancel_flags: dict[str, threading.Event] = {}
        self._task_queue: queue.Queue[str] = queue.Queue()
        self._workers: list[threading.Thread] = []
        self._running = True
        self._last_sse_emit: dict[str, float] = {}

        self._load_history()
        self._ensure_workers()

    def _load_settings(self) -> dict[str, Any]:
        settings = dict(DEFAULT_SETTINGS)
        if SETTINGS_FILE.exists():
            try:
                saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    settings.update(saved)
            except Exception:
                pass
        return settings

    def _save_settings(self) -> None:
        _ensure_data_dir()
        SETTINGS_FILE.write_text(
            json.dumps(self.settings, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _load_history(self) -> None:
        if not HISTORY_FILE.exists():
            return
        try:
            items = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(items, list):
                for item in items[:100]:
                    if not isinstance(item, dict) or "id" not in item:
                        continue
                    # Mark any interrupted jobs from a prior session as cancelled.
                    if item.get("status") in {"queued", "downloading", "processing"}:
                        item["status"] = "cancelled"
                        item["status_text"] = "Interrupted when app closed"
                    fallback_name = Path(item["filepath"]).stem if item.get("filepath") else item.get("url", "Untitled media")
                    item["title"] = _clean_title(item.get("title"), _clean_title(fallback_name, "Untitled media"))
                    self.jobs[item["id"]] = item
                    self.job_order.append(item["id"])
        except Exception:
            pass

    def _save_history(self) -> None:
        _ensure_data_dir()
        with self._lock:
            snapshot = [self.jobs[jid] for jid in self.job_order if jid in self.jobs][:100]
        HISTORY_FILE.write_text(
            json.dumps(snapshot, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _ensure_workers(self) -> None:
        desired = max(1, min(4, int(self.settings.get("concurrent_downloads", 2))))
        while len(self._workers) < desired:
            idx = len(self._workers) + 1
            t = threading.Thread(target=self._worker_loop, name=f"dl-worker-{idx}", daemon=True)
            t.start()
            self._workers.append(t)

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "download_dir" in patch:
                raw_dir = str(patch["download_dir"]).strip()
                if raw_dir:
                    resolved = str(Path(raw_dir).expanduser().resolve())
                    Path(resolved).mkdir(parents=True, exist_ok=True)
                    self.settings["download_dir"] = resolved

            if "filename_style" in patch and patch["filename_style"] in FILENAME_TEMPLATES:
                self.settings["filename_style"] = patch["filename_style"]

            if "cookies_browser" in patch and patch["cookies_browser"] in ALLOWED_BROWSERS:
                self.settings["cookies_browser"] = patch["cookies_browser"]

            if "concurrent_downloads" in patch:
                try:
                    val = int(patch["concurrent_downloads"])
                    self.settings["concurrent_downloads"] = max(1, min(4, val))
                except (TypeError, ValueError):
                    pass

            for bool_key in ("embed_metadata", "embed_thumbnail", "prefer_h264"):
                if bool_key in patch:
                    self.settings[bool_key] = bool(patch[bool_key])

            if "subtitles_lang" in patch:
                lang = re.sub(r"[^a-zA-Z0-9,_-]", "", str(patch["subtitles_lang"]).strip())
                self.settings["subtitles_lang"] = lang or "en"

            if "speed_limit_kbps" in patch:
                try:
                    kbps = int(patch["speed_limit_kbps"])
                    self.settings["speed_limit_kbps"] = max(0, kbps)
                except (TypeError, ValueError):
                    pass

            self._save_settings()
            self._ensure_workers()
            result = dict(self.settings)

        self.bus.publish("settings_updated", result)
        return result

    def _base_ydl_opts(self) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "nocolor": True,
            "windowsfilenames": True,
            "logger": YtDlpSilentLogger(),
        }
        ffmpeg_path = _find_ffmpeg()
        if ffmpeg_path:
            opts["ffmpeg_location"] = ffmpeg_path
        browser = self.settings.get("cookies_browser", "none")
        if browser and browser != "none" and browser in ALLOWED_BROWSERS:
            opts["cookiesfrombrowser"] = (browser,)
        return opts

    def inspect_url(self, url: str, include_playlist: bool = False) -> dict[str, Any]:
        parsed = urllib.parse.urlparse(url.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Please enter a valid http:// or https:// video or playlist link.")

        query_params = urllib.parse.parse_qs(parsed.query)
        has_playlist_param = "list" in query_params and ("v" in query_params or "/watch" in parsed.path)

        opts = self._base_ydl_opts()
        opts["extract_flat"] = "in_playlist"
        opts["noplaylist"] = not include_playlist

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url.strip(), download=False)

        if not info:
            raise ValueError("Could not retrieve information for that link.")

        is_playlist = info.get("_type") == "playlist" or "entries" in info
        if is_playlist and not include_playlist and not has_playlist_param:
            # Explicit playlist URL (like /playlist?list=...)
            include_playlist = True

        if is_playlist:
            raw_entries = [e for e in (info.get("entries") or []) if e]
            entries: list[dict[str, Any]] = []
            for idx, entry in enumerate(raw_entries[:200], start=1):
                entry_url = entry.get("webpage_url") or entry.get("url") or ""
                if entry_url and not entry_url.startswith("http") and entry.get("id"):
                    if "youtube" in (info.get("extractor_key") or "").lower():
                        entry_url = f"https://www.youtube.com/watch?v={entry['id']}"
                thumbs = entry.get("thumbnails") or []
                thumb = entry.get("thumbnail") or (thumbs[-1].get("url") if thumbs else "")
                entries.append(
                    {
                        "index": idx,
                        "id": entry.get("id") or str(idx),
                        "title": _clean_title(entry.get("title"), f"Video {idx}"),
                        "url": entry_url,
                        "duration_string": entry.get("duration_string")
                        or _format_duration(entry.get("duration")),
                        "uploader": entry.get("uploader") or entry.get("channel") or "",
                        "thumbnail": thumb,
                    }
                )
            thumbs = info.get("thumbnails") or []
            cover = info.get("thumbnail") or (thumbs[-1].get("url") if thumbs else "")
            if not cover and entries:
                cover = entries[0].get("thumbnail", "")
            return {
                "is_playlist": True,
                "has_playlist_param": False,
                "title": _clean_title(info.get("title"), "Untitled Playlist"),
                "uploader": info.get("uploader") or info.get("channel") or "",
                "extractor": info.get("extractor_key") or "",
                "webpage_url": info.get("webpage_url") or url.strip(),
                "thumbnail": cover,
                "entry_count": len(raw_entries),
                "entries": entries,
                "qualities": self._default_qualities(),
                "has_subtitles": True,
            }

        # Single video metadata
        formats = info.get("formats") or []
        height_sizes: dict[int, int] = {}
        best_audio_size = 0
        for fmt in formats:
            acodec = fmt.get("acodec")
            vcodec = fmt.get("vcodec")
            size = fmt.get("filesize") or fmt.get("filesize_approx") or 0
            if vcodec == "none" and acodec and acodec != "none":
                best_audio_size = max(best_audio_size, int(size or 0))
            height = fmt.get("height")
            if height and vcodec and vcodec != "none":
                h = int(height)
                current = height_sizes.get(h, 0)
                if size and int(size) > current:
                    height_sizes[h] = int(size)

        standard_heights = [2160, 1440, 1080, 720, 480, 360]
        available_heights = sorted(height_sizes.keys(), reverse=True)
        qualities: list[dict[str, Any]] = [
            {
                "value": "best",
                "label": "Best Available",
                "detail": f"Up to {available_heights[0]}p" if available_heights else "Highest quality",
            }
        ]
        for h in standard_heights:
            # Find exact or closest available height <= h
            matching = [ah for ah in available_heights if ah == h]
            if matching:
                est = height_sizes[h] + best_audio_size if height_sizes[h] else 0
                label_tag = {
                    2160: "2160p (4K UHD)",
                    1440: "1440p (2K QHD)",
                    1080: "1080p (Full HD)",
                    720: "720p (HD)",
                    480: "480p (SD)",
                    360: "360p (Compact)",
                }.get(h, f"{h}p")
                qualities.append(
                    {
                        "value": str(h),
                        "label": label_tag,
                        "detail": f"~{_format_bytes(est)}" if est else "",
                    }
                )

        if len(qualities) == 1:
            qualities.extend(self._default_qualities()[1:])

        subtitles = info.get("subtitles") or {}
        auto_captions = info.get("automatic_captions") or {}
        has_subtitles = bool(subtitles or auto_captions)

        return {
            "is_playlist": False,
            "has_playlist_param": has_playlist_param,
            "title": _clean_title(info.get("title"), "Untitled Video"),
            "uploader": info.get("uploader") or info.get("channel") or "",
            "duration": info.get("duration"),
            "duration_string": info.get("duration_string") or _format_duration(info.get("duration")),
            "view_count": info.get("view_count"),
            "extractor": info.get("extractor_key") or "",
            "webpage_url": info.get("webpage_url") or url.strip(),
            "thumbnail": info.get("thumbnail") or "",
            "qualities": qualities,
            "has_subtitles": has_subtitles,
        }

    @staticmethod
    def _default_qualities() -> list[dict[str, Any]]:
        return [
            {"value": "best", "label": "Best Available", "detail": "Highest quality"},
            {"value": "2160", "label": "2160p (4K UHD)", "detail": ""},
            {"value": "1440", "label": "1440p (2K QHD)", "detail": ""},
            {"value": "1080", "label": "1080p (Full HD)", "detail": ""},
            {"value": "720", "label": "720p (HD)", "detail": ""},
            {"value": "480", "label": "480p (SD)", "detail": ""},
        ]

    def search_youtube(self, query: str, limit: int = 12) -> dict[str, Any]:
        clean_query = query.strip()
        if not clean_query:
            raise ValueError("Please enter keywords to search YouTube.")
        safe_limit = max(1, min(96, int(limit or 12)))

        opts = self._base_ydl_opts()
        opts["extract_flat"] = True
        opts["ignoreerrors"] = True

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch{safe_limit}:{clean_query}", download=False)

        raw_entries = [e for e in ((info or {}).get("entries") or []) if e]
        results: list[dict[str, Any]] = []
        for entry in raw_entries:
            vid_id = str(entry.get("id") or "")
            video_url = entry.get("url") or entry.get("webpage_url") or ""
            if video_url and not str(video_url).startswith("http") and vid_id:
                video_url = f"https://www.youtube.com/watch?v={vid_id}"
            elif not video_url and vid_id:
                video_url = f"https://www.youtube.com/watch?v={vid_id}"

            thumbs = entry.get("thumbnails") or []
            thumb = entry.get("thumbnail") or (thumbs[-1].get("url") if thumbs else "")
            if not thumb and vid_id:
                thumb = f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"

            is_live = entry.get("live_status") == "is_live"
            results.append(
                {
                    "id": vid_id or video_url,
                    "title": _clean_title(entry.get("title"), "Untitled video"),
                    "url": video_url,
                    "channel": entry.get("channel") or entry.get("uploader") or "",
                    "duration_string": "LIVE" if is_live else (entry.get("duration_string") or _format_duration(entry.get("duration"))),
                    "is_live": is_live,
                    "view_count_text": _format_views(entry.get("view_count")),
                    "thumbnail": thumb,
                }
            )

        return {"query": clean_query, "limit": safe_limit, "results": results}

    def enqueue_downloads(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        items = payload.get("items") or []
        if not isinstance(items, list) or not items:
            raise ValueError("Please provide at least one video link to download.")

        mode = payload.get("mode", "video_audio")
        if mode not in {"video_audio", "audio", "video_only"}:
            mode = "video_audio"

        quality = str(payload.get("quality", "best"))
        audio_format = str(payload.get("audio_format", "mp3")).lower()
        if audio_format not in {"mp3", "m4a", "wav", "flac"}:
            audio_format = "mp3"

        output_dir = str(payload.get("output_dir") or self.settings["download_dir"]).strip()
        resolved_dir = str(Path(output_dir).expanduser().resolve())
        Path(resolved_dir).mkdir(parents=True, exist_ok=True)

        embed_thumbnail = bool(payload.get("embed_thumbnail", self.settings["embed_thumbnail"]))
        embed_metadata = bool(payload.get("embed_metadata", self.settings["embed_metadata"]))
        download_subtitles = bool(payload.get("download_subtitles", False))

        clip_start_sec = _parse_timecode(payload.get("clip_start"))
        clip_end_sec = _parse_timecode(payload.get("clip_end"))
        if clip_start_sec is not None and clip_end_sec is not None and clip_end_sec <= clip_start_sec:
            raise ValueError("Clip end time must be greater than start time.")
        has_clip = clip_start_sec is not None or clip_end_sec is not None

        created: list[dict[str, Any]] = []
        for item in items:
            url = str(item.get("url", "")).strip()
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                continue

            job_id = uuid.uuid4().hex[:12]
            mode_label = (
                f"Audio ({audio_format.upper()})"
                if mode == "audio"
                else ("Video Only" if mode == "video_only" else ("Best MP4" if quality == "best" else f"{quality}p MP4"))
            )
            if has_clip:
                s_lbl = _format_duration(clip_start_sec or 0)
                e_lbl = _format_duration(clip_end_sec) if clip_end_sec is not None else "End"
                mode_label = f"{mode_label} · {s_lbl}-{e_lbl}"

            job: dict[str, Any] = {
                "id": job_id,
                "url": url,
                "title": _clean_title(item.get("title"), url),
                "uploader": str(item.get("uploader") or ""),
                "thumbnail": str(item.get("thumbnail") or ""),
                "duration_string": str(item.get("duration_string") or ""),
                "mode": mode,
                "quality": quality,
                "audio_format": audio_format,
                "format_label": mode_label,
                "output_dir": resolved_dir,
                "embed_thumbnail": embed_thumbnail,
                "embed_metadata": embed_metadata,
                "download_subtitles": download_subtitles,
                "clip_start_sec": clip_start_sec,
                "clip_end_sec": clip_end_sec,
                "status": "queued",
                "status_text": "Waiting in queue…",
                "progress": 0.0,
                "speed_text": "",
                "eta_text": "",
                "size_text": "",
                "filepath": "",
                "error": "",
                "raw_error": "",
                "created_at": time.time(),
            }
            with self._lock:
                self.jobs[job_id] = job
                self.job_order.insert(0, job_id)
                self._cancel_flags[job_id] = threading.Event()
                self._task_queue.put(job_id)
                created.append(dict(job))

        if not created:
            raise ValueError("No valid http:// or https:// links were found.")

        self._save_history()
        for job in created:
            self.bus.publish("job_added", job)
        return created

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(self.jobs[jid]) for jid in self.job_order if jid in self.jobs]

    def active_count(self) -> int:
        with self._lock:
            return sum(
                1
                for j in self.jobs.values()
                if j.get("status") in {"queued", "downloading", "processing"}
            )

    def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self.jobs.get(job_id)
            if not job:
                return None
            flag = self._cancel_flags.get(job_id)
            if flag:
                flag.set()
            if job["status"] == "queued":
                job["status"] = "cancelled"
                job["status_text"] = "Cancelled"
                updated = dict(job)
            else:
                job["status_text"] = "Cancelling…"
                updated = dict(job)
        self._save_history()
        self.bus.publish("job_update", updated)
        return updated

    def retry_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self.jobs.get(job_id)
            if not job or job["status"] not in {"error", "cancelled"}:
                return None
            job["status"] = "queued"
            job["status_text"] = "Waiting in queue…"
            job["progress"] = 0.0
            job["speed_text"] = ""
            job["eta_text"] = ""
            job["error"] = ""
            job["raw_error"] = ""
            self._cancel_flags[job_id] = threading.Event()
            self._task_queue.put(job_id)
            updated = dict(job)
        self._save_history()
        self.bus.publish("job_update", updated)
        return updated

    def remove_job(self, job_id: str) -> bool:
        with self._lock:
            job = self.jobs.get(job_id)
            if not job or job["status"] in {"queued", "downloading", "processing"}:
                return False
            self.jobs.pop(job_id, None)
            if job_id in self.job_order:
                self.job_order.remove(job_id)
            self._cancel_flags.pop(job_id, None)
        self._save_history()
        self.bus.publish("job_removed", {"id": job_id})
        return True

    def clear_finished(self) -> int:
        removed_ids: list[str] = []
        with self._lock:
            for jid in list(self.job_order):
                job = self.jobs.get(jid)
                if job and job["status"] in {"completed", "error", "cancelled"}:
                    self.jobs.pop(jid, None)
                    self.job_order.remove(jid)
                    self._cancel_flags.pop(jid, None)
                    removed_ids.append(jid)
        if removed_ids:
            self._save_history()
            self.bus.publish("jobs_cleared", {"ids": removed_ids})
        return len(removed_ids)

    def _emit_job(self, job_id: str, throttle: bool = False) -> None:
        now = time.monotonic()
        if throttle:
            last = self._last_sse_emit.get(job_id, 0.0)
            if now - last < 0.18:
                return
        self._last_sse_emit[job_id] = now
        with self._lock:
            job = self.jobs.get(job_id)
            if not job:
                return
            snapshot = dict(job)
        self.bus.publish("job_update", snapshot)

    def _worker_loop(self) -> None:
        while self._running:
            try:
                job_id = self._task_queue.get(timeout=0.5)
            except queue.Empty:
                continue

            try:
                self._run_job(job_id)
            finally:
                self._task_queue.task_done()

    def _run_job(self, job_id: str) -> None:
        with self._lock:
            job = self.jobs.get(job_id)
            cancel_flag = self._cancel_flags.get(job_id)
            if not job or (cancel_flag and cancel_flag.is_set()):
                if job:
                    job["status"] = "cancelled"
                    job["status_text"] = "Cancelled"
                    self._emit_job(job_id)
                    self._save_history()
                return

            job["status"] = "downloading"
            job["status_text"] = "Fetching stream info…"
            job["progress"] = 0.0
            snapshot = dict(job)

        self._emit_job(job_id)

        logger = YtDlpSilentLogger()
        opts = self._base_ydl_opts()
        opts["logger"] = logger
        opts["noplaylist"] = True

        template = FILENAME_TEMPLATES.get(
            self.settings.get("filename_style", "clean"), "%(title)s.%(ext)s"
        )
        output_dir = snapshot["output_dir"]
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        opts["outtmpl"] = str(Path(output_dir) / template)

        speed_kbps = int(self.settings.get("speed_limit_kbps", 0) or 0)
        if speed_kbps > 0:
            opts["ratelimit"] = speed_kbps * 1024

        mode = snapshot["mode"]
        quality = snapshot["quality"]
        audio_format = snapshot["audio_format"]
        prefer_h264 = bool(self.settings.get("prefer_h264", False))

        postprocessors: list[dict[str, Any]] = []

        if mode == "audio":
            opts["format"] = "ba/b"
            postprocessors.append(
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": audio_format,
                    "preferredquality": "320" if audio_format == "mp3" else "0",
                }
            )
            if snapshot["embed_metadata"]:
                postprocessors.append({"key": "FFmpegMetadata"})
            if snapshot["embed_thumbnail"] and audio_format in {"mp3", "m4a", "flac"}:
                opts["writethumbnail"] = True
                postprocessors.append({"key": "EmbedThumbnail"})
        elif mode == "video_only":
            if quality == "best":
                opts["format"] = "bv*[ext=mp4]/bv*" if prefer_h264 else "bv*"
            else:
                opts["format"] = f"bv*[height<={quality}]/bv*"
            opts["merge_output_format"] = "mp4"
        else:
            # video_audio
            if quality == "best":
                opts["format"] = "bv*+ba/b"
            else:
                if prefer_h264 and int(quality) <= 1080:
                    opts["format"] = (
                        f"bv*[height<={quality}][vcodec^=avc1]+ba[ext=m4a]/"
                        f"bv*[height<={quality}]+ba/b[height<={quality}]/bv*+ba/b"
                    )
                else:
                    opts["format"] = f"bv*[height<={quality}]+ba/b[height<={quality}]/bv*+ba/b"
            opts["merge_output_format"] = "mp4"
            if snapshot["embed_metadata"]:
                postprocessors.append({"key": "FFmpegMetadata"})
            if snapshot["embed_thumbnail"]:
                opts["writethumbnail"] = True
                postprocessors.append({"key": "EmbedThumbnail"})

        if snapshot.get("download_subtitles"):
            opts["writesubtitles"] = True
            opts["writeautomaticsub"] = True
            langs = [
                lang.strip()
                for lang in str(self.settings.get("subtitles_lang", "en")).split(",")
                if lang.strip()
            ]
            opts["subtitleslangs"] = langs or ["en"]
            if mode == "video_audio":
                postprocessors.append({"key": "FFmpegEmbedSubtitle"})

        if snapshot.get("clip_start_sec") is not None or snapshot.get("clip_end_sec") is not None:
            start_s = float(snapshot.get("clip_start_sec") or 0.0)
            end_s = (
                float(snapshot["clip_end_sec"])
                if snapshot.get("clip_end_sec") is not None
                else float("inf")
            )
            opts["download_ranges"] = yt_dlp.utils.download_range_func(None, [(start_s, end_s)])
            opts["force_keyframes_at_cuts"] = True

        if postprocessors:
            opts["postprocessors"] = postprocessors

        final_filepath: list[str] = []

        def progress_hook(d: dict[str, Any]) -> None:
            if cancel_flag and cancel_flag.is_set():
                raise DownloadCancelled("Download cancelled by user")

            status = d.get("status")
            with self._lock:
                cur = self.jobs.get(job_id)
                if not cur:
                    return
                if status == "downloading":
                    total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                    downloaded = d.get("downloaded_bytes") or 0
                    pct = (downloaded / total * 100.0) if total > 0 else 0.0
                    pct = max(0.0, min(99.5, pct))
                    speed = d.get("speed")
                    eta = d.get("eta")

                    cur["status"] = "downloading"
                    cur["progress"] = round(pct, 1)
                    cur["speed_text"] = f"{_format_bytes(speed)}/s" if speed else ""
                    cur["eta_text"] = _format_duration(eta) if eta is not None else ""
                    if total:
                        cur["size_text"] = f"{_format_bytes(downloaded)} / {_format_bytes(total)}"
                    elif downloaded:
                        cur["size_text"] = _format_bytes(downloaded)
                    cur["status_text"] = (
                        f"Downloading… {cur['progress']:.0f}%"
                        if total
                        else f"Downloading… {cur['size_text']}"
                    )
                elif status == "finished":
                    cur["status"] = "processing"
                    cur["progress"] = 99.0
                    cur["speed_text"] = ""
                    cur["eta_text"] = ""
                    cur["status_text"] = "Processing with FFmpeg…"
                    if d.get("filename"):
                        final_filepath.append(d["filename"])

            self._emit_job(job_id, throttle=True)

        def postprocessor_hook(d: dict[str, Any]) -> None:
            if cancel_flag and cancel_flag.is_set():
                raise DownloadCancelled("Download cancelled by user")
            if d.get("status") == "finished":
                info_dict = d.get("info_dict") or {}
                fp = info_dict.get("filepath") or info_dict.get("_filename")
                if fp:
                    final_filepath.append(fp)

        opts["progress_hooks"] = [progress_hook]
        opts["postprocessor_hooks"] = [postprocessor_hook]

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(snapshot["url"], download=True)
                if info:
                    with self._lock:
                        cur = self.jobs.get(job_id)
                        if cur:
                            if info.get("title"):
                                cur["title"] = _clean_title(info["title"], cur["title"])
                            if info.get("uploader") or info.get("channel"):
                                cur["uploader"] = info.get("uploader") or info.get("channel") or ""
                            if info.get("thumbnail"):
                                cur["thumbnail"] = info["thumbnail"]
                            if info.get("duration") and not cur.get("duration_string"):
                                cur["duration_string"] = _format_duration(info.get("duration"))
                    req_dls = info.get("requested_downloads") or []
                    if req_dls and req_dls[0].get("filepath"):
                        final_filepath.append(req_dls[0]["filepath"])
                    elif info.get("_filename"):
                        final_filepath.append(info["_filename"])

            resolved_final = ""
            for candidate in reversed(final_filepath):
                if candidate and Path(candidate).exists():
                    resolved_final = str(Path(candidate).resolve())
                    break
            if not resolved_final and final_filepath:
                resolved_final = str(Path(final_filepath[-1]).resolve())

            with self._lock:
                cur = self.jobs.get(job_id)
                if cur:
                    cur["status"] = "completed"
                    cur["progress"] = 100.0
                    cur["speed_text"] = ""
                    cur["eta_text"] = ""
                    cur["filepath"] = resolved_final
                    if resolved_final and Path(resolved_final).exists():
                        cur["size_text"] = _format_bytes(Path(resolved_final).stat().st_size)
                        if cur["title"] == cur["url"] or not re.sub(r"[\s\u2800\u200b-\u200f\ufeff]+", "", cur["title"]):
                            cur["title"] = _clean_title(Path(resolved_final).stem, "Untitled media")
                    cur["status_text"] = "Completed"

        except DownloadCancelled:
            with self._lock:
                cur = self.jobs.get(job_id)
                if cur:
                    cur["status"] = "cancelled"
                    cur["speed_text"] = ""
                    cur["eta_text"] = ""
                    cur["status_text"] = "Cancelled"
        except Exception as exc:
            raw_err = str(exc) or (logger.errors[-1] if logger.errors else "Unknown error")
            with self._lock:
                cur = self.jobs.get(job_id)
                if cur:
                    if cancel_flag and cancel_flag.is_set():
                        cur["status"] = "cancelled"
                        cur["status_text"] = "Cancelled"
                    else:
                        cur["status"] = "error"
                        cur["status_text"] = "Failed"
                        cur["error"] = _friendly_error(raw_err)
                        cur["raw_error"] = raw_err
                    cur["speed_text"] = ""
                    cur["eta_text"] = ""

        self._save_history()
        self._emit_job(job_id)


def _pick_folder_native(initial_dir: str) -> str | None:
    """Launch an isolated subprocess for tkinter folder selection on Windows."""
    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    if IS_FROZEN:
        cmd = [sys.executable, "--pick-folder", initial_dir]
    else:
        exe = shutil.which("pythonw") or sys.executable
        cmd = [exe, str(Path(__file__).resolve()), "--pick-folder", initial_dir]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        creationflags=creation_flags,
        timeout=120,
    )
    selected = (proc.stdout or "").strip()
    return selected or None


def _open_in_explorer(target_path: str) -> None:
    path = Path(target_path).resolve()
    if os.name == "nt":
        if path.is_file():
            # Pass raw command string so subprocess.list2cmdline does not quote /select,
            subprocess.Popen(f'explorer.exe /select,"{path}"')
        elif path.is_dir():
            os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)] if path.is_file() else ["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent if path.is_file() else path)])


def _open_file_native(target_path: str) -> None:
    path = Path(target_path).resolve()
    if not path.is_file():
        raise FileNotFoundError("File not found on disk.")
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def make_handler(
    manager: DownloadManager,
    bus: EventBus,
    shutdown_cb: Any,
) -> type[BaseHTTPRequestHandler]:
    class AppHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0 or length > 2_000_000:
                return {}
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}

        def _serve_static(self, rel_path: str) -> None:
            target = (STATIC_DIR / rel_path.lstrip("/")).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                return
            mime, _ = mimetypes.guess_type(str(target))
            if target.suffix == ".svg":
                mime = "image/svg+xml"
            elif target.suffix == ".js":
                mime = "application/javascript; charset=utf-8"
            elif target.suffix == ".css":
                mime = "text/css; charset=utf-8"
            elif target.suffix == ".html":
                mime = "text/html; charset=utf-8"

            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/":
                self._serve_static("index.html")
                return
            if path in {"/styles.css", "/app.js", "/favicon.svg"}:
                self._serve_static(path.lstrip("/"))
                return

            if path == "/api/health":
                ffmpeg_path = _find_ffmpeg()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "app": "tapebox",
                        "version": APP_VERSION,
                        "yt_dlp_version": yt_dlp.version.__version__,
                        "ffmpeg_available": bool(ffmpeg_path),
                        "ffmpeg_path": ffmpeg_path or "",
                    },
                )
                return

            if path == "/api/settings":
                self._send_json(HTTPStatus.OK, manager.settings)
                return

            if path == "/api/jobs":
                self._send_json(HTTPStatus.OK, {"jobs": manager.list_jobs()})
                return

            m_media = re.fullmatch(r"/api/media/([a-f0-9]+)", path)
            if m_media:
                job_id = m_media.group(1)
                jobs = {j["id"]: j for j in manager.list_jobs()}
                job = jobs.get(job_id)
                fp = Path(job["filepath"]).resolve() if job and job.get("filepath") else None
                if not fp or not fp.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND, "Media file not found")
                    return
                file_size = fp.stat().st_size
                mime, _ = mimetypes.guess_type(str(fp))
                if fp.suffix.lower() == ".mp4":
                    mime = "video/mp4"
                elif fp.suffix.lower() == ".webm":
                    mime = "video/webm"
                elif fp.suffix.lower() == ".mp3":
                    mime = "audio/mpeg"
                elif fp.suffix.lower() == ".m4a":
                    mime = "audio/mp4"
                elif fp.suffix.lower() == ".flac":
                    mime = "audio/flac"
                elif fp.suffix.lower() == ".wav":
                    mime = "audio/wav"

                range_hdr = self.headers.get("Range")
                start = 0
                end = file_size - 1
                status = HTTPStatus.OK
                if range_hdr:
                    m_range = re.match(r"bytes=(\d*)-(\d*)", range_hdr)
                    if m_range:
                        if m_range.group(1):
                            start = int(m_range.group(1))
                        if m_range.group(2):
                            end = min(end, int(m_range.group(2)))
                        if start > end or start >= file_size:
                            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                            self.send_header("Content-Range", f"bytes */{file_size}")
                            self.end_headers()
                            return
                        status = HTTPStatus.PARTIAL_CONTENT

                length = end - start + 1
                self.send_response(status)
                self.send_header("Content-Type", mime or "application/octet-stream")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(length))
                if status == HTTPStatus.PARTIAL_CONTENT:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                self.end_headers()

                with fp.open("rb") as fh:
                    fh.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = fh.read(min(65536, remaining))
                        if not chunk:
                            break
                        try:
                            self.wfile.write(chunk)
                        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                            break
                        remaining -= len(chunk)
                return

            if path == "/api/events":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()

                sub = bus.subscribe()
                try:
                    self.wfile.write(b": connected\n\n")
                    self.wfile.flush()
                    while True:
                        try:
                            msg = sub.get(timeout=15)
                            frame = f"data: {msg}\n\n".encode("utf-8")
                            self.wfile.write(frame)
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    bus.unsubscribe(sub)
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            try:
                if path == "/api/settings":
                    body = self._read_json()
                    updated = manager.update_settings(body)
                    self._send_json(HTTPStatus.OK, updated)
                    return

                if path == "/api/pick-folder":
                    initial = manager.settings.get("download_dir", str(Path.home() / "Downloads"))
                    if not Path(initial).exists():
                        initial = str(Path.home() / "Downloads")
                    chosen = _pick_folder_native(initial)
                    if chosen:
                        updated = manager.update_settings({"download_dir": chosen})
                        self._send_json(HTTPStatus.OK, {"path": updated["download_dir"], "cancelled": False})
                    else:
                        self._send_json(HTTPStatus.OK, {"cancelled": True})
                    return

                if path == "/api/open-folder":
                    body = self._read_json()
                    target = str(body.get("path") or manager.settings["download_dir"])
                    resolved = Path(target).resolve()
                    allowed_root = Path(manager.settings["download_dir"]).resolve()
                    jobs = manager.list_jobs()
                    known_paths = {
                        Path(j["filepath"]).resolve()
                        for j in jobs
                        if j.get("filepath")
                    }
                    known_dirs = {
                        Path(j["output_dir"]).resolve()
                        for j in jobs
                        if j.get("output_dir")
                    }
                    is_allowed = (
                        resolved == allowed_root
                        or allowed_root in resolved.parents
                        or resolved in known_paths
                        or resolved in known_dirs
                    )
                    if not is_allowed:
                        self._send_json(HTTPStatus.FORBIDDEN, {"error": "Path is outside allowed folders."})
                        return
                    if not resolved.exists():
                        if resolved.parent.exists() and (
                            resolved.parent == allowed_root
                            or allowed_root in resolved.parent.parents
                            or resolved.parent in known_dirs
                        ):
                            resolved = resolved.parent
                        else:
                            resolved = allowed_root
                            resolved.mkdir(parents=True, exist_ok=True)
                    _open_in_explorer(str(resolved))
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/open-file":
                    body = self._read_json()
                    job_id = str(body.get("job_id") or "")
                    jobs = {j["id"]: j for j in manager.list_jobs()}
                    job = jobs.get(job_id)
                    if not job or not job.get("filepath"):
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Downloaded file not found."})
                        return
                    _open_file_native(job["filepath"])
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/inspect":
                    body = self._read_json()
                    url = str(body.get("url") or "")
                    include_playlist = bool(body.get("include_playlist", False))
                    result = manager.inspect_url(url, include_playlist=include_playlist)
                    self._send_json(HTTPStatus.OK, result)
                    return

                if path == "/api/search":
                    body = self._read_json()
                    query = str(body.get("query") or "")
                    limit = int(body.get("limit") or 12)
                    result = manager.search_youtube(query, limit=limit)
                    self._send_json(HTTPStatus.OK, result)
                    return

                if path == "/api/download":
                    body = self._read_json()
                    created = manager.enqueue_downloads(body)
                    self._send_json(HTTPStatus.OK, {"jobs": created})
                    return

                if path == "/api/jobs/clear":
                    count = manager.clear_finished()
                    self._send_json(HTTPStatus.OK, {"cleared": count})
                    return

                m_cancel = re.fullmatch(r"/api/jobs/([a-f0-9]+)/cancel", path)
                if m_cancel:
                    job = manager.cancel_job(m_cancel.group(1))
                    if not job:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Job not found."})
                    else:
                        self._send_json(HTTPStatus.OK, {"job": job})
                    return

                m_retry = re.fullmatch(r"/api/jobs/([a-f0-9]+)/retry", path)
                if m_retry:
                    job = manager.retry_job(m_retry.group(1))
                    if not job:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Job cannot be retried."})
                    else:
                        self._send_json(HTTPStatus.OK, {"job": job})
                    return

                m_remove = re.fullmatch(r"/api/jobs/([a-f0-9]+)/remove", path)
                if m_remove:
                    ok = manager.remove_job(m_remove.group(1))
                    self._send_json(HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST, {"ok": ok})
                    return

                if path == "/api/update-ytdlp":
                    if IS_FROZEN:
                        try:
                            req = urllib.request.Request(
                                "https://api.github.com/repos/dwapang/tapebox/releases/latest",
                                headers={"User-Agent": f"Tapebox/{APP_VERSION}"},
                            )
                            with urllib.request.urlopen(req, timeout=8) as resp:
                                rel = json.loads(resp.read().decode("utf-8"))
                            tag = str(rel.get("tag_name") or "").lstrip("v")
                            if tag and tag != APP_VERSION:
                                msg = f"New Tapebox release v{tag} is available on GitHub (current: v{APP_VERSION})."
                            else:
                                msg = f"Tapebox v{APP_VERSION} is up to date (yt-dlp {yt_dlp.version.__version__})."
                            self._send_json(HTTPStatus.OK, {"ok": True, "message": msg})
                        except Exception:
                            self._send_json(
                                HTTPStatus.OK,
                                {
                                    "ok": True,
                                    "message": f"Tapebox v{APP_VERSION} (yt-dlp {yt_dlp.version.__version__}). Check GitHub Releases for updates.",
                                },
                            )
                        return

                    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                    proc = subprocess.run(
                        [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"],
                        capture_output=True,
                        text=True,
                        creationflags=creation_flags,
                        timeout=120,
                    )
                    if proc.returncode != 0:
                        self._send_json(
                            HTTPStatus.INTERNAL_SERVER_ERROR,
                            {"error": proc.stderr.strip() or "Update failed."},
                        )
                    else:
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "ok": True,
                                "message": "yt-dlp updated. Restart Tapebox to use the newest version.",
                                "output": proc.stdout.strip(),
                            },
                        )
                    return

                if path == "/api/shutdown":
                    body = self._read_json()
                    force = bool(body.get("force", False))
                    active = manager.active_count()
                    if active > 0 and not force:
                        self._send_json(
                            HTTPStatus.CONFLICT,
                            {
                                "error": f"{active} download(s) are still running.",
                                "active_count": active,
                            },
                        )
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    threading.Thread(target=shutdown_cb, daemon=True).start()
                    return

                self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except yt_dlp.utils.DownloadError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": _friendly_error(str(exc)), "raw_error": str(exc)},
                )
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"error": _friendly_error(str(exc)), "raw_error": str(exc)},
                )

    return AppHandler


def _find_app_browser() -> str | None:
    """Locate Edge or Chrome on Windows to open in chromeless --app mode."""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in candidates:
        if Path(c).is_file():
            return c
    return shutil.which("msedge") or shutil.which("chrome")


def _open_app_window(url: str) -> None:
    browser = _find_app_browser()
    if browser:
        try:
            subprocess.Popen([browser, f"--app={url}"])
            return
        except Exception:
            pass
    webbrowser.open(url)


def _check_existing_instance() -> str | None:
    if not RUNTIME_FILE.exists():
        return None
    try:
        info = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
        port = int(info.get("port", 0))
        if not port:
            return None
        url = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{url}/api/health", timeout=1.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("app") == "tapebox":
                return url
    except Exception:
        pass
    return None


def _pick_free_port(preferred: int = DEFAULT_PORT) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> None:
    if "--pick-folder" in sys.argv:
        import tkinter as tk
        from tkinter import filedialog

        idx = sys.argv.index("--pick-folder")
        initial_dir = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else str(Path.home() / "Downloads")
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        chosen = filedialog.askdirectory(initialdir=initial_dir, title="Choose Download Folder")
        sys.stdout.write((chosen or "") + "\n")
        sys.stdout.flush()
        root.destroy()
        return

    no_browser = "--no-browser" in sys.argv
    port_override = None
    for arg in sys.argv[1:]:
        if arg.startswith("--port="):
            port_override = int(arg.split("=", 1)[1])

    if not no_browser and port_override is None:
        existing = _check_existing_instance()
        if existing:
            _open_app_window(existing)
            return

    port = port_override if port_override is not None else _pick_free_port(DEFAULT_PORT)
    bus = EventBus()
    manager = DownloadManager(bus)

    server_holder: list[ThreadingHTTPServer] = []

    def shutdown_cb() -> None:
        time.sleep(0.15)
        if server_holder:
            server_holder[0].shutdown()

    handler_cls = make_handler(manager, bus, shutdown_cb)
    server = ThreadingHTTPServer(("127.0.0.1", port), handler_cls)
    server.daemon_threads = True
    server_holder.append(server)

    _ensure_data_dir()
    RUNTIME_FILE.write_text(json.dumps({"port": port, "pid": os.getpid()}), encoding="utf-8")

    url = f"http://127.0.0.1:{port}"
    print(f"{APP_NAME} running at {url}")

    if not no_browser:
        threading.Timer(0.25, _open_app_window, args=(url,)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        try:
            if RUNTIME_FILE.exists():
                RUNTIME_FILE.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    main()
