use serde::Serialize;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
pub const CREATE_NO_WINDOW: u32 = 0x0800_0000;

pub fn now_unix_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

pub fn data_dir() -> PathBuf {
    if let Ok(custom) = std::env::var("TAPEBOX_DATA_DIR") {
        let trimmed = custom.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed);
        }
    }
    dirs::data_local_dir()
        .or_else(dirs::home_dir)
        .unwrap_or_else(|| PathBuf::from("."))
        .join("Tapebox")
}

pub fn find_tool(name: &str) -> Option<PathBuf> {
    let exe_name = if cfg!(windows) && !name.ends_with(".exe") {
        format!("{name}.exe")
    } else {
        name.to_string()
    };

    if let Ok(cur_exe) = std::env::current_exe() {
        if let Some(dir) = cur_exe.parent() {
            for candidate in [dir.join(&exe_name), dir.join("bin").join(&exe_name)] {
                if candidate.is_file() {
                    return Some(candidate);
                }
            }
        }
    }

    if let Some(path_var) = std::env::var_os("PATH") {
        for dir in std::env::split_paths(&path_var) {
            let candidate = dir.join(&exe_name);
            if candidate.is_file() {
                return Some(candidate);
            }
            if cfg!(windows) && !name.ends_with(".exe") {
                let plain = dir.join(name);
                if plain.is_file() {
                    return Some(plain);
                }
            }
        }
    }
    None
}

pub fn hide_console_std(cmd: &mut Command) {
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
}

pub fn hide_console_tokio(cmd: &mut tokio::process::Command) {
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
}

pub fn terminate_process_tree(pid: u32) {
    if pid == 0 {
        return;
    }
    #[cfg(windows)]
    {
        let mut cmd = Command::new("taskkill");
        cmd.args(["/PID", &pid.to_string(), "/T", "/F"]);
        hide_console_std(&mut cmd);
        let _ = cmd.output();
    }
    #[cfg(not(windows))]
    {
        let _ = Command::new("kill").args(["-9", &pid.to_string()]).output();
    }
}

pub fn atomic_write_json<T: Serialize>(path: &Path, payload: &T) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("Failed to create directory: {e}"))?;
    }
    let tmp_name = format!(
        ".{}.{}.tmp",
        path.file_name().and_then(|s| s.to_str()).unwrap_or("data"),
        uuid::Uuid::new_v4().simple()
    );
    let tmp_path = path.with_file_name(tmp_name);
    let bytes = serde_json::to_vec_pretty(payload)
        .map_err(|e| format!("Failed to serialize JSON: {e}"))?;

    let write_res = (|| -> std::io::Result<()> {
        let mut file = std::fs::File::create(&tmp_path)?;
        file.write_all(&bytes)?;
        file.sync_all()?;
        drop(file);
        std::fs::rename(&tmp_path, path)?;
        Ok(())
    })();

    if let Err(err) = write_res {
        let _ = std::fs::remove_file(&tmp_path);
        return Err(format!("Failed to write {}: {err}", path.display()));
    }
    Ok(())
}

pub fn is_valid_http_url(raw: &str) -> bool {
    let Ok(parsed) = url::Url::parse(raw.trim()) else {
        return false;
    };
    matches!(parsed.scheme(), "http" | "https") && parsed.host_str().is_some()
}

pub fn format_duration(seconds: Option<f64>) -> String {
    let Some(val) = seconds else {
        return String::new();
    };
    if !val.is_finite() {
        return String::new();
    }
    let total = val.max(0.0) as u64;
    let hours = total / 3600;
    let rem = total % 3600;
    let minutes = rem / 60;
    let secs = rem % 60;
    if hours > 0 {
        format!("{hours}:{minutes:02}:{secs:02}")
    } else {
        format!("{minutes}:{secs:02}")
    }
}

pub fn format_bytes(size: Option<f64>) -> String {
    let Some(mut value) = size else {
        return String::new();
    };
    if !value.is_finite() || value <= 0.0 {
        return String::new();
    }
    let units = ["B", "KB", "MB", "GB", "TB"];
    for (idx, unit) in units.iter().enumerate() {
        if value < 1024.0 || idx == units.len() - 1 {
            return if *unit == "B" {
                format!("{} B", value as u64)
            } else {
                format!("{value:.1} {unit}")
            };
        }
        value /= 1024.0;
    }
    String::new()
}

