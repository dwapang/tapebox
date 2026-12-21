use crate::models::{
    filename_template, is_valid_filename_style, EnqueuePayload, HealthResponse, InspectResult, Job,
    PlaylistEntry, QualityOption, SearchItem, SearchResult, Settings, SettingsPatch, SseEvent,
    ALLOWED_AUDIO_FORMATS, ALLOWED_BROWSERS, ALLOWED_MODES, APP_VERSION,
};
use crate::util::{
    atomic_write_json, clean_title, data_dir, find_tool, format_bytes,
    format_download_range_time, format_duration, format_views, friendly_error, hide_console_tokio,
    is_valid_http_url, now_unix_secs, parse_f64_field, parse_ffmpeg_out_time, parse_ffmpeg_speed,
    parse_timecode, sanitize_subtitles_lang, terminate_process_tree,
};
use serde_json::Value;
use std::collections::{BTreeMap, HashMap, VecDeque};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;
use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::process::Command;
use tokio::sync::{broadcast, Notify};
use uuid::Uuid;

pub struct AttemptState {
    cancelled: AtomicBool,
    active_pid: Mutex<Option<u32>>,
    temp_files: Mutex<Vec<String>>,
    error_lines: Mutex<VecDeque<String>>,
    target_duration_sec: Mutex<Option<f64>>,
    clip_mode: bool,
}

impl AttemptState {
    fn new(clip_mode: bool, target_duration_sec: Option<f64>) -> Self {
        Self {
            cancelled: AtomicBool::new(false),
            active_pid: Mutex::new(None),
            temp_files: Mutex::new(Vec::new()),
            error_lines: Mutex::new(VecDeque::with_capacity(8)),
            target_duration_sec: Mutex::new(target_duration_sec),
            clip_mode,
        }
    }

    pub fn is_cancelled(&self) -> bool {
        self.cancelled.load(Ordering::SeqCst)
    }

    pub fn cancel(&self) -> Option<u32> {
        self.cancelled.store(true, Ordering::SeqCst);
        *self.active_pid.lock().unwrap()
    }

    fn set_pid(&self, pid: Option<u32>) {
        *self.active_pid.lock().unwrap() = pid;
    }

    fn add_temp_file(&self, path: &str) {
        let trimmed = path.trim();
        if trimmed.is_empty() {
            return;
        }
        let mut files = self.temp_files.lock().unwrap();
        if !files.iter().any(|f| f == trimmed) {
            files.push(trimmed.to_string());
        }
    }

    fn add_error_line(&self, line: &str) {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            return;
        }
        let mut errs = self.error_lines.lock().unwrap();
        if errs.len() == 6 {
            errs.pop_front();
        }
        errs.push_back(trimmed.to_string());
    }

    fn error_tail(&self) -> String {
        self.error_lines
            .lock()
            .unwrap()
            .iter()
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    }

    fn target_duration(&self) -> Option<f64> {
        *self.target_duration_sec.lock().unwrap()
    }

    fn set_target_duration(&self, val: Option<f64>) {
        *self.target_duration_sec.lock().unwrap() = val;
    }

    fn cleanup_temp_files(&self) {
        let files = self.temp_files.lock().unwrap().clone();
        for raw in files {
            for candidate in [PathBuf::from(&raw), PathBuf::from(format!("{raw}.ytdl"))] {
                let name = candidate
                    .file_name()
                    .and_then(|s| s.to_str())
                    .unwrap_or("");
                if candidate.is_file()
                    && (name.ends_with(".part")
                        || name.ends_with(".ytdl")
                        || name.contains(".part-"))
                {
                    for attempt in 0..4 {
                        if std::fs::remove_file(&candidate).is_ok() {
                            break;
                        }
                        if attempt < 3 {
                            std::thread::sleep(std::time::Duration::from_millis(60));
                        }
                    }
                }
            }
        }
    }
}

struct ManagerState {
    settings: Settings,
    jobs: HashMap<String, Job>,
    job_order: Vec<String>,
    attempts: HashMap<String, Arc<AttemptState>>,
    queue: VecDeque<(String, Arc<AttemptState>)>,
    running_count: usize,
    shutting_down: bool,
    last_emit: HashMap<String, Instant>,
}

pub struct DownloadManager {
    data_root: PathBuf,
    settings_path: PathBuf,
    history_path: PathBuf,
    state: Mutex<ManagerState>,
    save_lock: tokio::sync::Mutex<()>,
    events: broadcast::Sender<SseEvent>,
    scheduler_notify: Notify,
}

impl DownloadManager {
    pub fn new() -> Arc<Self> {
        let root = data_dir();
        let _ = std::fs::create_dir_all(&root);
        let settings_path = root.join("settings.json");
        let history_path = root.join("history.json");

        let settings = load_settings(&settings_path);
        let (jobs, job_order) = load_history(&history_path);
        let (events, _) = broadcast::channel(256);

        let manager = Arc::new(Self {
            data_root: root,
            settings_path,
            history_path,
            state: Mutex::new(ManagerState {
                settings,
                jobs,
                job_order,
                attempts: HashMap::new(),
                queue: VecDeque::new(),
                running_count: 0,
                shutting_down: false,
                last_emit: HashMap::new(),
            }),
            save_lock: tokio::sync::Mutex::new(()),
            events,
            scheduler_notify: Notify::new(),
        });

        let sched_mgr = Arc::clone(&manager);
        tokio::spawn(async move {
            sched_mgr.scheduler_loop().await;
        });

        manager
    }

    pub fn subscribe(&self) -> broadcast::Receiver<SseEvent> {
        self.events.subscribe()
    }

    pub fn get_settings(&self) -> Settings {
        self.state.lock().unwrap().settings.clone()
    }

    pub fn list_jobs(&self) -> Vec<Job> {
        let guard = self.state.lock().unwrap();
        guard
            .job_order
            .iter()
            .filter_map(|id| guard.jobs.get(id).cloned())
            .collect()
    }

    pub fn get_job(&self, id: &str) -> Option<Job> {
        self.state.lock().unwrap().jobs.get(id).cloned()
    }

    pub fn active_count(&self) -> usize {
        self.state
            .lock()
            .unwrap()
            .jobs
            .values()
            .filter(|j| j.is_active())
            .count()
    }

    #[allow(dead_code)]
    pub fn data_root(&self) -> &Path {
        &self.data_root
    }

    pub async fn health(&self) -> HealthResponse {
        let ffmpeg = find_tool("ffmpeg");
        let yt_dlp_version = match find_tool("yt-dlp") {
            Some(exe) => {
                let mut cmd = Command::new(exe);
                cmd.arg("--version")
                    .stdout(Stdio::piped())
                    .stderr(Stdio::null());
                hide_console_tokio(&mut cmd);
                match tokio::time::timeout(std::time::Duration::from_secs(5), cmd.output()).await {
                    Ok(Ok(out)) if out.status.success() => {
                        String::from_utf8_lossy(&out.stdout).trim().to_string()
                    }
                    _ => "unknown".to_string(),
                }
            }
            None => "missing".to_string(),
        };
        HealthResponse {
            app: "tapebox",
            version: APP_VERSION,
            yt_dlp_version,
            ffmpeg_available: ffmpeg.is_some(),
            ffmpeg_path: ffmpeg
                .map(|p| p.to_string_lossy().to_string())
                .unwrap_or_default(),
        }
    }

    fn publish(&self, event: &str, payload: serde_json::Value) {
        let _ = self.events.send(SseEvent {
            event: event.to_string(),
            data: payload,
        });
    }

    fn publish_job(&self, job: &Job, event: &str) {
        if let Ok(val) = serde_json::to_value(job) {
            self.publish(event, val);
        }
    }

