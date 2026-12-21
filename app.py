"""Tapebox — Modern personal desktop media downloader powered by yt-dlp and ffmpeg."""

from __future__ import annotations

import collections
import json
import math
import mimetypes
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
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
# Skip redirection for --pick-folder helper subprocesses so stdout stays clean and logs aren't touched.
if "--pick-folder" not in sys.argv and (sys.stdout is None or sys.stderr is None):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _log_file = open(DATA_DIR / "app.log", "a", encoding="utf-8", buffering=1)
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
    """Raised inside yt-dlp progress hook or runner when a user cancels a job."""


_ACTIVE_JOB_CTX = threading.local()
_TRACKED_POPEN_LOCK = threading.Lock()
_TRACKED_POPEN_INSTALLED = False


def _terminate_process_tree(proc: subprocess.Popen[Any]) -> None:
    """Forcefully terminate a subprocess and any child processes (such as Scoop shims)."""
    pid = getattr(proc, "pid", None)
    if pid and os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=5,
            )
        except Exception:
            pass
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:
        pass


def _parse_ffmpeg_out_time(raw: str) -> float | None:
    """Parse ffmpeg -progress time strings (HH:MM:SS.ffffff) into seconds."""
    text = raw.strip()
    if not text or text == "N/A":
        return None
    parts = text.split(":")
    if len(parts) != 3:
        return None
    try:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        return None


def _parse_ffmpeg_speed(raw: str) -> float | None:
    """Parse ffmpeg -progress speed value (e.g. '3.95x') into a float multiplier."""
    text = raw.strip()
    if not text or text == "N/A":
        return None
    if text.endswith("x"):
        text = text[:-1]
    try:
        val = float(text)
        return val if val > 0 else None
    except ValueError:
        return None


def _inject_ffmpeg_progress_args(args: list[str]) -> tuple[list[str], float | None, str | None]:
    """Enable -loglevel error and -progress pipe:1 on FFmpegFD calls and inspect output target."""
    cleaned: list[str] = []
    max_t: float | None = None
    i = 0
    n = len(args)
    while i < n:
        tok = str(args[i])
        if tok == "-loglevel" and i + 1 < n and str(args[i + 1]).lower() == "quiet":
            cleaned.extend(["-loglevel", "error"])
            i += 2
            continue
        if tok == "-t" and i + 1 < n:
            try:
                t_val = float(args[i + 1])
                if t_val > 0 and t_val != float("inf"):
                    max_t = t_val if max_t is None else max(max_t, t_val)
            except ValueError:
                pass
        cleaned.append(tok)
        i += 1

    out_target: str | None = None
    if len(cleaned) >= 2:
        raw_last = cleaned[-1]
        out_target = raw_last[5:] if raw_last.startswith("file:") else raw_last

    insert_at = 2 if len(cleaned) >= 2 and cleaned[1] == "-y" else 1
    injected = cleaned[:insert_at] + ["-progress", "pipe:1", "-nostats"] + cleaned[insert_at:]
    return injected, max_t, out_target