pub fn format_views(count: Option<f64>) -> String {
    let Some(n) = count else {
        return String::new();
    };
    if !n.is_finite() || n < 0.0 {
        return String::new();
    }
    if n >= 1_000_000_000.0 {
        format!("{:.1}B views", n / 1_000_000_000.0)
    } else if n >= 1_000_000.0 {
        format!("{:.1}M views", n / 1_000_000.0)
    } else if n >= 1_000.0 {
        format!("{:.1}K views", n / 1_000.0)
    } else {
        format!("{} views", n as u64)
    }
}

fn is_invisible_char(c: char) -> bool {
    c.is_whitespace()
        || matches!(
            c,
            '\u{2800}'
                | '\u{200b}'..='\u{200f}'
                | '\u{202a}'..='\u{202e}'
                | '\u{feff}'
        )
}

pub fn clean_title(raw: Option<&str>, fallback: &str) -> String {
    let text = raw.unwrap_or("").trim();
    if text.is_empty() || text.chars().all(is_invisible_char) {
        fallback.to_string()
    } else {
        text.to_string()
    }
}

pub fn parse_timecode(raw: Option<&str>) -> Result<Option<f64>, String> {
    let text = raw.unwrap_or("").trim();
    if text.is_empty() {
        return Ok(None);
    }

    // Plain numeric seconds (non-negative digits with optional fraction).
    if text.bytes().all(|b| b.is_ascii_digit() || b == b'.')
        && text.bytes().filter(|&b| b == b'.').count() <= 1
        && !text.starts_with('.')
        && !text.ends_with('.')
    {
        let val = text
            .parse::<f64>()
            .map_err(|_| format!("Invalid timecode '{text}'. Use MM:SS or HH:MM:SS."))?;
        if !val.is_finite() || val < 0.0 {
            return Err(format!("Invalid timecode '{text}'. Use MM:SS or HH:MM:SS."));
        }
        return Ok(Some(val));
    }

    let parts: Vec<&str> = text.split(':').collect();
    if parts.len() != 2 && parts.len() != 3 {
        return Err(format!("Invalid timecode '{text}'. Use MM:SS or HH:MM:SS."));
    }
    let mut nums = Vec::with_capacity(parts.len());
    for part in parts {
        let num = part
            .parse::<f64>()
            .map_err(|_| format!("Invalid timecode '{text}'. Use MM:SS or HH:MM:SS."))?;
        if !num.is_finite() {
            return Err(format!("Invalid timecode '{text}'. Use MM:SS or HH:MM:SS."));
        }
        nums.push(num);
    }
    if nums.iter().any(|&n| n < 0.0) {
        return Err("Clip times cannot be negative.".to_string());
    }
    if nums.len() == 2 {
        if nums[1] >= 60.0 {
            return Err(format!(
                "Invalid timecode '{text}'. Seconds must be less than 60."
            ));
        }
        Ok(Some(nums[0] * 60.0 + nums[1]))
    } else {
        if nums[1] >= 60.0 || nums[2] >= 60.0 {
            return Err(format!(
                "Invalid timecode '{text}'. Minutes and seconds must be less than 60."
            ));
        }
        Ok(Some(nums[0] * 3600.0 + nums[1] * 60.0 + nums[2]))
    }
}

pub fn friendly_error(raw_message: &str) -> String {
    let msg = raw_message.trim();
    let lower = msg.to_lowercase();
    if lower.contains("sign in to confirm you")
        || lower.contains("cookies")
        || lower.contains("login")
        || lower.contains("age")
    {
        return "This video requires sign-in or age verification. Open Settings and choose your browser under 'Browser Cookies', then try again.".to_string();
    }
    if lower.contains("private video") {
        return "This video is private and cannot be downloaded without authorized browser cookies.".to_string();
    }
    if lower.contains("video unavailable") || lower.contains("not available") {
        return "This video is unavailable, removed, or restricted in your region.".to_string();
    }
    if lower.contains("unsupported url") || lower.contains("is not a valid url") {
        return "That link isn't supported or appears incomplete. Double-check the URL and try again.".to_string();
    }
    if lower.contains("http error 429") || lower.contains("too many requests") {
        return "The site temporarily rate-limited requests (HTTP 429). Wait a minute and retry.".to_string();
    }
    if lower.contains("403 forbidden") || lower.contains("http error 403") {
        return "Access was refused (HTTP 403). Updating yt-dlp in Settings or selecting Browser Cookies usually fixes this.".to_string();
    }
    if lower.contains("ffmpeg") && (lower.contains("not found") || lower.contains("not installed")) {
        return "FFmpeg was not found on your system, which is needed to merge video and audio.".to_string();
    }
    if lower.contains("getaddrinfo") || lower.contains("timed out") || lower.contains("connection") {
        return "Network connection error while reaching the site. Check your internet connection and retry.".to_string();
    }
    let cleaned = strip_ytdlp_error_prefix(msg);
    if cleaned.is_empty() {
        "Download failed. Expand technical details for more information.".to_string()
    } else {
        cleaned.to_string()
    }
}