    fn emit_job_update(&self, job_id: &str, throttle: bool) {
        let snapshot = {
            let mut guard = self.state.lock().unwrap();
            let now = Instant::now();
            if throttle {
                if let Some(last) = guard.last_emit.get(job_id) {
                    if now.duration_since(*last).as_millis() < 180 {
                        return;
                    }
                }
            }
            guard.last_emit.insert(job_id.to_string(), now);
            guard.jobs.get(job_id).cloned()
        };
        if let Some(job) = snapshot {
            self.publish_job(&job, "job_update");
        }
    }

    async fn save_settings(&self) -> Result<(), String> {
        let _guard = self.save_lock.lock().await;
        let snapshot = self.get_settings();
        let path = self.settings_path.clone();
        tokio::task::spawn_blocking(move || atomic_write_json(&path, &snapshot))
            .await
            .map_err(|e| format!("Failed to save settings: {e}"))?
    }

    async fn save_history(&self) {
        let _guard = self.save_lock.lock().await;
        let snapshot: Vec<Job> = {
            let guard = self.state.lock().unwrap();
            guard
                .job_order
                .iter()
                .filter_map(|id| guard.jobs.get(id).cloned())
                .take(100)
                .collect()
        };
        let path = self.history_path.clone();
        let _ = tokio::task::spawn_blocking(move || atomic_write_json(&path, &snapshot)).await;
    }

    pub async fn update_settings(&self, patch: SettingsPatch) -> Result<Settings, String> {
        let updated = {
            let mut guard = self.state.lock().unwrap();
            if let Some(raw_dir) = patch.download_dir {
                let trimmed = raw_dir.trim();
                if !trimmed.is_empty() {
                    let expanded = expand_tilde(trimmed);
                    std::fs::create_dir_all(&expanded)
                        .map_err(|e| format!("Could not access or create download folder: {e}"))?;
                    let canonical = std::fs::canonicalize(&expanded).unwrap_or(expanded);
                    guard.settings.download_dir = crate::util::strip_windows_verbatim(&canonical);
                }
            }
            if let Some(style) = patch.filename_style {
                if is_valid_filename_style(&style) {
                    guard.settings.filename_style = style;
                }
            }
            if let Some(browser) = patch.cookies_browser {
                if ALLOWED_BROWSERS.contains(&browser.as_str()) {
                    guard.settings.cookies_browser = browser;
                }
            }
            if let Some(val) = patch.concurrent_downloads {
                if let Some(n) = parse_json_u64(&val) {
                    guard.settings.concurrent_downloads = (n as usize).clamp(1, 4);
                }
            }
            if let Some(v) = patch.embed_metadata {
                guard.settings.embed_metadata = v;
            }
            if let Some(v) = patch.embed_thumbnail {
                guard.settings.embed_thumbnail = v;
            }
            if let Some(v) = patch.prefer_h264 {
                guard.settings.prefer_h264 = v;
            }
            if let Some(lang) = patch.subtitles_lang {
                guard.settings.subtitles_lang = sanitize_subtitles_lang(&lang);
            }
            if let Some(val) = patch.speed_limit_kbps {
                if let Some(n) = parse_json_u64(&val) {
                    guard.settings.speed_limit_kbps = n;
                }
            }
            guard.settings.clone()
        };

        self.save_settings().await?;
        if let Ok(val) = serde_json::to_value(&updated) {
            self.publish("settings_updated", val);
        }
        self.scheduler_notify.notify_one();
        Ok(updated)
    }

    fn base_ytdlp_args(settings: &Settings) -> Result<(PathBuf, Vec<String>), String> {
        let exe = find_tool("yt-dlp")
            .ok_or_else(|| "yt-dlp was not found on PATH or next to Tapebox.exe.".to_string())?;
        let mut args = vec![
            "--no-warnings".to_string(),
            "--no-color".to_string(),
            "--windows-filenames".to_string(),
        ];
        if let Some(ffmpeg) = find_tool("ffmpeg") {
            args.push("--ffmpeg-location".to_string());
            args.push(ffmpeg.to_string_lossy().to_string());
        }
        let browser = settings.cookies_browser.as_str();
        if !browser.is_empty() && browser != "none" && ALLOWED_BROWSERS.contains(&browser) {
            args.push("--cookies-from-browser".to_string());
            args.push(browser.to_string());
        }
        Ok((exe, args))
    }

    pub async fn inspect_url(
        &self,
        raw_url: &str,
        mut include_playlist: bool,
    ) -> Result<InspectResult, String> {
        let url_str = raw_url.trim();
        let parsed = url::Url::parse(url_str)
            .map_err(|_| "Please enter a valid http:// or https:// video or playlist link.".to_string())?;
        if !matches!(parsed.scheme(), "http" | "https") || parsed.host_str().is_none() {
            return Err("Please enter a valid http:// or https:// video or playlist link.".to_string());
        }

        let has_list_param = parsed.query_pairs().any(|(k, _)| k == "list");
        let has_v_param = parsed.query_pairs().any(|(k, _)| k == "v");
        let has_playlist_param = has_list_param && (has_v_param || parsed.path().contains("/watch"));

        let settings = self.get_settings();
        let (exe, mut args) = Self::base_ytdlp_args(&settings)?;
        args.push("--dump-single-json".to_string());
        args.push("--flat-playlist".to_string());
        if !include_playlist {
            args.push("--no-playlist".to_string());
        }
        args.push(url_str.to_string());

        let info = run_ytdlp_json(&exe, &args).await?;
        let is_playlist = info.get("_type").and_then(Value::as_str) == Some("playlist")
            || info.get("entries").is_some();
        if is_playlist && !include_playlist && !has_playlist_param {
            include_playlist = true;
        }
        let _ = include_playlist;

        if is_playlist {
            let extractor_key = info
                .get("extractor_key")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            let is_youtube = extractor_key.to_lowercase().contains("youtube");
            let raw_entries: Vec<&Value> = info
                .get("entries")
                .and_then(Value::as_array)
                .map(|arr| arr.iter().filter(|e| !e.is_null()).collect())
                .unwrap_or_default();

            let mut entries = Vec::new();
            for (i, entry) in raw_entries.iter().take(200).enumerate() {
                let idx = i + 1;
                let id = value_to_string(entry.get("id")).unwrap_or_else(|| idx.to_string());
                let mut entry_url = entry
                    .get("webpage_url")
                    .or_else(|| entry.get("url"))
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string();
                if !entry_url.is_empty() && !entry_url.starts_with("http") && is_youtube && !id.is_empty() {
                    entry_url = format!("https://www.youtube.com/watch?v={id}");
                }
                let thumb = pick_thumbnail(entry);
                let dur_str = entry
                    .get("duration_string")
                    .and_then(Value::as_str)
                    .map(str::to_string)
                    .filter(|s| !s.is_empty())
                    .unwrap_or_else(|| format_duration(entry.get("duration").and_then(Value::as_f64)));

                entries.push(PlaylistEntry {
                    index: idx,
                    id,
                    title: clean_title(
                        entry.get("title").and_then(Value::as_str),
                        &format!("Video {idx}"),
                    ),
                    url: entry_url,
                    duration_string: dur_str,
                    uploader: entry
                        .get("uploader")
                        .or_else(|| entry.get("channel"))
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_string(),
                    thumbnail: thumb,
                });
            }

            let mut cover = pick_thumbnail(&info);
            if cover.is_empty() {
                if let Some(first) = entries.first() {
                    cover = first.thumbnail.clone();
                }
            }

            return Ok(InspectResult {
                is_playlist: true,
                has_playlist_param: false,
                title: clean_title(
                    info.get("title").and_then(Value::as_str),
                    "Untitled Playlist",
                ),
                uploader: info
                    .get("uploader")
                    .or_else(|| info.get("channel"))
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string(),
                duration: None,
                duration_string: None,
                view_count: None,
                extractor: extractor_key,
                webpage_url: info
                    .get("webpage_url")
                    .and_then(Value::as_str)
                    .unwrap_or(url_str)
                    .to_string(),
                thumbnail: cover,
                entry_count: Some(raw_entries.len()),
                entries: Some(entries),
                qualities: default_qualities(),
                has_subtitles: true,
            });
        }

        // Single video metadata
        let mut height_sizes: BTreeMap<u64, u64> = BTreeMap::new();
        let mut best_audio_size: u64 = 0;
        if let Some(formats) = info.get("formats").and_then(Value::as_array) {
            for fmt in formats {
                let acodec = fmt.get("acodec").and_then(Value::as_str);
                let vcodec = fmt.get("vcodec").and_then(Value::as_str);
                let size = fmt
                    .get("filesize")
                    .or_else(|| fmt.get("filesize_approx"))
                    .and_then(Value::as_f64)
                    .map(|f| f.max(0.0) as u64)
                    .unwrap_or(0);
                if vcodec == Some("none") && acodec.is_some() && acodec != Some("none") {
                    best_audio_size = best_audio_size.max(size);
                }
                if let Some(h) = fmt.get("height").and_then(Value::as_f64) {
                    if vcodec.is_some() && vcodec != Some("none") && h > 0.0 {
                        let hi = h as u64;
                        let entry = height_sizes.entry(hi).or_insert(0);
                        if size > *entry {
                            *entry = size;
                        }
                    }
                }
            }
        }

        let max_height = height_sizes.keys().next_back().copied();
        let mut qualities = vec![QualityOption {
            value: "best".to_string(),
            label: "Best Available".to_string(),
            detail: match max_height {
                Some(h) => format!("Up to {h}p"),
                None => "Highest quality".to_string(),
            },
        }];

        for h in [2160u64, 1440, 1080, 720, 480, 360] {
            if let Some(&vsize) = height_sizes.get(&h) {
                let est = if vsize > 0 {
                    vsize.saturating_add(best_audio_size)
                } else {
                    0
                };
                let label = match h {
                    2160 => "2160p (4K UHD)",
                    1440 => "1440p (2K QHD)",
                    1080 => "1080p (Full HD)",
                    720 => "720p (HD)",
                    480 => "480p (SD)",
                    360 => "360p (Compact)",
                    _ => "Video",
                };
                qualities.push(QualityOption {
                    value: h.to_string(),
                    label: label.to_string(),
                    detail: if est > 0 {
                        format!("~{}", format_bytes(Some(est as f64)))
                    } else {
                        String::new()
                    },
                });
            }
        }
        if qualities.len() == 1 {
            qualities.extend(default_qualities().into_iter().skip(1));
        }

        let has_subs = info
            .get("subtitles")
            .and_then(Value::as_object)
            .is_some_and(|m| !m.is_empty())
            || info
                .get("automatic_captions")
                .and_then(Value::as_object)
                .is_some_and(|m| !m.is_empty());

        let dur = info.get("duration").and_then(Value::as_f64);
        let dur_str = info
            .get("duration_string")
            .and_then(Value::as_str)
            .map(str::to_string)
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| format_duration(dur));