class _JobExecutionContext:
    """Per-job state bridging yt-dlp/ffmpeg subprocesses with DownloadManager."""

    def __init__(
        self,
        job_id: str,
        cancel_flag: threading.Event,
        clip_mode: bool = False,
        target_duration_sec: float | None = None,
        progress_cb: Any = None,
    ) -> None:
        self.job_id = job_id
        self.cancel_flag = cancel_flag
        self.clip_mode = clip_mode
        self.target_duration_sec = target_duration_sec
        self.progress_cb = progress_cb
        self._proc_lock = threading.Lock()
        self.active_procs: set[subprocess.Popen[Any]] = set()
        self.temp_files: list[str] = []
        self._error_lines: collections.deque[str] = collections.deque(maxlen=6)

    def add_error_line(self, line: str) -> None:
        with self._proc_lock:
            self._error_lines.append(line)

    def error_tail(self) -> str:
        with self._proc_lock:
            return "\n".join(self._error_lines)

    def add_proc(self, proc: subprocess.Popen[Any]) -> None:
        with self._proc_lock:
            self.active_procs.add(proc)

    def remove_proc(self, proc: subprocess.Popen[Any]) -> None:
        with self._proc_lock:
            self.active_procs.discard(proc)

    def add_temp_file(self, path: str | None) -> None:
        if not path:
            return
        with self._proc_lock:
            if path not in self.temp_files:
                self.temp_files.append(path)

    def terminate_all(self) -> None:
        with self._proc_lock:
            procs = list(self.active_procs)
        for proc in procs:
            _terminate_process_tree(proc)

    def abort_async(self) -> None:
        threading.Thread(target=self.terminate_all, name=f"kill-{self.job_id}", daemon=True).start()

    def cleanup_temp_files(self) -> None:
        with self._proc_lock:
            paths = list(self.temp_files)
        for raw_path in paths:
            for candidate in (Path(raw_path), Path(f"{raw_path}.ytdl")):
                try:
                    if candidate.is_file() and (
                        candidate.name.endswith(".part")
                        or candidate.name.endswith(".ytdl")
                        or ".part-" in candidate.name
                    ):
                        candidate.unlink()
                except OSError:
                    pass


_BaseYtDlpPopen = yt_dlp.utils.Popen


class _TrackedYtDlpPopen(_BaseYtDlpPopen):  # type: ignore[valid-type, misc]
    """Tracks yt-dlp ffmpeg subprocesses for instant cancellation and live clip progress."""

    def __init__(self, args: Any, *remaining: Any, **kwargs: Any) -> None:
        ctx: _JobExecutionContext | None = getattr(_ACTIVE_JOB_CTX, "ctx", None)
        if ctx and ctx.cancel_flag.is_set():
            raise DownloadCancelled("Download cancelled by user")

        self._tapebox_ctx = ctx
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None

        monitor_progress = False
        if (
            ctx is not None
            and kwargs.get("stdout") is None
            and isinstance(args, (list, tuple))
            and args
        ):
            raw_exe = args[0].decode("utf-8", "replace") if isinstance(args[0], (bytes, bytearray)) else str(args[0])
            raw_last = args[-1].decode("utf-8", "replace") if isinstance(args[-1], (bytes, bytearray)) else str(args[-1])
            if (
                "ffmpeg" in Path(raw_exe).name.lower()
                and "-progress" not in args
                and b"-progress" not in args
                and raw_last not in {"-", "pipe:", "pipe:1"}
            ):
                decoded_args = [
                    a.decode("utf-8", "replace") if isinstance(a, (bytes, bytearray)) else str(a)
                    for a in args
                ]
                injected, max_t, out_target = _inject_ffmpeg_progress_args(decoded_args)
                args = injected
                if ctx.target_duration_sec is None and max_t is not None:
                    ctx.target_duration_sec = max_t
                if out_target:
                    ctx.add_temp_file(out_target)
                kwargs["stdout"] = subprocess.PIPE
                if kwargs.get("stderr") is None:
                    kwargs["stderr"] = subprocess.PIPE
                monitor_progress = True

        super().__init__(args, *remaining, **kwargs)

        if ctx is not None:
            ctx.add_proc(self)
            if ctx.cancel_flag.is_set():
                _terminate_process_tree(self)
                try:
                    super().wait(timeout=2.0)
                except Exception:
                    pass
                for stream in (self.stdin, self.stdout, self.stderr):
                    try:
                        if stream is not None:
                            stream.close()
                    except Exception:
                        pass
                ctx.remove_proc(self)
                raise DownloadCancelled("Download cancelled by user")

            if monitor_progress:
                if self.stderr is not None:
                    self._stderr_thread = threading.Thread(
                        target=self._drain_stderr, daemon=True
                    )
                    self._stderr_thread.start()
                if self.stdout is not None:
                    self._stdout_thread = threading.Thread(
                        target=self._read_progress, daemon=True
                    )
                    self._stdout_thread.start()

    def _drain_stderr(self) -> None:
        ctx = self._tapebox_ctx
        stream = self.stderr
        if stream is None:
            return
        try:
            for raw_line in stream:
                line = (
                    raw_line.decode("utf-8", "replace")
                    if isinstance(raw_line, (bytes, bytearray))
                    else str(raw_line)
                ).strip()
                if line and ctx is not None:
                    ctx.add_error_line(line)
        except Exception:
            pass

    def _read_progress(self) -> None:
        ctx = self._tapebox_ctx
        stream = self.stdout
        if stream is None or ctx is None:
            return
        block: dict[str, str] = {}
        try:
            for raw_line in stream:
                if ctx.cancel_flag.is_set():
                    _terminate_process_tree(self)
                    break
                line = (
                    raw_line.decode("utf-8", "replace")
                    if isinstance(raw_line, (bytes, bytearray))
                    else str(raw_line)
                ).strip()
                if not line or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                block[k] = v
                if k == "progress":
                    out_sec: float | None = None
                    if "out_time_us" in block and block["out_time_us"] not in {"", "N/A"}:
                        try:
                            out_sec = max(0.0, int(block["out_time_us"]) / 1_000_000.0)
                        except ValueError:
                            out_sec = None
                    if out_sec is None and "out_time" in block:
                        out_sec = _parse_ffmpeg_out_time(block["out_time"])
                    total_size = 0
                    if "total_size" in block and block["total_size"] not in {"", "N/A"}:
                        try:
                            total_size = max(0, int(block["total_size"]))
                        except ValueError:
                            total_size = 0
                    speed_mult = _parse_ffmpeg_speed(block.get("speed", ""))
                    if ctx.progress_cb is not None:
                        ctx.progress_cb(
                            out_sec,
                            total_size,
                            speed_mult,
                            block.get("speed", "").strip(),
                        )
                    block.clear()
        except Exception:
            pass

    def wait(self, timeout: float | None = None) -> int:
        try:
            return super().wait(timeout=timeout)
        finally:
            if self.poll() is not None:
                if self._stdout_thread is not None:
                    self._stdout_thread.join(timeout=1.5)
                if self._stderr_thread is not None:
                    self._stderr_thread.join(timeout=1.5)
                if self._tapebox_ctx is not None:
                    self._tapebox_ctx.remove_proc(self)


