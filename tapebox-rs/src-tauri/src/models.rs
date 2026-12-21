use serde::{Deserialize, Serialize};
use std::path::PathBuf;

pub const APP_NAME: &str = "Tapebox";
pub const APP_VERSION: &str = "2.0.0";

pub const ALLOWED_BROWSERS: &[&str] = &[
    "none", "chrome", "edge", "firefox", "brave", "opera", "vivaldi",
];

pub const ALLOWED_AUDIO_FORMATS: &[&str] = &["mp3", "m4a", "wav", "flac"];
pub const ALLOWED_MODES: &[&str] = &["video_audio", "audio", "video_only"];

pub fn filename_template(style: &str) -> &'static str {
    match style {
        "channel_title" => "%(uploader)s - %(title)s.%(ext)s",
        "title_quality" => "%(title)s [%(resolution)s].%(ext)s",
        "title_id" => "%(title)s [%(id)s].%(ext)s",
        _ => "%(title)s.%(ext)s",
    }
}

pub fn is_valid_filename_style(style: &str) -> bool {
    matches!(
        style,
        "clean" | "channel_title" | "title_quality" | "title_id"
    )
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Settings {
    pub download_dir: String,
    pub filename_style: String,
    pub cookies_browser: String,
    pub concurrent_downloads: usize,
    pub embed_metadata: bool,
    pub embed_thumbnail: bool,
    pub subtitles_lang: String,
    pub speed_limit_kbps: u64,
    pub prefer_h264: bool,
}

impl Default for Settings {
    fn default() -> Self {
        let default_dir = dirs::download_dir()
            .unwrap_or_else(|| PathBuf::from("."))
            .join("Tapebox");
        Self {
            download_dir: default_dir.to_string_lossy().to_string(),
            filename_style: "clean".to_string(),
            cookies_browser: "none".to_string(),
            concurrent_downloads: 2,
            embed_metadata: true,
            embed_thumbnail: true,
            subtitles_lang: "en".to_string(),
            speed_limit_kbps: 0,
            prefer_h264: false,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SettingsPatch {
    pub download_dir: Option<String>,
    pub filename_style: Option<String>,
    pub cookies_browser: Option<String>,
    pub concurrent_downloads: Option<serde_json::Value>,
    pub embed_metadata: Option<bool>,
    pub embed_thumbnail: Option<bool>,
    pub subtitles_lang: Option<String>,
    pub speed_limit_kbps: Option<serde_json::Value>,
    pub prefer_h264: Option<bool>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Job {
    pub id: String,
    #[serde(default)]
    pub seq: u64,
    pub url: String,
    pub title: String,
    #[serde(default)]
    pub uploader: String,
    #[serde(default)]
    pub thumbnail: String,
    #[serde(default)]
    pub duration_string: String,
    #[serde(default = "default_mode")]
    pub mode: String,
    #[serde(default = "default_quality")]
    pub quality: String,
    #[serde(default = "default_audio_format")]
    pub audio_format: String,
    #[serde(default)]
    pub format_label: String,
    #[serde(default)]
    pub output_dir: String,
    #[serde(default = "default_true")]
    pub embed_thumbnail: bool,
    #[serde(default = "default_true")]
    pub embed_metadata: bool,
    #[serde(default)]
    pub download_subtitles: bool,
    #[serde(default)]
    pub clip_start_sec: Option<f64>,
    #[serde(default)]
    pub clip_end_sec: Option<f64>,
    #[serde(default = "default_queued")]
    pub status: String,
    #[serde(default = "default_waiting")]
    pub status_text: String,
    #[serde(default)]
    pub progress: f64,
    #[serde(default)]
    pub speed_text: String,
    #[serde(default)]
    pub eta_text: String,
    #[serde(default)]
    pub size_text: String,
    #[serde(default)]
    pub filepath: String,
    #[serde(default)]
    pub error: String,
    #[serde(default)]
    pub raw_error: String,
    #[serde(default)]
    pub created_at: f64,
}

fn default_mode() -> String {
    "video_audio".to_string()
}
fn default_quality() -> String {
    "best".to_string()
}
fn default_audio_format() -> String {
    "mp3".to_string()
}
fn default_true() -> bool {
    true
}
fn default_queued() -> String {
    "queued".to_string()
}
fn default_waiting() -> String {
    "Waiting in queue…".to_string()
}

impl Job {
    pub fn is_active(&self) -> bool {
        matches!(self.status.as_str(), "queued" | "downloading" | "processing")
    }

    pub fn is_terminal(&self) -> bool {
        matches!(self.status.as_str(), "completed" | "error" | "cancelled")
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct QualityOption {
    pub value: String,
    pub label: String,
    pub detail: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PlaylistEntry {
    pub index: usize,
    pub id: String,
    pub title: String,
    pub url: String,
    pub duration_string: String,
    pub uploader: String,
    pub thumbnail: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct InspectResult {
    pub is_playlist: bool,
    pub has_playlist_param: bool,
    pub title: String,
    pub uploader: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub duration: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub duration_string: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub view_count: Option<u64>,
    pub extractor: String,
    pub webpage_url: String,
    pub thumbnail: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub entry_count: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub entries: Option<Vec<PlaylistEntry>>,
    pub qualities: Vec<QualityOption>,
    pub has_subtitles: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SearchItem {
    pub id: String,
    pub title: String,
    pub url: String,
    pub channel: String,
    pub duration_string: String,
    pub is_live: bool,
    pub view_count_text: String,
    pub thumbnail: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SearchResult {
    pub query: String,
    pub limit: usize,
    pub results: Vec<SearchItem>,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct DownloadItemInput {
    pub url: Option<String>,
    pub title: Option<String>,
    pub thumbnail: Option<String>,
    pub uploader: Option<String>,
    pub duration_string: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct EnqueuePayload {
    pub items: Option<Vec<DownloadItemInput>>,
    pub mode: Option<String>,
    pub quality: Option<String>,
    pub audio_format: Option<String>,
    pub output_dir: Option<String>,
    pub embed_thumbnail: Option<bool>,
    pub embed_metadata: Option<bool>,
    pub download_subtitles: Option<bool>,
    pub clip_start: Option<String>,
    pub clip_end: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct HealthResponse {
    pub app: &'static str,
    pub version: &'static str,
    pub yt_dlp_version: String,
    pub ffmpeg_available: bool,
    pub ffmpeg_path: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct SseEvent {
    pub event: String,
    pub data: serde_json::Value,
}