        Ok(InspectResult {
            is_playlist: false,
            has_playlist_param,
            title: clean_title(info.get("title").and_then(Value::as_str), "Untitled Video"),
            uploader: info
                .get("uploader")
                .or_else(|| info.get("channel"))
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string(),
            duration: dur,
            duration_string: Some(dur_str),
            view_count: info.get("view_count").and_then(Value::as_u64),
            extractor: info
                .get("extractor_key")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string(),
            webpage_url: info
                .get("webpage_url")
                .and_then(Value::as_str)
                .unwrap_or(url_str)
                .to_string(),
            thumbnail: pick_thumbnail(&info),
            entry_count: None,
            entries: None,
            qualities,
            has_subtitles: has_subs,
        })
    }

    pub async fn search_youtube(&self, query: &str, limit: usize) -> Result<SearchResult, String> {
        let clean_query = query.trim();
        if clean_query.is_empty() {
            return Err("Please enter keywords to search YouTube.".to_string());
        }
        let safe_limit = limit.clamp(1, 96);

        let settings = self.get_settings();
        let (exe, mut args) = Self::base_ytdlp_args(&settings)?;
        args.push("--dump-single-json".to_string());
        args.push("--flat-playlist".to_string());
        args.push("--ignore-errors".to_string());
        args.push(format!("ytsearch{safe_limit}:{clean_query}"));

        let info = run_ytdlp_json(&exe, &args).await?;
        let mut results = Vec::new();
        if let Some(entries) = info.get("entries").and_then(Value::as_array) {
            for entry in entries.iter().filter(|e| !e.is_null()) {
                let vid_id = value_to_string(entry.get("id")).unwrap_or_default();
                let mut video_url = entry
                    .get("url")
                    .or_else(|| entry.get("webpage_url"))
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string();
                if !video_url.starts_with("http") && !vid_id.is_empty() {
                    video_url = format!("https://www.youtube.com/watch?v={vid_id}");
                }
                let mut thumb = pick_thumbnail(entry);
                if thumb.is_empty() && !vid_id.is_empty() {
                    thumb = format!("https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg");
                }
                let is_live = entry.get("live_status").and_then(Value::as_str) == Some("is_live");
                let duration_string = if is_live {
                    "LIVE".to_string()
                } else {
                    entry
                        .get("duration_string")
                        .and_then(Value::as_str)
                        .map(str::to_string)
                        .filter(|s| !s.is_empty())
                        .unwrap_or_else(|| {
                            format_duration(entry.get("duration").and_then(Value::as_f64))
                        })
                };

                results.push(SearchItem {
                    id: if vid_id.is_empty() {
                        video_url.clone()
                    } else {
                        vid_id
                    },
                    title: clean_title(
                        entry.get("title").and_then(Value::as_str),
                        "Untitled video",
                    ),
                    url: video_url,
                    channel: entry
                        .get("channel")
                        .or_else(|| entry.get("uploader"))
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_string(),
                    duration_string,
                    is_live,
                    view_count_text: format_views(
                        entry.get("view_count").and_then(Value::as_f64),
                    ),
                    thumbnail: thumb,
                });
            }
        }

        Ok(SearchResult {
            query: clean_query.to_string(),
            limit: safe_limit,
            results,
        })
    }

    pub async fn enqueue_downloads(&self, payload: EnqueuePayload) -> Result<Vec<Job>, String> {
        let items = payload.items.unwrap_or_default();
        if items.is_empty() {
            return Err("Please provide at least one video link to download.".to_string());
        }

        let settings = self.get_settings();
        let mode = payload
            .mode
            .filter(|m| ALLOWED_MODES.contains(&m.as_str()))
            .unwrap_or_else(|| "video_audio".to_string());
        let quality = payload.quality.unwrap_or_else(|| "best".to_string());
        let audio_format = payload
            .audio_format
            .map(|a| a.to_lowercase())
            .filter(|a| ALLOWED_AUDIO_FORMATS.contains(&a.as_str()))
            .unwrap_or_else(|| "mp3".to_string());

        let raw_dir = payload
            .output_dir
            .filter(|s| !s.trim().is_empty())
            .unwrap_or_else(|| settings.download_dir.clone());
        let expanded_dir = expand_tilde(raw_dir.trim());
        std::fs::create_dir_all(&expanded_dir)
            .map_err(|e| format!("Could not access or create download folder: {e}"))?;
        let canonical_dir = std::fs::canonicalize(&expanded_dir).unwrap_or(expanded_dir);
        let resolved_dir = crate::util::strip_windows_verbatim(&canonical_dir);

        let embed_thumbnail = payload.embed_thumbnail.unwrap_or(settings.embed_thumbnail);
        let embed_metadata = payload.embed_metadata.unwrap_or(settings.embed_metadata);
        let download_subtitles = payload.download_subtitles.unwrap_or(false);

        let clip_start_sec = parse_timecode(payload.clip_start.as_deref())?;
        let clip_end_sec = parse_timecode(payload.clip_end.as_deref())?;
        if let (Some(s), Some(e)) = (clip_start_sec, clip_end_sec) {
            if e <= s {
                return Err("Clip end time must be greater than start time.".to_string());
            }
        }
        let has_clip = clip_start_sec.is_some() || clip_end_sec.is_some();

        let mut created: Vec<(Job, Arc<AttemptState>)> = Vec::new();
        {
            let mut guard = self.state.lock().unwrap();
            for item in items {
                let raw_url = item.url.unwrap_or_default();
                let url_str = raw_url.trim().to_string();
                if !is_valid_http_url(&url_str) {
                    continue;
                }

                let job_id = Uuid::new_v4().simple().to_string()[..12].to_string();
                let mut format_label = if mode == "audio" {
                    format!("Audio ({})", audio_format.to_uppercase())
                } else if mode == "video_only" {
                    "Video Only".to_string()
                } else if quality == "best" {
                    "Best MP4".to_string()
                } else {
                    format!("{quality}p MP4")
                };
                if has_clip {
                    let s_lbl = format_duration(Some(clip_start_sec.unwrap_or(0.0)));
                    let e_lbl = clip_end_sec
                        .map(|e| format_duration(Some(e)))
                        .unwrap_or_else(|| "End".to_string());
                    format_label = format!("{format_label} · {s_lbl}-{e_lbl}");
                }

                let job = Job {
                    id: job_id.clone(),
                    seq: 1,
                    title: clean_title(item.title.as_deref(), &url_str),
                    url: url_str,
                    uploader: item.uploader.unwrap_or_default(),
                    thumbnail: item.thumbnail.unwrap_or_default(),
                    duration_string: item.duration_string.unwrap_or_default(),
                    mode: mode.clone(),
                    quality: quality.clone(),
                    audio_format: audio_format.clone(),
                    format_label,
                    output_dir: resolved_dir.clone(),
                    embed_thumbnail,
                    embed_metadata,
                    download_subtitles,
                    clip_start_sec,
                    clip_end_sec,
                    status: "queued".to_string(),
                    status_text: "Waiting in queue…".to_string(),
                    progress: 0.0,
                    speed_text: String::new(),
                    eta_text: String::new(),
                    size_text: String::new(),
                    filepath: String::new(),
                    error: String::new(),
                    raw_error: String::new(),
                    created_at: now_unix_secs(),
                };
                let initial_target = if has_clip {
                    clip_end_sec.map(|e| (e - clip_start_sec.unwrap_or(0.0)).max(0.5))
                } else {
                    None
                };
                let attempt = Arc::new(AttemptState::new(has_clip, initial_target));
                guard.jobs.insert(job_id.clone(), job.clone());
                guard.job_order.insert(0, job_id);
                guard.attempts.insert(job.id.clone(), Arc::clone(&attempt));
                created.push((job, attempt));
            }
        }

        if created.is_empty() {
            return Err("No valid http:// or https:// links were found.".to_string());
        }

        // Persist and publish queued events BEFORE pushing into the work queue.
        self.save_history().await;
        for (job, _) in &created {
            self.publish_job(job, "job_added");
        }
        {
            let mut guard = self.state.lock().unwrap();
            for (job, attempt) in &created {
                guard.queue.push_back((job.id.clone(), Arc::clone(attempt)));
            }
        }
        self.scheduler_notify.notify_one();
        Ok(created.into_iter().map(|(j, _)| j).collect())
    }

    pub async fn cancel_job(&self, job_id: &str) -> Option<Job> {
        let (updated, pid_to_kill) = {
            let mut guard = self.state.lock().unwrap();
            let is_terminal = guard.jobs.get(job_id)?.is_terminal();
            if is_terminal {
                return guard.jobs.get(job_id).cloned();
            }
            let pid = guard.attempts.get(job_id).and_then(|a| a.cancel());
            let job = guard.jobs.get_mut(job_id)?;
            job.seq += 1;
            if job.status == "queued" {
                job.status = "cancelled".to_string();
                job.status_text = "Cancelled".to_string();
            } else {
                job.status_text = "Cancelling…".to_string();
            }
            (job.clone(), pid)
        };

        self.save_history().await;
        self.publish_job(&updated, "job_update");
        if let Some(pid) = pid_to_kill {
            tokio::task::spawn_blocking(move || terminate_process_tree(pid));
        }
        Some(updated)
    }

    pub async fn retry_job(&self, job_id: &str) -> Option<Job> {
        let (updated, attempt) = {
            let mut guard = self.state.lock().unwrap();
            let (updated, has_clip, initial_target) = {
                let job = guard.jobs.get_mut(job_id)?;
                if job.status != "error" && job.status != "cancelled" {
                    return None;
                }
                job.status = "queued".to_string();
                job.status_text = "Waiting in queue…".to_string();
                job.progress = 0.0;
                job.speed_text.clear();
                job.eta_text.clear();
                job.size_text.clear();
                job.filepath.clear();
                job.error.clear();
                job.raw_error.clear();
                job.seq += 1;

                let has_clip = job.clip_start_sec.is_some() || job.clip_end_sec.is_some();
                let initial_target = if has_clip {
                    job.clip_end_sec
                        .map(|e| (e - job.clip_start_sec.unwrap_or(0.0)).max(0.5))
                } else {
                    None
                };
                (job.clone(), has_clip, initial_target)
            };
            let new_attempt = Arc::new(AttemptState::new(has_clip, initial_target));
            guard
                .attempts
                .insert(job_id.to_string(), Arc::clone(&new_attempt));
            (updated, new_attempt)
        };

        self.save_history().await;
        self.publish_job(&updated, "job_update");
        {
            let mut guard = self.state.lock().unwrap();
            guard.queue.push_back((job_id.to_string(), attempt));
        }
        self.scheduler_notify.notify_one();
        Some(updated)
    }

    pub async fn remove_job(&self, job_id: &str) -> bool {
        let removed = {
            let mut guard = self.state.lock().unwrap();
            let Some(job) = guard.jobs.get(job_id) else {
                return false;
            };
            if job.is_active() {
                return false;
            }
            guard.jobs.remove(job_id);
            guard.job_order.retain(|id| id != job_id);
            guard.attempts.remove(job_id);
            guard.last_emit.remove(job_id);
            true
        };
        if removed {
            self.save_history().await;
            self.publish("job_removed", serde_json::json!({ "id": job_id }));
        }
        removed
    }

    pub async fn clear_finished(&self) -> usize {
        let removed_ids: Vec<String> = {
            let mut guard = self.state.lock().unwrap();
            let ids: Vec<String> = guard
                .job_order
                .iter()
                .filter(|id| guard.jobs.get(*id).is_some_and(Job::is_terminal))
                .cloned()
                .collect();
            for id in &ids {
                guard.jobs.remove(id);
                guard.attempts.remove(id);
                guard.last_emit.remove(id);
            }
            guard.job_order.retain(|id| !ids.contains(id));
            ids
        };
        let count = removed_ids.len();
        if count > 0 {
            self.save_history().await;
            self.publish("jobs_cleared", serde_json::json!({ "ids": removed_ids }));
        }
        count
    }

    pub fn shutdown_all(&self) {
        let pids: Vec<u32> = {
            let mut guard = self.state.lock().unwrap();
            guard.shutting_down = true;
            guard
                .attempts
                .values()
                .filter_map(|a| a.cancel())
                .collect()
        };
        self.scheduler_notify.notify_waiters();
        for pid in pids {
            terminate_process_tree(pid);
        }
    }

    pub async fn update_ytdlp(&self) -> Result<String, String> {
        let exe = find_tool("yt-dlp")
            .ok_or_else(|| "yt-dlp was not found on PATH or next to Tapebox.exe.".to_string())?;
        let exe_str = exe.to_string_lossy().to_string();
        let is_scoop = exe_str.to_lowercase().contains("\\scoop\\");

        let mut cmd = Command::new(&exe);
        cmd.arg("-U")
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        hide_console_tokio(&mut cmd);
        let out = tokio::time::timeout(std::time::Duration::from_secs(120), cmd.output())
            .await
            .map_err(|_| "yt-dlp update timed out.".to_string())?
            .map_err(|e| format!("Failed to run yt-dlp -U: {e}"))?;

        let combined = format!(
            "{}\n{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        )
        .trim()
        .to_string();

        if out.status.success() {
            let last_line = combined.lines().last().unwrap_or("yt-dlp is up to date.");
            Ok(last_line.to_string())
        } else if is_scoop {
            Ok("yt-dlp is managed by Scoop. Run 'scoop update yt-dlp' in a terminal to update.".to_string())
        } else {
            Err(if combined.is_empty() {
                "yt-dlp update failed.".to_string()
            } else {
                combined
            })
        }
    }

    async fn scheduler_loop(self: Arc<Self>) {
        loop {
            let next_items: Vec<(String, Arc<AttemptState>)> = {
                let mut guard = self.state.lock().unwrap();
                if guard.shutting_down {
                    return;
                }
                let limit = guard.settings.concurrent_downloads.clamp(1, 4);
                let mut popped = Vec::new();
                while guard.running_count < limit {
                    if let Some(item) = guard.queue.pop_front() {
                        guard.running_count += 1;
                        popped.push(item);
                    } else {
                        break;
                    }
                }
                popped
            };

            if next_items.is_empty() {
                self.scheduler_notify.notified().await;
                continue;
            }

            for (job_id, attempt) in next_items {
                let mgr = Arc::clone(&self);
                tokio::spawn(async move {
                    mgr.run_job(job_id, attempt).await;
                    let mut guard = mgr.state.lock().unwrap();
                    guard.running_count = guard.running_count.saturating_sub(1);
                    drop(guard);
                    mgr.scheduler_notify.notify_one();
                });
            }
        }
    }

    async fn run_job(self: &Arc<Self>, job_id: String, attempt: Arc<AttemptState>) {
        enum StartAction {
            Skip,
            Cancelled(Option<Job>),
            Run(Job, Settings),
        }

        let action = {
            let mut guard = self.state.lock().unwrap();
            let is_current = guard
                .attempts
                .get(&job_id)
                .is_some_and(|cur| Arc::ptr_eq(cur, &attempt));
            if !is_current {
                StartAction::Skip
            } else if let Some(job) = guard.jobs.get_mut(&job_id) {
                if attempt.is_cancelled() {
                    if job.status != "cancelled" {
                        job.status = "cancelled".to_string();
                        job.status_text = "Cancelled".to_string();
                        job.seq += 1;
                        StartAction::Cancelled(Some(job.clone()))
                    } else {
                        StartAction::Cancelled(None)
                    }
                } else {
                    job.status = "downloading".to_string();
                    job.status_text = if attempt.clip_mode {
                        "Preparing clip download…".to_string()
                    } else {
                        "Fetching stream info…".to_string()
                    };
                    job.progress = 0.0;
                    job.speed_text.clear();
                    job.eta_text.clear();
                    job.size_text.clear();
                    job.error.clear();
                    job.raw_error.clear();
                    job.seq += 1;
                    let snap = job.clone();
                    StartAction::Run(snap, guard.settings.clone())
                }
            } else {
                StartAction::Skip
            }
        };

        let (snapshot, settings) = match action {
            StartAction::Skip => return,
            StartAction::Cancelled(maybe_snap) => {
                if let Some(snap) = maybe_snap {
                    self.publish_job(&snap, "job_update");
                    self.save_history().await;
                }
                return;
            }
            StartAction::Run(snap, cfg) => (snap, cfg),
        };

        self.publish_job(&snapshot, "job_update");

        let outcome = self.execute_job(&snapshot, &settings, &attempt).await;
        match outcome {
            Ok(resolved_final) => {
                if attempt.is_cancelled() {
                    attempt.cleanup_temp_files();
                    self.finish_cancelled(&job_id);
                } else {
                    let size_text = std::fs::metadata(&resolved_final)
                        .ok()
                        .map(|m| format_bytes(Some(m.len() as f64)))
                        .unwrap_or_default();
                    let mut guard = self.state.lock().unwrap();
                    if let Some(cur) = guard.jobs.get_mut(&job_id) {
                        cur.status = "completed".to_string();
                        cur.progress = 100.0;
                        cur.speed_text.clear();
                        cur.eta_text.clear();
                        cur.size_text = size_text;
                        cur.filepath = resolved_final.clone();
                        if cur.title == cur.url
                            || cur.title.trim().is_empty()
                        {
                            if let Some(stem) = Path::new(&resolved_final)
                                .file_stem()
                                .and_then(|s| s.to_str())
                            {
                                cur.title = clean_title(Some(stem), "Untitled media");
                            }
                        }
                        cur.status_text = "Completed".to_string();
                        cur.seq += 1;
                    }
                    guard.last_emit.remove(&job_id);
                }
            }
            Err(raw_err) => {
                if attempt.is_cancelled() {
                    attempt.cleanup_temp_files();
                    self.finish_cancelled(&job_id);
                } else {
                    let err_tail = attempt.error_tail();
                    let full_err = if !err_tail.is_empty()
                        && raw_err != err_tail
                        && raw_err.to_lowercase().contains("exited with code")
                    {
                        format!("{raw_err}\n{err_tail}")
                    } else if raw_err.is_empty() && !err_tail.is_empty() {
                        err_tail
                    } else {
                        raw_err
                    };
                    let mut guard = self.state.lock().unwrap();
                    if let Some(cur) = guard.jobs.get_mut(&job_id) {
                        cur.status = "error".to_string();
                        cur.status_text = "Failed".to_string();
                        cur.error = friendly_error(&full_err);
                        cur.raw_error = full_err;
                        cur.speed_text.clear();
                        cur.eta_text.clear();
                        cur.seq += 1;
                    }
                    guard.last_emit.remove(&job_id);
                }
            }
        }

        self.save_history().await;
        self.emit_job_update(&job_id, false);
    }

    fn finish_cancelled(&self, job_id: &str) {
        let mut guard = self.state.lock().unwrap();
        if let Some(cur) = guard.jobs.get_mut(job_id) {
            cur.status = "cancelled".to_string();
            cur.status_text = "Cancelled".to_string();
            cur.speed_text.clear();
            cur.eta_text.clear();
            cur.seq += 1;
        }
        guard.last_emit.remove(job_id);
    }

    async fn execute_job(
        self: &Arc<Self>,
        snapshot: &Job,
        settings: &Settings,
        attempt: &Arc<AttemptState>,
    ) -> Result<String, String> {
        let (exe, mut args) = Self::base_ytdlp_args(settings)?;

        let out_dir = PathBuf::from(&snapshot.output_dir);
        std::fs::create_dir_all(&out_dir)
            .map_err(|e| format!("Could not create download folder: {e}"))?;

        let has_clip = snapshot.clip_start_sec.is_some() || snapshot.clip_end_sec.is_some();

        // For clip downloads, probe duration first so we validate start < duration and clamp progress.
        if has_clip {
            let start_s = snapshot.clip_start_sec.unwrap_or(0.0);
            let mut probe_args = args.clone();
            probe_args.push("--dump-single-json".to_string());
            probe_args.push("--no-playlist".to_string());
            probe_args.push(snapshot.url.clone());

            if let Ok(info) = run_ytdlp_json_cancellable(&exe, &probe_args, attempt).await {
                self.apply_metadata(&snapshot.id, &info);
                if let Some(total_dur) = info.get("duration").and_then(Value::as_f64) {
                    if total_dur.is_finite() && total_dur > 0.0 {
                        if start_s >= total_dur {
                            return Err(format!(
                                "Clip start time ({}) exceeds video duration ({}).",
                                format_duration(Some(start_s)),
                                format_duration(Some(total_dur))
                            ));
                        }
                        let effective_end = snapshot
                            .clip_end_sec
                            .map(|e| e.min(total_dur))
                            .unwrap_or(total_dur);
                        attempt.set_target_duration(Some((effective_end - start_s).max(0.5)));
                    }
                }
            }
            if attempt.is_cancelled() {
                return Err("Download cancelled by user".to_string());
            }
        }

        let tmpl = filename_template(&settings.filename_style);
        let outtmpl = out_dir.join(tmpl).to_string_lossy().to_string();

        args.push("--no-playlist".to_string());
        args.push("--newline".to_string());
        args.push("--no-simulate".to_string());
        args.push("--progress".to_string());
        args.push("--progress-template".to_string());
        args.push("download:TBPROG|%(progress.status)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s|%(progress.filename)s|%(progress.tmpfilename)s".to_string());
        args.push("--print".to_string());
        args.push("before_dl:TBJSON|%(title)j\t%(uploader)j\t%(channel)j\t%(thumbnail)j\t%(duration)j\t%(filename)j".to_string());
        args.push("--print".to_string());
        args.push("after_move:TBFILE|%(filepath)s".to_string());
        args.push("-o".to_string());
        args.push(outtmpl);

        if settings.speed_limit_kbps > 0 {
            args.push("--limit-rate".to_string());
            args.push(format!("{}K", settings.speed_limit_kbps));
        }

        let mode = snapshot.mode.as_str();
        let quality = snapshot.quality.as_str();
        let audio_format = snapshot.audio_format.as_str();
        let prefer_h264 = settings.prefer_h264;

        if mode == "audio" {
            args.extend(["-f".to_string(), "ba/b".to_string()]);
            args.extend(["-x".to_string(), "--audio-format".to_string(), audio_format.to_string()]);
            args.extend([
                "--audio-quality".to_string(),
                if audio_format == "mp3" { "320K" } else { "0" }.to_string(),
            ]);
            if snapshot.embed_metadata {
                args.push("--embed-metadata".to_string());
            }
            if snapshot.embed_thumbnail && matches!(audio_format, "mp3" | "m4a" | "flac") {
                args.push("--embed-thumbnail".to_string());
            }
        } else if mode == "video_only" {
            let fmt = video_format_selector(mode, quality, prefer_h264);
            args.extend(["-f".to_string(), fmt]);
            args.extend(["--merge-output-format".to_string(), "mp4".to_string()]);
        } else {
            // Prefer MP4-compatible AAC (m4a) so stream-copy clipping and MP4 muxing stay fast.
            let fmt = video_format_selector(mode, quality, prefer_h264);
            args.extend(["-f".to_string(), fmt]);
            args.extend(["--merge-output-format".to_string(), "mp4".to_string()]);
            if snapshot.embed_metadata {
                args.push("--embed-metadata".to_string());
            }
            if snapshot.embed_thumbnail {
                args.push("--embed-thumbnail".to_string());
            }
        }

        if snapshot.download_subtitles {
            let langs = sanitize_subtitles_lang(&settings.subtitles_lang);
            args.push("--write-subs".to_string());
            args.push("--write-auto-subs".to_string());
            args.push("--sub-langs".to_string());
            args.push(langs);
            if mode == "video_audio" {
                args.push("--embed-subs".to_string());
            }
        }

        if has_clip {
            let start_s = snapshot.clip_start_sec.unwrap_or(0.0);
            let end_s = snapshot.clip_end_sec.unwrap_or(f64::INFINITY);
            args.push("--download-sections".to_string());
            args.push(format!(
                "*{}-{}",
                format_download_range_time(start_s),
                format_download_range_time(end_s)
            ));
            args.push("--downloader-args".to_string());
            args.push("ffmpeg:-progress pipe:2 -nostats -loglevel error".to_string());
        }

        args.push(snapshot.url.clone());

        let mut cmd = Command::new(&exe);
        cmd.args(&args)
            .env("PYTHONUTF8", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        hide_console_tokio(&mut cmd);

        let mut child = cmd
            .spawn()
            .map_err(|e| format!("Failed to start yt-dlp: {e}"))?;
        let pid = child.id();
        attempt.set_pid(pid);
        if attempt.is_cancelled() {
            if let Some(p) = pid {
                terminate_process_tree(p);
            }
            let _ = child.wait().await;
            attempt.set_pid(None);
            return Err("Download cancelled by user".to_string());
        }

        let stdout = child.stdout.take();
        let stderr = child.stderr.take();
        let reported_files: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));

        let stdout_task = stdout.map(|stream| {
            let mgr = Arc::clone(self);
            let job_id = snapshot.id.clone();
            let attempt = Arc::clone(attempt);
            let files = Arc::clone(&reported_files);
            tokio::spawn(async move {
                let mut lines = BufReader::new(stream).lines();
                while let Ok(Some(line)) = lines.next_line().await {
                    mgr.handle_ytdlp_stdout_line(&job_id, &attempt, &files, line.trim());
                }
            })
        });

        let stderr_task = stderr.map(|stream| {
            let mgr = Arc::clone(self);
            let job_id = snapshot.id.clone();
            let attempt = Arc::clone(attempt);
            tokio::spawn(async move {
                let mut lines = BufReader::new(stream).lines();
                let mut ff_block: HashMap<String, String> = HashMap::new();
                while let Ok(Some(line)) = lines.next_line().await {
                    mgr.handle_ytdlp_stderr_line(&job_id, &attempt, &mut ff_block, line.trim());
                }
            })
        });

        let status = child
            .wait()
            .await
            .map_err(|e| format!("Failed waiting for yt-dlp: {e}"))?;
        attempt.set_pid(None);

        if let Some(t) = stdout_task {
            let _ = tokio::time::timeout(std::time::Duration::from_secs(2), t).await;
        }
        if let Some(t) = stderr_task {
            let _ = tokio::time::timeout(std::time::Duration::from_secs(2), t).await;
        }

        if attempt.is_cancelled() {
            return Err("Download cancelled by user".to_string());
        }

        if !status.success() {
            let tail = attempt.error_tail();
            return Err(if tail.is_empty() {
                format!("yt-dlp exited with code {}", status.code().unwrap_or(-1))
            } else {
                tail
            });
        }

        let files = reported_files.lock().unwrap().clone();
        let resolved = files
            .iter()
            .rev()
            .find(|p| Path::new(p).is_file())
            .cloned()
            .or_else(|| files.last().cloned())
            .unwrap_or_default();

        if resolved.is_empty() {
            return Err("Could not locate the finished media file after download.".to_string());
        }
        let canonical = std::fs::canonicalize(&resolved)
            .map(|p| crate::util::strip_windows_verbatim(&p))
            .unwrap_or(resolved);
        Ok(canonical)
    }

    fn apply_metadata(&self, job_id: &str, info: &Value) {
        let mut guard = self.state.lock().unwrap();
        let Some(cur) = guard.jobs.get_mut(job_id) else {
            return;
        };
        if let Some(t) = info.get("title").and_then(Value::as_str) {
            cur.title = clean_title(Some(t), &cur.title);
        }
        if let Some(u) = info
            .get("uploader")
            .or_else(|| info.get("channel"))
            .and_then(Value::as_str)
        {
            if !u.is_empty() {
                cur.uploader = u.to_string();
            }
        }
        if let Some(th) = info.get("thumbnail").and_then(Value::as_str) {
            if !th.is_empty() {
                cur.thumbnail = th.to_string();
            }
        }
        if cur.duration_string.is_empty() {
            if let Some(d) = info.get("duration").and_then(Value::as_f64) {
                cur.duration_string = format_duration(Some(d));
            }
        }
    }

    fn handle_ytdlp_stdout_line(
        &self,
        job_id: &str,
        attempt: &Arc<AttemptState>,
        reported_files: &Arc<Mutex<Vec<String>>>,
        line: &str,
    ) {
        if line.is_empty() {
            return;
        }
        if let Some(rest) = line.strip_prefix("TBFILE|") {
            let fp = rest.trim();
            if !fp.is_empty() && fp != "NA" {
                reported_files.lock().unwrap().push(fp.to_string());
            }
            return;
        }
        if let Some(after_dest) = line.strip_prefix("[download] Destination:") {
            let dest = after_dest.trim();
            if !dest.is_empty() {
                attempt.add_temp_file(&format!("{dest}.part"));
            }
            return;
        }
        if let Some(rest) = line.strip_prefix("TBJSON|") {
            let parts: Vec<&str> = rest.split('\t').collect();
            if parts.len() >= 5 {
                let title = serde_json::from_str::<String>(parts[0]).ok();
                let uploader = serde_json::from_str::<String>(parts[1]).ok();
                let channel = serde_json::from_str::<String>(parts[2]).ok();
                let thumbnail = serde_json::from_str::<String>(parts[3]).ok();
                let duration = serde_json::from_str::<f64>(parts[4]).ok();
                if let Some(fp) = parts.get(5).and_then(|s| serde_json::from_str::<String>(s).ok()) {
                    if !fp.is_empty() && fp != "NA" {
                        attempt.add_temp_file(&format!("{fp}.part"));
                    }
                }
                let mut guard = self.state.lock().unwrap();
                if let Some(cur) = guard.jobs.get_mut(job_id) {
                    if let Some(t) = title {
                        cur.title = clean_title(Some(&t), &cur.title);
                    }
                    if let Some(u) = uploader.filter(|s| !s.is_empty()).or(channel) {
                        if !u.is_empty() {
                            cur.uploader = u;
                        }
                    }
                    if let Some(th) = thumbnail.filter(|s| !s.is_empty()) {
                        cur.thumbnail = th;
                    }
                    if let Some(d) = duration.filter(|d| d.is_finite() && *d > 0.0) {
                        if cur.duration_string.is_empty() {
                            cur.duration_string = format_duration(Some(d));
                        }
                    }
                }
            }
            return;
        }
        if let Some(rest) = line.strip_prefix("TBPROG|") {
            if attempt.is_cancelled() {
                return;
            }
            let parts: Vec<&str> = rest.splitn(8, '|').collect();
            if parts.len() < 6 {
                return;
            }
            let status = parts[0].trim();
            let downloaded = parse_f64_field(parts[1]).unwrap_or(0.0);
            let total = parse_f64_field(parts[2]).or_else(|| parse_f64_field(parts[3])).unwrap_or(0.0);
            let speed = parse_f64_field(parts[4]);
            let eta = parse_f64_field(parts[5]);
            if let Some(fname) = parts.get(6).map(|s| s.trim()).filter(|s| !s.is_empty() && *s != "NA") {
                if status == "finished" {
                    reported_files.lock().unwrap().push(fname.to_string());
                }
            }
            if let Some(tmp) = parts.get(7).map(|s| s.trim()).filter(|s| !s.is_empty() && *s != "NA") {
                attempt.add_temp_file(tmp);
            }

            let mut force_emit = false;
            {
                let mut guard = self.state.lock().unwrap();
                let Some(cur) = guard.jobs.get_mut(job_id) else {
                    return;
                };
                if attempt.is_cancelled() {
                    return;
                }
                if status == "downloading" {
                    let pct = if total > 0.0 {
                        (downloaded / total * 100.0).clamp(0.0, 99.5)
                    } else {
                        0.0
                    };
                    cur.status = "downloading".to_string();
                    cur.progress = (pct * 10.0).round() / 10.0;
                    cur.speed_text = speed
                        .map(|s| format!("{}/s", format_bytes(Some(s))))
                        .unwrap_or_default();
                    cur.eta_text = format_duration(eta);
                    if total > 0.0 {
                        cur.size_text = format!(
                            "{} / {}",
                            format_bytes(Some(downloaded)),
                            format_bytes(Some(total))
                        );
                        let disp = (cur.progress.round() as u32).min(99);
                        cur.status_text = format!("Downloading… {disp}%");
                    } else if downloaded > 0.0 {
                        cur.size_text = format_bytes(Some(downloaded));
                        cur.status_text = format!("Downloading… {}", cur.size_text);
                    }
                    cur.seq += 1;
                } else if status == "finished" {
                    cur.status = "processing".to_string();
                    cur.progress = 99.0;
                    cur.speed_text.clear();
                    cur.eta_text.clear();
                    cur.status_text = "Processing with FFmpeg…".to_string();
                    cur.seq += 1;
                    force_emit = true;
                }
            }
            self.emit_job_update(job_id, !force_emit);
        }
    }

    fn handle_ytdlp_stderr_line(
        &self,
        job_id: &str,
        attempt: &Arc<AttemptState>,
        ff_block: &mut HashMap<String, String>,
        line: &str,
    ) {
        if line.is_empty() {
            return;
        }
        if let Some((k, v)) = line.split_once('=') {
            if matches!(
                k,
                "frame"
                    | "fps"
                    | "bitrate"
                    | "total_size"
                    | "out_time_us"
                    | "out_time_ms"
                    | "out_time"
                    | "dup_frames"
                    | "drop_frames"
                    | "speed"
                    | "progress"
            ) || k.starts_with("stream_")
            {
                ff_block.insert(k.to_string(), v.trim().to_string());
                if k == "progress" {
                    let out_sec = ff_block
                        .get("out_time_us")
                        .and_then(|s| s.parse::<i64>().ok())
                        .filter(|&us| us >= 0)
                        .map(|us| us as f64 / 1_000_000.0)
                        .or_else(|| ff_block.get("out_time").and_then(|s| parse_ffmpeg_out_time(s)));
                    let total_size = ff_block
                        .get("total_size")
                        .and_then(|s| s.parse::<u64>().ok())
                        .unwrap_or(0);
                    let raw_speed = ff_block.get("speed").cloned().unwrap_or_default();
                    let speed_mult = parse_ffmpeg_speed(&raw_speed);

                    self.apply_ffmpeg_progress(job_id, attempt, out_sec, total_size, speed_mult, &raw_speed);
                    ff_block.clear();
                }
                return;
            }
        }
        if let Some(after_dest) = line.strip_prefix("[download] Destination:") {
            let dest = after_dest.trim();
            if !dest.is_empty() {
                attempt.add_temp_file(&format!("{dest}.part"));
            }
            return;
        }
        if line.starts_with("ERROR:") || !line.starts_with('[') {
            attempt.add_error_line(line);
        }
    }

    fn apply_ffmpeg_progress(
        &self,
        job_id: &str,
        attempt: &Arc<AttemptState>,
        out_sec: Option<f64>,
        total_size: u64,
        speed_mult: Option<f64>,
        raw_speed: &str,
    ) {
        if attempt.is_cancelled() {
            return;
        }
        {
            let mut guard = self.state.lock().unwrap();
            let Some(cur) = guard.jobs.get_mut(job_id) else {
                return;
            };
            if cur.status != "downloading" || attempt.is_cancelled() {
                return;
            }
            let target_dur = attempt.target_duration();
            let pct = match (target_dur, out_sec) {
                (Some(td), Some(os)) if td > 0.0 => (os / td * 100.0).clamp(0.0, 99.5),
                _ => 0.0,
            };
            cur.progress = (pct * 10.0).round() / 10.0;
            if total_size > 0 {
                cur.size_text = format_bytes(Some(total_size as f64));
            }
            cur.speed_text = if speed_mult.is_some() {
                raw_speed.to_string()
            } else {
                String::new()
            };
            cur.eta_text = match (target_dur, out_sec, speed_mult) {
                (Some(td), Some(os), Some(sp)) if td > 0.0 && os < td => {
                    format_duration(Some(((td - os) / sp).max(0.0)))
                }
                _ => String::new(),
            };
            let prefix = if attempt.clip_mode {
                "Downloading clip"
            } else {
                "Downloading"
            };
            if pct > 0.0 {
                let disp = (cur.progress.round() as u32).min(99);
                if disp > 0 {
                    cur.status_text = format!("{prefix}… {disp}%");
                } else if !cur.size_text.is_empty() {
                    cur.status_text = format!("{prefix}… {}", cur.size_text);
                } else {
                    cur.status_text = format!("{prefix}…");
                }
            } else if !cur.size_text.is_empty() {
                cur.status_text = format!("{prefix}… {}", cur.size_text);
            } else {
                cur.status_text = format!("{prefix}…");
            }
            cur.seq += 1;
        }
        self.emit_job_update(job_id, true);
    }
}