fn strip_ytdlp_error_prefix(msg: &str) -> &str {
    let Some(rest) = msg.strip_prefix("ERROR:") else {
        return msg;
    };
    let rest = rest.trim_start();
    if let Some(after_open) = rest.strip_prefix('[') {
        if let Some(close_idx) = after_open.find(']') {
            return after_open[close_idx + 1..].trim_start();
        }
    }
    rest
}

pub fn parse_ffmpeg_out_time(raw: &str) -> Option<f64> {
    let text = raw.trim();
    if text.is_empty() || text == "N/A" {
        return None;
    }
    let parts: Vec<&str> = text.split(':').collect();
    if parts.len() != 3 {
        return None;
    }
    let h = parts[0].parse::<f64>().ok()?;
    let m = parts[1].parse::<f64>().ok()?;
    let s = parts[2].parse::<f64>().ok()?;
    let total = h * 3600.0 + m * 60.0 + s;
    if total.is_finite() && total >= 0.0 {
        Some(total)
    } else {
        None
    }
}

pub fn parse_ffmpeg_speed(raw: &str) -> Option<f64> {
    let text = raw.trim();
    if text.is_empty() || text == "N/A" {
        return None;
    }
    let stripped = text.strip_suffix('x').unwrap_or(text).trim();
    let val = stripped.parse::<f64>().ok()?;
    if val.is_finite() && val > 0.0 {
        Some(val)
    } else {
        None
    }
}

pub fn parse_f64_field(raw: &str) -> Option<f64> {
    let text = raw.trim();
    if text.is_empty() || text == "NA" || text == "None" || text == "N/A" {
        return None;
    }
    let val = text.parse::<f64>().ok()?;
    if val.is_finite() {
        Some(val)
    } else {
        None
    }
}

pub fn sanitize_subtitles_lang(raw: &str) -> String {
    let cleaned: String = raw
        .trim()
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || matches!(c, ',' | '_' | '-'))
        .collect();
    if cleaned.is_empty() {
        "en".to_string()
    } else {
        cleaned
    }
}

pub fn open_in_explorer(target_path: &Path) -> Result<(), String> {
    let resolved = std::fs::canonicalize(target_path).unwrap_or_else(|_| target_path.to_path_buf());
    #[cfg(windows)]
    {
        // Strip Windows extended-length \\?\ prefix before passing to explorer.exe.
        let clean = strip_windows_verbatim(&resolved);
        if resolved.is_file() {
            Command::new("explorer.exe")
                .raw_arg(format!("/select,\"{}\"", clean))
                .spawn()
                .map_err(|e| format!("Failed to open Explorer: {e}"))?;
        } else if resolved.is_dir() {
            open::that_detached(&clean).map_err(|e| format!("Failed to open folder: {e}"))?;
        }
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let open_target = if resolved.is_file() {
            resolved.parent().unwrap_or(&resolved)
        } else {
            &resolved
        };
        open::that_detached(open_target).map_err(|e| format!("Failed to open folder: {e}"))
    }
}

pub fn strip_windows_verbatim(path: &Path) -> String {
    let s = path.to_string_lossy();
    if let Some(rest) = s.strip_prefix(r"\\?\UNC\") {
        format!(r"\\{rest}")
    } else if let Some(rest) = s.strip_prefix(r"\\?\") {
        rest.to_string()
    } else {
        s.to_string()
    }
}

pub fn open_file_native(target_path: &Path) -> Result<(), String> {
    if !target_path.is_file() {
        return Err("File not found on disk.".to_string());
    }
    let clean = strip_windows_verbatim(target_path);
    open::that_detached(&clean).map_err(|e| format!("Failed to open file: {e}"))
}

pub fn format_download_range_time(sec: f64) -> String {
    if !sec.is_finite() {
        return "inf".to_string();
    }
    format!("{:.3}", sec.max(0.0))
}