def _install_tracked_popen() -> None:
    """Install tracked Popen across yt-dlp external downloader and postprocessor modules."""
    global _TRACKED_POPEN_INSTALLED
    with _TRACKED_POPEN_LOCK:
        if _TRACKED_POPEN_INSTALLED:
            return
        import yt_dlp.downloader.external as ytdlp_external
        import yt_dlp.postprocessor.ffmpeg as ytdlp_ffmpeg

        yt_dlp.utils.Popen = _TrackedYtDlpPopen  # type: ignore[attr-defined]
        ytdlp_external.Popen = _TrackedYtDlpPopen  # type: ignore[attr-defined]
        ytdlp_ffmpeg.Popen = _TrackedYtDlpPopen  # type: ignore[attr-defined]
        _TRACKED_POPEN_INSTALLED = True


_install_tracked_popen()


def _ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def _atomic_write_json(path: Path, payload: Any) -> None:
    """Write JSON atomically via a sibling temp file so crashes cannot truncate state."""
    _ensure_data_dir()
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _format_duration(seconds: float | int | None) -> str:
    if seconds is None:
        return ""
    try:
        val = float(seconds)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(val):
        return ""
    total = max(0, int(val))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _format_bytes(size: float | int | None) -> str:
    if size is None:
        return ""
    try:
        value = float(size)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(value) or value <= 0:
        return ""
    units = ["B", "KB", "MB", "GB", "TB"]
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
    if any(not math.isfinite(n) for n in nums):
        raise ValueError(f"Invalid timecode '{text}'. Use MM:SS or HH:MM:SS.")
    if any(n < 0 for n in nums):
        raise ValueError("Clip times cannot be negative.")
    if len(nums) == 2:
        if nums[1] >= 60:
            raise ValueError(f"Invalid timecode '{text}'. Seconds must be less than 60.")
        return nums[0] * 60 + nums[1]
    if nums[1] >= 60 or nums[2] >= 60:
        raise ValueError(f"Invalid timecode '{text}'. Minutes and seconds must be less than 60.")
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
        self._subscribers: list[queue.Queue[str | None]] = []

    def subscribe(self) -> queue.Queue[str | None]:
        q: queue.Queue[str | None] = queue.Queue(maxsize=200)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[str | None]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event: str, payload: Any) -> None:
        data = json.dumps({"event": event, "data": payload}, ensure_ascii=False)
        with self._lock:
            dead: list[queue.Queue[str | None]] = []
            for q in self._subscribers:
                try:
                    q.put_nowait(data)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self._subscribers.remove(q)
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(None)
                except queue.Full:
                    pass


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
        self._save_lock = threading.Lock()
        self.settings = self._load_settings()
        self.jobs: dict[str, dict[str, Any]] = {}
        self.job_order: list[str] = []
        self._cancel_flags: dict[str, threading.Event] = {}
        self._job_contexts: dict[str, _JobExecutionContext] = {}
        self._task_queue: queue.Queue[tuple[str, threading.Event]] = queue.Queue()
        self._workers: list[threading.Thread] = []
        self._running = True
        self._last_sse_emit: dict[str, float] = {}

        self._load_history()
        self._ensure_workers()

    @staticmethod
    def _bump_seq(job: dict[str, Any]) -> int:
        next_seq = int(job.get("seq") or 0) + 1
        job["seq"] = next_seq
        return next_seq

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
        with self._save_lock:
            with self._lock:
                snapshot = dict(self.settings)
            _atomic_write_json(SETTINGS_FILE, snapshot)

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
                    item.setdefault("seq", 0)
                    self.jobs[item["id"]] = item
                    self.job_order.append(item["id"])
        except Exception:
            pass

    def _save_history(self) -> None:
        with self._save_lock:
            with self._lock:
                snapshot = [dict(self.jobs[jid]) for jid in self.job_order if jid in self.jobs][:100]
            _atomic_write_json(HISTORY_FILE, snapshot)

    def _desired_worker_count(self) -> int:
        return max(1, min(4, int(self.settings.get("concurrent_downloads", 2))))

    def _ensure_workers(self) -> None:
        with self._lock:
            desired = self._desired_worker_count()
            self._workers = [t for t in self._workers if t.is_alive()]
            while len(self._workers) < desired:
                idx = len(self._workers) + 1
                t = threading.Thread(target=self._worker_loop, name=f"dl-worker-{idx}", daemon=True)
                self._workers.append(t)
                t.start()

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "download_dir" in patch:
                raw_dir = str(patch["download_dir"]).strip()
                if raw_dir:
                    try:
                        resolved = str(Path(raw_dir).expanduser().resolve())
                        Path(resolved).mkdir(parents=True, exist_ok=True)
                    except OSError as exc:
                        raise ValueError(f"Could not access or create download folder: {exc}") from exc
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
                current = height_sizes.setdefault(h, 0)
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

        created: list[tuple[dict[str, Any], threading.Event]] = []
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
                "seq": 1,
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
            cancel_flag = threading.Event()
            with self._lock:
                self.jobs[job_id] = job
                self.job_order.insert(0, job_id)
                self._cancel_flags[job_id] = cancel_flag
                created.append((dict(job), cancel_flag))

        if not created:
            raise ValueError("No valid http:// or https:// links were found.")

        # Persist and publish queued events BEFORE enqueueing workers so a fast worker cannot
        # emit "downloading" before "job_added" reaches the browser.
        self._save_history()
        for job, _ in created:
            self.bus.publish("job_added", job)
        for job, cancel_flag in created:
            self._task_queue.put((job["id"], cancel_flag))
        return [job for job, _ in created]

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
        ctx: _JobExecutionContext | None = None
        with self._lock:
            job = self.jobs.get(job_id)
            if not job:
                return None
            if job["status"] in {"completed", "error", "cancelled"}:
                return dict(job)
            flag = self._cancel_flags.get(job_id)
            if flag:
                flag.set()
            ctx = self._job_contexts.get(job_id)
            self._bump_seq(job)
            if job["status"] == "queued":
                job["status"] = "cancelled"
                job["status_text"] = "Cancelled"
                updated = dict(job)
            else:
                job["status_text"] = "Cancelling…"
                updated = dict(job)
        self._save_history()
        self.bus.publish("job_update", updated)
        if ctx is not None:
            ctx.abort_async()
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
            job["size_text"] = ""
            job["filepath"] = ""
            job["error"] = ""
            job["raw_error"] = ""
            self._bump_seq(job)
            new_flag = threading.Event()
            self._cancel_flags[job_id] = new_flag
            updated = dict(job)
        self._save_history()
        self.bus.publish("job_update", updated)
        self._task_queue.put((job_id, new_flag))
        return updated

    def shutdown_all(self) -> None:
        """Stop queue workers and forcefully abort any running download subprocesses."""
        self._running = False
        with self._lock:
            for flag in self._cancel_flags.values():
                flag.set()
            contexts = list(self._job_contexts.values())
        for ctx in contexts:
            ctx.terminate_all()

    def remove_job(self, job_id: str) -> bool:
        with self._lock:
            job = self.jobs.get(job_id)
            if not job or job["status"] in {"queued", "downloading", "processing"}:
                return False
            self.jobs.pop(job_id, None)
            if job_id in self.job_order:
                self.job_order.remove(job_id)
            self._cancel_flags.pop(job_id, None)
            self._last_sse_emit.pop(job_id, None)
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
                    self._last_sse_emit.pop(jid, None)
                    removed_ids.append(jid)
        if removed_ids:
            self._save_history()
            self.bus.publish("jobs_cleared", {"ids": removed_ids})
        return len(removed_ids)

    def _emit_job(self, job_id: str, throttle: bool = False) -> None:
        now = time.monotonic()
        with self._lock:
            if throttle:
                last = self._last_sse_emit.get(job_id, 0.0)
                if now - last < 0.18:
                    return
            self._last_sse_emit[job_id] = now
            job = self.jobs.get(job_id)
            if not job:
                return
            snapshot = dict(job)
        self.bus.publish("job_update", snapshot)

    def _worker_loop(self) -> None:
        me = threading.current_thread()
        while self._running:
            with self._lock:
                if len(self._workers) > self._desired_worker_count() and me in self._workers:
                    self._workers.remove(me)
                    return
            try:
                job_id, expected_flag = self._task_queue.get(timeout=0.5)
            except queue.Empty:
                continue

            try:
                if self._running:
                    self._run_job(job_id, expected_flag)
            except Exception as exc:
                print(f"Worker error handling job {job_id}: {exc}", file=sys.stderr)
            finally:
                self._task_queue.task_done()

    def _run_job(self, job_id: str, expected_flag: threading.Event | None = None) -> None:
        with self._lock:
            job = self.jobs.get(job_id)
            cancel_flag = self._cancel_flags.get(job_id)
            if not job:
                return
            if expected_flag is not None and cancel_flag is not expected_flag:
                # Stale queue entry from before a cancel+retry; skip so the job never runs twice.
                return
            if cancel_flag and cancel_flag.is_set():
                if job["status"] != "cancelled":
                    job["status"] = "cancelled"
                    job["status_text"] = "Cancelled"
                    self._bump_seq(job)
                    self._emit_job(job_id)
                    self._save_history()
                return

            has_clip = (
                job.get("clip_start_sec") is not None or job.get("clip_end_sec") is not None
            )
            initial_clip_target: float | None = None
            if has_clip and job.get("clip_end_sec") is not None:
                start_val = float(job.get("clip_start_sec") or 0.0)
                initial_clip_target = max(0.5, float(job["clip_end_sec"]) - start_val)

            job["status"] = "downloading"
            job["status_text"] = (
                "Preparing clip download…" if has_clip else "Fetching stream info…"
            )
            job["progress"] = 0.0
            job["speed_text"] = ""
            job["eta_text"] = ""
            job["size_text"] = ""
            job["error"] = ""
            job["raw_error"] = ""
            self._bump_seq(job)
            snapshot = dict(job)

        self._emit_job(job_id)

        def on_ffmpeg_progress(
            out_sec: float | None,
            total_size: int,
            speed_mult: float | None,
            raw_speed: str,
        ) -> None:
            if cancel_flag and cancel_flag.is_set():
                ctx.abort_async()
                return
            with self._lock:
                cur = self.jobs.get(job_id)
                if not cur or cur.get("status") != "downloading":
                    return
                if cancel_flag and cancel_flag.is_set():
                    return
                target_dur = ctx.target_duration_sec
                pct = 0.0
                if target_dur and target_dur > 0 and out_sec is not None:
                    pct = max(0.0, min(99.5, (out_sec / target_dur) * 100.0))
                cur["progress"] = round(pct, 1)
                if total_size > 0:
                    cur["size_text"] = _format_bytes(total_size)
                cur["speed_text"] = raw_speed if speed_mult else ""
                if (
                    target_dur
                    and target_dur > 0
                    and out_sec is not None
                    and speed_mult
                    and out_sec < target_dur
                ):
                    rem_sec = max(0.0, (target_dur - out_sec) / speed_mult)
                    cur["eta_text"] = _format_duration(rem_sec)
                else:
                    cur["eta_text"] = ""
                prefix = "Downloading clip" if ctx.clip_mode else "Downloading"
                if pct > 0:
                    display_pct = min(99, int(round(cur["progress"])))
                    cur["status_text"] = f"{prefix}… {display_pct}%"
                elif cur["size_text"]:
                    cur["status_text"] = f"{prefix}… {cur['size_text']}"
                else:
                    cur["status_text"] = f"{prefix}…"
                self._bump_seq(cur)
            self._emit_job(job_id, throttle=True)

        ctx = _JobExecutionContext(
            job_id=job_id,
            cancel_flag=cancel_flag or threading.Event(),
            clip_mode=has_clip,
            target_duration_sec=initial_clip_target,
            progress_cb=on_ffmpeg_progress,
        )
        with self._lock:
            self._job_contexts[job_id] = ctx

        logger = YtDlpSilentLogger()
        final_filepath: list[str] = []

        _ACTIVE_JOB_CTX.ctx = ctx
        try:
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
            quality = str(snapshot["quality"])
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
                if quality == "best" or not quality.isdigit():
                    opts["format"] = "bv*[ext=mp4]/bv*" if prefer_h264 else "bv*"
                else:
                    opts["format"] = f"bv*[height<={quality}]/bv*"
                opts["merge_output_format"] = "mp4"
            else:
                # video_audio: prefer MP4-compatible AAC (m4a) so stream-copy clipping and MP4
                # muxing avoid stalling on mixed HLS video + WebM Opus audio.
                if quality == "best" or not quality.isdigit():
                    opts["format"] = (
                        "bv*[vcodec^=avc1]+ba[ext=m4a]/bv*+ba[ext=m4a]/bv*+ba/b"
                        if prefer_h264
                        else "bv*+ba[ext=m4a]/bv*+ba/b"
                    )
                else:
                    if prefer_h264 and int(quality) <= 1080:
                        opts["format"] = (
                            f"bv*[height<={quality}][vcodec^=avc1]+ba[ext=m4a]/"
                            f"bv*[height<={quality}]+ba[ext=m4a]/"
                            f"bv*[height<={quality}]+ba/b[height<={quality}]/bv*+ba/b"
                        )
                    else:
                        opts["format"] = (
                            f"bv*[height<={quality}]+ba[ext=m4a]/"
                            f"bv*[height<={quality}]+ba/b[height<={quality}]/bv*+ba/b"
                        )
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

            if has_clip:
                start_s = float(snapshot.get("clip_start_sec") or 0.0)
                clip_end_sec = snapshot.get("clip_end_sec")
                end_s = float(clip_end_sec) if clip_end_sec is not None else float("inf")
                base_range_fn = yt_dlp.utils.download_range_func(None, [(start_s, end_s)])

                def range_fn(info_dict: dict[str, Any], ydl_inst: Any) -> Any:
                    total_dur = info_dict.get("duration")
                    if total_dur is not None and float(total_dur) > 0:
                        dur_f = float(total_dur)
                        if start_s >= dur_f:
                            raise ValueError(
                                f"Clip start time ({_format_duration(start_s)}) exceeds video duration ({_format_duration(dur_f)})."
                            )
                        effective_end = min(end_s, dur_f) if clip_end_sec is not None else dur_f
                        ctx.target_duration_sec = max(0.5, effective_end - start_s)
                    elif ctx.target_duration_sec is None and clip_end_sec is not None:
                        ctx.target_duration_sec = max(0.5, float(clip_end_sec) - start_s)
                    return base_range_fn(info_dict, ydl_inst)

                # Omit force_keyframes_at_cuts so ffmpeg uses fast -c copy instead of
                # slow multi-minute full CPU re-encoding on long videos.
                opts["download_ranges"] = range_fn

            if postprocessors:
                opts["postprocessors"] = postprocessors

            def progress_hook(d: dict[str, Any]) -> None:
                if cancel_flag and cancel_flag.is_set():
                    raise DownloadCancelled("Download cancelled by user")

                if d.get("tmpfilename"):
                    ctx.add_temp_file(d["tmpfilename"])

                status = d.get("status")
                force_emit = False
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
                        display_pct = min(99, int(round(cur["progress"])))
                        cur["status_text"] = (
                            f"Downloading… {display_pct}%"
                            if total
                            else f"Downloading… {cur['size_text']}"
                        )
                        self._bump_seq(cur)
                    elif status == "finished":
                        cur["status"] = "processing"
                        cur["progress"] = 99.0
                        cur["speed_text"] = ""
                        cur["eta_text"] = ""
                        cur["status_text"] = "Processing with FFmpeg…"
                        self._bump_seq(cur)
                        force_emit = True
                        if d.get("filename"):
                            final_filepath.append(d["filename"])

                self._emit_job(job_id, throttle=not force_emit)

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

            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(snapshot["url"], download=True)
                if not info:
                    raise ValueError("Could not retrieve downloadable media for that link.")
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

            if cancel_flag and cancel_flag.is_set():
                raise DownloadCancelled("Download cancelled by user")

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
                    self._bump_seq(cur)

        except DownloadCancelled:
            ctx.cleanup_temp_files()
            with self._lock:
                cur = self.jobs.get(job_id)
                if cur:
                    cur["status"] = "cancelled"
                    cur["speed_text"] = ""
                    cur["eta_text"] = ""
                    cur["status_text"] = "Cancelled"
                    self._bump_seq(cur)
        except Exception as exc:
            raw_err = str(exc) or (logger.errors[-1] if logger.errors else "Unknown error")
            err_tail = ctx.error_tail()
            if err_tail and "exited with code" in raw_err.lower():
                raw_err = f"{raw_err}\n{err_tail}"
            is_cancelled = bool(cancel_flag and cancel_flag.is_set())
            if is_cancelled:
                ctx.cleanup_temp_files()
            with self._lock:
                cur = self.jobs.get(job_id)
                if cur:
                    if is_cancelled:
                        cur["status"] = "cancelled"
                        cur["status_text"] = "Cancelled"
                    else:
                        cur["status"] = "error"
                        cur["status_text"] = "Failed"
                        cur["error"] = _friendly_error(raw_err)
                        cur["raw_error"] = raw_err
                    cur["speed_text"] = ""
                    cur["eta_text"] = ""
                    self._bump_seq(cur)
        finally:
            _ACTIVE_JOB_CTX.ctx = None
            ctx.terminate_all()
            with self._lock:
                if self._job_contexts.get(job_id) is ctx:
                    self._job_contexts.pop(job_id, None)
                self._last_sse_emit.pop(job_id, None)

        self._save_history()
        self._emit_job(job_id)