async fn run_ytdlp_json(exe: &Path, args: &[String]) -> Result<Value, String> {
    let mut cmd = Command::new(exe);
    cmd.args(args)
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    hide_console_tokio(&mut cmd);

    let out = tokio::time::timeout(std::time::Duration::from_secs(60), cmd.output())
        .await
        .map_err(|_| "Timed out while reading video metadata.".to_string())?
        .map_err(|e| format!("Failed to run yt-dlp: {e}"))?;

    if !out.status.success() {
        let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();
        return Err(if stderr.is_empty() {
            "Could not retrieve information for that link.".to_string()
        } else {
            stderr
        });
    }

    let stdout = String::from_utf8_lossy(&out.stdout);
    let json_line = stdout
        .lines()
        .rev()
        .find(|l| l.trim_start().starts_with('{'))
        .unwrap_or(stdout.trim());
    serde_json::from_str(json_line)
        .map_err(|e| format!("Failed to parse yt-dlp metadata response: {e}"))
}

async fn run_ytdlp_json_cancellable(
    exe: &Path,
    args: &[String],
    attempt: &Arc<AttemptState>,
) -> Result<Value, String> {
    let mut cmd = Command::new(exe);
    cmd.args(args)
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    hide_console_tokio(&mut cmd);

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Failed to start yt-dlp probe: {e}"))?;
    let pid = child.id();
    attempt.set_pid(pid);
    if attempt.is_cancelled() {
        if let Some(p) = pid {
            terminate_process_tree(p);
        }
        let _ = child.wait().await;
        attempt.set_pid(None);
        return Err("Download cancelled by user".to_string());
    }

    let out = tokio::time::timeout(std::time::Duration::from_secs(45), child.wait_with_output())
        .await
        .map_err(|_| {
            if let Some(p) = pid {
                terminate_process_tree(p);
            }
            attempt.set_pid(None);
            "Timed out probing video duration.".to_string()
        })?
        .map_err(|e| {
            attempt.set_pid(None);
            format!("Failed probing video duration: {e}")
        })?;
    attempt.set_pid(None);

    if !out.status.success() {
        return Err(String::from_utf8_lossy(&out.stderr).trim().to_string());
    }
    let stdout = String::from_utf8_lossy(&out.stdout);
    let json_line = stdout
        .lines()
        .rev()
        .find(|l| l.trim_start().starts_with('{'))
        .unwrap_or(stdout.trim());
    serde_json::from_str(json_line).map_err(|e| format!("Invalid probe JSON: {e}"))
}

fn load_settings(path: &Path) -> Settings {
    if let Ok(raw) = std::fs::read_to_string(path) {
        if let Ok(saved) = serde_json::from_str::<Settings>(&raw) {
            return saved;
        }
    }
    Settings::default()
}

fn load_history(path: &Path) -> (HashMap<String, Job>, Vec<String>) {
    let mut jobs = HashMap::new();
    let mut order = Vec::new();
    let Ok(raw) = std::fs::read_to_string(path) else {
        return (jobs, order);
    };
    let Ok(items) = serde_json::from_str::<Vec<Job>>(&raw) else {
        return (jobs, order);
    };
    for mut item in items.into_iter().take(100) {
        if item.is_active() {
            item.status = "cancelled".to_string();
            item.status_text = "Interrupted when app closed".to_string();
        }
        let fallback_name = if !item.filepath.is_empty() {
            Path::new(&item.filepath)
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("Untitled media")
                .to_string()
        } else if !item.url.is_empty() {
            item.url.clone()
        } else {
            "Untitled media".to_string()
        };
        let fb = clean_title(Some(&fallback_name), "Untitled media");
        item.title = clean_title(Some(&item.title), &fb);
        let id = item.id.clone();
        if !jobs.contains_key(&id) {
            order.push(id.clone());
            jobs.insert(id, item);
        }
    }
    (jobs, order)
}