def _pick_folder_native(initial_dir: str) -> str | None:
    """Launch an isolated subprocess for tkinter folder selection on Windows."""
    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    fd, out_file = tempfile.mkstemp(prefix="tapebox-pick-", suffix=".txt")
    os.close(fd)
    try:
        if IS_FROZEN:
            cmd = [sys.executable, "--pick-folder", initial_dir, out_file]
        else:
            exe = shutil.which("pythonw") or sys.executable
            cmd = [exe, str(Path(__file__).resolve()), "--pick-folder", initial_dir, out_file]
        subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            creationflags=creation_flags,
            timeout=120,
        )
        selected = Path(out_file).read_text(encoding="utf-8").strip()
        return selected or None
    finally:
        try:
            Path(out_file).unlink(missing_ok=True)
        except OSError:
            pass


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
            if length <= 0:
                return {}
            if length > 2_000_000:
                raise ValueError("Request payload is too large.")
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}

        def _serve_static(self, rel_path: str) -> None:
            static_root = STATIC_DIR.resolve()
            target = (STATIC_DIR / rel_path.lstrip("/")).resolve()
            if not target.is_relative_to(static_root) or not target.is_file():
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
                    if m_range and (m_range.group(1) or m_range.group(2)):
                        if not m_range.group(1) and m_range.group(2):
                            suffix_len = int(m_range.group(2))
                            if suffix_len <= 0:
                                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                                self.send_header("Content-Range", f"bytes */{file_size}")
                                self.end_headers()
                                return
                            start = max(0, file_size - suffix_len)
                        else:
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
                            if msg is None:
                                # Evicted because subscriber queue filled; close so client resyncs.
                                break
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
                    py_exe = sys.executable
                    if os.name == "nt" and Path(py_exe).name.lower() == "pythonw.exe":
                        sibling = Path(py_exe).with_name("python.exe")
                        if sibling.is_file():
                            py_exe = str(sibling)
                    proc = subprocess.run(
                        [py_exe, "-m", "pip", "install", "-U", "yt-dlp"],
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


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that suppresses expected client-disconnect tracebacks."""

    def handle_error(self, request: Any, client_address: Any) -> None:
        _, exc, _ = sys.exc_info()
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


def main() -> None:
    if "--pick-folder" in sys.argv:
        import tkinter as tk
        from tkinter import filedialog

        idx = sys.argv.index("--pick-folder")
        initial_dir = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else str(Path.home() / "Downloads")
        out_file = sys.argv[idx + 2] if idx + 2 < len(sys.argv) else None
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        chosen = filedialog.askdirectory(initialdir=initial_dir, title="Choose Download Folder") or ""
        if out_file:
            Path(out_file).write_text(chosen, encoding="utf-8")
        elif sys.stdout is not None:
            sys.stdout.write(chosen + "\n")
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
        manager.shutdown_all()
        if server_holder:
            server_holder[0].shutdown()

    handler_cls = make_handler(manager, bus, shutdown_cb)
    server = _QuietThreadingHTTPServer(("127.0.0.1", port), handler_cls)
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
        manager.shutdown_all()
        server.server_close()
        try:
            if RUNTIME_FILE.exists():
                info = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
                if int(info.get("pid", 0)) == os.getpid():
                    RUNTIME_FILE.unlink()
        except Exception:
            pass


if __name__ == "__main__":
    main()