fn default_qualities() -> Vec<QualityOption> {
    vec![
        QualityOption {
            value: "best".to_string(),
            label: "Best Available".to_string(),
            detail: "Highest quality".to_string(),
        },
        QualityOption {
            value: "2160".to_string(),
            label: "2160p (4K UHD)".to_string(),
            detail: String::new(),
        },
        QualityOption {
            value: "1440".to_string(),
            label: "1440p (2K QHD)".to_string(),
            detail: String::new(),
        },
        QualityOption {
            value: "1080".to_string(),
            label: "1080p (Full HD)".to_string(),
            detail: String::new(),
        },
        QualityOption {
            value: "720".to_string(),
            label: "720p (HD)".to_string(),
            detail: String::new(),
        },
        QualityOption {
            value: "480".to_string(),
            label: "480p (SD)".to_string(),
            detail: String::new(),
        },
    ]
}

fn pick_thumbnail(info: &Value) -> String {
    if let Some(t) = info.get("thumbnail").and_then(Value::as_str) {
        if !t.is_empty() {
            return t.to_string();
        }
    }
    if let Some(arr) = info.get("thumbnails").and_then(Value::as_array) {
        if let Some(url) = arr
            .iter()
            .rev()
            .find_map(|item| item.get("url").and_then(Value::as_str))
        {
            return url.to_string();
        }
    }
    String::new()
}

fn value_to_string(val: Option<&Value>) -> Option<String> {
    match val? {
        Value::String(s) => Some(s.clone()),
        Value::Number(n) => Some(n.to_string()),
        _ => None,
    }
}

fn parse_json_u64(val: &Value) -> Option<u64> {
    match val {
        Value::Number(n) => n.as_u64().or_else(|| n.as_i64().map(|i| i.max(0) as u64)),
        Value::String(s) => s.trim().parse::<u64>().ok(),
        _ => None,
    }
}

fn expand_tilde(raw: &str) -> PathBuf {
    if let Some(rest) = raw.strip_prefix("~/").or_else(|| raw.strip_prefix("~\\")) {
        if let Some(home) = dirs::home_dir() {
            return home.join(rest);
        }
    } else if raw == "~" {
        if let Some(home) = dirs::home_dir() {
            return home;
        }
    }
    PathBuf::from(raw)
}

pub(crate) fn video_format_selector(mode: &str, quality: &str, prefer_h264: bool) -> String {
    let q_num = quality.parse::<u64>().ok();
    if mode == "video_only" {
        if let Some(h) = q_num {
            if prefer_h264 && h <= 1080 {
                format!("bv*[height<={h}][vcodec^=avc1]/bv*[height<={h}]/bv*")
            } else {
                format!("bv*[height<={h}]/bv*")
            }
        } else if prefer_h264 {
            "bv*[vcodec^=avc1]/bv*[ext=mp4]/bv*".to_string()
        } else {
            "bv*".to_string()
        }
    } else if let Some(h) = q_num {
        if prefer_h264 && h <= 1080 {
            format!(
                "bv*[height<={h}][vcodec^=avc1]+ba[ext=m4a]/bv*[height<={h}]+ba[ext=m4a]/bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b"
            )
        } else {
            format!("bv*[height<={h}]+ba[ext=m4a]/bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b")
        }
    } else if prefer_h264 {
        "bv*[vcodec^=avc1]+ba[ext=m4a]/bv*+ba[ext=m4a]/bv*+ba/b".to_string()
    } else {
        "bv*+ba[ext=m4a]/bv*+ba/b".to_string()
    }
}
