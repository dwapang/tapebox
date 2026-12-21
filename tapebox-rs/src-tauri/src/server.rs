use crate::manager::DownloadManager;
use crate::models::{EnqueuePayload, SettingsPatch};
use crate::util::{friendly_error, open_file_native, open_in_explorer, strip_windows_verbatim};
use axum::body::Body;
use axum::extract::{DefaultBodyLimit, Path as AxumPath, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::sse::{Event, KeepAlive, Sse};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use futures_util::stream::{self, Stream};
use serde::Deserialize;
use serde_json::json;
use std::convert::Infallible;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use tokio::fs::File;
use tokio::io::{AsyncReadExt, AsyncSeekExt};
use tokio_stream::wrappers::BroadcastStream;
use tokio_stream::StreamExt;

const INDEX_HTML: &str = include_str!("../../ui/index.html");
const STYLES_CSS: &str = include_str!("../../ui/styles.css");
const APP_JS: &str = include_str!("../../ui/app.js");
const FAVICON_SVG: &str = include_str!("../../ui/favicon.svg");

pub type ShutdownCallback = Arc<dyn Fn() + Send + Sync>;

#[derive(Clone)]
pub struct AppState {
    pub manager: Arc<DownloadManager>,
    pub shutdown_cb: ShutdownCallback,
}

pub fn build_router(manager: Arc<DownloadManager>, shutdown_cb: ShutdownCallback) -> Router {
    let state = AppState {
        manager,
        shutdown_cb,
    };

    Router::new()
        .route("/", get(serve_index))
        .route("/styles.css", get(serve_css))
        .route("/app.js", get(serve_js))
        .route("/favicon.svg", get(serve_favicon))
        .route("/api/health", get(api_health))
        .route("/api/settings", get(api_get_settings).post(api_update_settings))
        .route("/api/jobs", get(api_list_jobs))
        .route("/api/media/{id}", get(api_media))
        .route("/api/events", get(api_events))
        .route("/api/pick-folder", post(api_pick_folder))
        .route("/api/open-folder", post(api_open_folder))
        .route("/api/open-file", post(api_open_file))
        .route("/api/inspect", post(api_inspect))
        .route("/api/search", post(api_search))
        .route("/api/download", post(api_download))
        .route("/api/jobs/clear", post(api_clear_jobs))
        .route("/api/jobs/{id}/cancel", post(api_cancel_job))
        .route("/api/jobs/{id}/retry", post(api_retry_job))
        .route("/api/jobs/{id}/remove", post(api_remove_job))
        .route("/api/update-ytdlp", post(api_update_ytdlp))
        .route("/api/shutdown", post(api_shutdown))
        .layer(DefaultBodyLimit::max(2_000_000))
        .with_state(state)
}

fn static_response(content_type: &'static str, body: &'static str) -> Response {
    (
        StatusCode::OK,
        [
            (header::CONTENT_TYPE, HeaderValue::from_static(content_type)),
            (header::CACHE_CONTROL, HeaderValue::from_static("no-cache")),
        ],
        body,
    )
        .into_response()
}

async fn serve_index() -> Response {
    static_response("text/html; charset=utf-8", INDEX_HTML)
}
async fn serve_css() -> Response {
    static_response("text/css; charset=utf-8", STYLES_CSS)
}
async fn serve_js() -> Response {
    static_response("application/javascript; charset=utf-8", APP_JS)
}
async fn serve_favicon() -> Response {
    static_response("image/svg+xml", FAVICON_SVG)
}

fn json_error(status: StatusCode, msg: String, raw: Option<String>) -> Response {
    let body = match raw {
        Some(r) => json!({ "error": msg, "raw_error": r }),
        None => json!({ "error": msg }),
    };
    (status, Json(body)).into_response()
}

async fn api_health(State(state): State<AppState>) -> Response {
    let h = state.manager.health().await;
    (StatusCode::OK, Json(h)).into_response()
}

async fn api_get_settings(State(state): State<AppState>) -> Response {
    (StatusCode::OK, Json(state.manager.get_settings())).into_response()
}

async fn api_update_settings(
    State(state): State<AppState>,
    Json(patch): Json<SettingsPatch>,
) -> Response {
    match state.manager.update_settings(patch).await {
        Ok(updated) => (StatusCode::OK, Json(updated)).into_response(),
        Err(err) => json_error(StatusCode::BAD_REQUEST, err, None),
    }
}

async fn api_list_jobs(State(state): State<AppState>) -> Response {
    (StatusCode::OK, Json(json!({ "jobs": state.manager.list_jobs() }))).into_response()
}

async fn api_pick_folder(State(state): State<AppState>) -> Response {
    let current = state.manager.get_settings().download_dir;
    let initial = if Path::new(&current).is_dir() {
        PathBuf::from(current)
    } else {
        dirs::download_dir().unwrap_or_else(|| PathBuf::from("."))
    };

    let chosen = tokio::task::spawn_blocking(move || {
        rfd::FileDialog::new()
            .set_title("Choose Download Folder")
            .set_directory(initial)
            .pick_folder()
    })
    .await
    .ok()
    .flatten();

    match chosen {
        Some(dir) => {
            let dir_str = strip_windows_verbatim(&dir);
            let patch = SettingsPatch {
                download_dir: Some(dir_str),
                ..Default::default()
            };
            match state.manager.update_settings(patch).await {
                Ok(updated) => (
                    StatusCode::OK,
                    Json(json!({ "path": updated.download_dir, "cancelled": false })),
                )
                    .into_response(),
                Err(e) => json_error(StatusCode::BAD_REQUEST, e, None),
            }
        }
        None => (StatusCode::OK, Json(json!({ "cancelled": true }))).into_response(),
    }
}

#[derive(Deserialize, Default)]
struct OpenFolderBody {
    path: Option<String>,
}

async fn api_open_folder(
    State(state): State<AppState>,
    body: Option<Json<OpenFolderBody>>,
) -> Response {
    let settings = state.manager.get_settings();
    let target_str = body
        .and_then(|b| b.0.path)
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| settings.download_dir.clone());

    let normalize = |p: &Path| -> PathBuf {
        std::fs::canonicalize(p)
            .map(|c| PathBuf::from(strip_windows_verbatim(&c)))
            .unwrap_or_else(|_| p.to_path_buf())
    };

    let allowed_root = normalize(Path::new(&settings.download_dir));
    let mut resolved = normalize(Path::new(&target_str));
    let jobs = state.manager.list_jobs();
    let known_paths: Vec<PathBuf> = jobs
        .iter()
        .filter(|j| !j.filepath.is_empty())
        .map(|j| normalize(Path::new(&j.filepath)))
        .collect();
    let known_dirs: Vec<PathBuf> = jobs
        .iter()
        .filter(|j| !j.output_dir.is_empty())
        .map(|j| normalize(Path::new(&j.output_dir)))
        .collect();

    let is_allowed = resolved == allowed_root
        || resolved.starts_with(&allowed_root)
        || known_paths.iter().any(|p| p == &resolved)
        || known_dirs.iter().any(|d| d == &resolved);

    if !is_allowed {
        return json_error(
            StatusCode::FORBIDDEN,
            "Path is outside allowed folders.".to_string(),
            None,
        );
    }

    if !resolved.exists() {
        let parent_ok = resolved.parent().is_some_and(|parent| {
            parent.exists()
                && (parent == allowed_root
                    || parent.starts_with(&allowed_root)
                    || known_dirs.iter().any(|d| d == parent))
        });
        if parent_ok {
            resolved = resolved.parent().unwrap().to_path_buf();
        } else {
            resolved = allowed_root.clone();
            let _ = std::fs::create_dir_all(&resolved);
        }
    }

    match open_in_explorer(&resolved) {
        Ok(()) => (StatusCode::OK, Json(json!({ "ok": true }))).into_response(),
        Err(e) => json_error(StatusCode::INTERNAL_SERVER_ERROR, e, None),
    }
}

#[derive(Deserialize, Default)]
struct OpenFileBody {
    job_id: Option<String>,
}

async fn api_open_file(
    State(state): State<AppState>,
    Json(body): Json<OpenFileBody>,
) -> Response {
    let job_id = body.job_id.unwrap_or_default();
    let Some(job) = state.manager.get_job(&job_id) else {
        return json_error(StatusCode::NOT_FOUND, "Downloaded file not found.".to_string(), None);
    };
    if job.filepath.is_empty() {
        return json_error(StatusCode::NOT_FOUND, "Downloaded file not found.".to_string(), None);
    }
    match open_file_native(Path::new(&job.filepath)) {
        Ok(()) => (StatusCode::OK, Json(json!({ "ok": true }))).into_response(),
        Err(e) => json_error(StatusCode::NOT_FOUND, e, None),
    }
}

#[derive(Deserialize, Default)]
struct InspectBody {
    url: Option<String>,
    include_playlist: Option<bool>,
}

async fn api_inspect(
    State(state): State<AppState>,
    Json(body): Json<InspectBody>,
) -> Response {
    let url = body.url.unwrap_or_default();
    let include_playlist = body.include_playlist.unwrap_or(false);
    match state.manager.inspect_url(&url, include_playlist).await {
        Ok(res) => (StatusCode::OK, Json(res)).into_response(),
        Err(raw) => json_error(StatusCode::BAD_REQUEST, friendly_error(&raw), Some(raw)),
    }
}

#[derive(Deserialize, Default)]
struct SearchBody {
    query: Option<String>,
    limit: Option<usize>,
}

async fn api_search(
    State(state): State<AppState>,
    Json(body): Json<SearchBody>,
) -> Response {
    let query = body.query.unwrap_or_default();
    let limit = body.limit.unwrap_or(12);
    match state.manager.search_youtube(&query, limit).await {
        Ok(res) => (StatusCode::OK, Json(res)).into_response(),
        Err(raw) => json_error(StatusCode::BAD_REQUEST, friendly_error(&raw), Some(raw)),
    }
}

async fn api_download(
    State(state): State<AppState>,
    Json(payload): Json<EnqueuePayload>,
) -> Response {
    match state.manager.enqueue_downloads(payload).await {
        Ok(jobs) => (StatusCode::OK, Json(json!({ "jobs": jobs }))).into_response(),
        Err(err) => json_error(StatusCode::BAD_REQUEST, err, None),
    }
}

async fn api_clear_jobs(State(state): State<AppState>) -> Response {
    let count = state.manager.clear_finished().await;
    (StatusCode::OK, Json(json!({ "cleared": count }))).into_response()
}

async fn api_cancel_job(
    State(state): State<AppState>,
    AxumPath(id): AxumPath<String>,
) -> Response {
    match state.manager.cancel_job(&id).await {
        Some(job) => (StatusCode::OK, Json(json!({ "job": job }))).into_response(),
        None => json_error(StatusCode::NOT_FOUND, "Job not found.".to_string(), None),
    }
}

async fn api_retry_job(
    State(state): State<AppState>,
    AxumPath(id): AxumPath<String>,
) -> Response {
    match state.manager.retry_job(&id).await {
        Some(job) => (StatusCode::OK, Json(json!({ "job": job }))).into_response(),
        None => json_error(StatusCode::NOT_FOUND, "Job cannot be retried.".to_string(), None),
    }
}

async fn api_remove_job(
    State(state): State<AppState>,
    AxumPath(id): AxumPath<String>,
) -> Response {
    let ok = state.manager.remove_job(&id).await;
    let status = if ok { StatusCode::OK } else { StatusCode::BAD_REQUEST };
    (status, Json(json!({ "ok": ok }))).into_response()
}

async fn api_update_ytdlp(State(state): State<AppState>) -> Response {
    match state.manager.update_ytdlp().await {
        Ok(msg) => (StatusCode::OK, Json(json!({ "ok": true, "message": msg }))).into_response(),
        Err(err) => json_error(StatusCode::INTERNAL_SERVER_ERROR, err, None),
    }
}

#[derive(Deserialize, Default)]
struct ShutdownBody {
    force: Option<bool>,
}

async fn api_shutdown(
    State(state): State<AppState>,
    body: Option<Json<ShutdownBody>>,
) -> Response {
    let force = body.and_then(|b| b.0.force).unwrap_or(false);
    let active = state.manager.active_count();
    if active > 0 && !force {
        return (
            StatusCode::CONFLICT,
            Json(json!({
                "error": format!("{active} download(s) are still running."),
                "active_count": active
            })),
        )
            .into_response();
    }

    let manager = Arc::clone(&state.manager);
    let shutdown_cb = Arc::clone(&state.shutdown_cb);
    tokio::spawn(async move {
        tokio::time::sleep(std::time::Duration::from_millis(150)).await;
        manager.shutdown_all();
        shutdown_cb();
    });

    (StatusCode::OK, Json(json!({ "ok": true }))).into_response()
}

async fn api_events(
    State(state): State<AppState>,
) -> Sse<impl Stream<Item = Result<Event, Infallible>>> {
    let rx = state.manager.subscribe();
    let stream = BroadcastStream::new(rx).take_while(|res| res.is_ok()).filter_map(|res| {
        let ev = res.ok()?;
        let data = serde_json::to_string(&ev).ok()?;
        Some(Ok(Event::default().data(data)))
    });
    Sse::new(stream).keep_alive(KeepAlive::new().interval(std::time::Duration::from_secs(15)).text("ping"))
}

fn mime_for_media(path: &Path) -> &'static str {
    match path
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
        .as_deref()
    {
        Some("mp4") => "video/mp4",
        Some("webm") => "video/webm",
        Some("mp3") => "audio/mpeg",
        Some("m4a") => "audio/mp4",
        Some("flac") => "audio/flac",
        Some("wav") => "audio/wav",
        Some("ogg") | Some("opus") => "audio/ogg",
        _ => "application/octet-stream",
    }
}

pub fn parse_byte_range(header_val: &str, file_size: u64) -> Result<Option<(u64, u64)>, ()> {
    let Some(spec) = header_val.trim().strip_prefix("bytes=") else {
        return Ok(None);
    };
    let spec = spec.split(',').next().unwrap_or("").trim();
    let Some((start_s, end_s)) = spec.split_once('-') else {
        return Ok(None);
    };
    if start_s.is_empty() && end_s.is_empty() {
        return Ok(None);
    }
    if file_size == 0 {
        return Err(());
    }
    if start_s.is_empty() {
        let suffix_len = end_s.parse::<u64>().map_err(|_| ())?;
        if suffix_len == 0 {
            return Err(());
        }
        let start = file_size.saturating_sub(suffix_len);
        return Ok(Some((start, file_size - 1)));
    }
    let start = start_s.parse::<u64>().map_err(|_| ())?;
    let end = if end_s.is_empty() {
        file_size - 1
    } else {
        end_s.parse::<u64>().map_err(|_| ())?.min(file_size - 1)
    };
    if start > end || start >= file_size {
        return Err(());
    }
    Ok(Some((start, end)))
}

async fn api_media(
    State(state): State<AppState>,
    AxumPath(id): AxumPath<String>,
    headers: HeaderMap,
) -> Response {
    if !id.chars().all(|c| c.is_ascii_hexdigit()) {
        return (StatusCode::NOT_FOUND, "Media file not found").into_response();
    }
    let Some(job) = state.manager.get_job(&id) else {
        return (StatusCode::NOT_FOUND, "Media file not found").into_response();
    };
    if job.filepath.is_empty() {
        return (StatusCode::NOT_FOUND, "Media file not found").into_response();
    }
    let fp = PathBuf::from(&job.filepath);
    let Ok(meta) = tokio::fs::metadata(&fp).await else {
        return (StatusCode::NOT_FOUND, "Media file not found").into_response();
    };
    if !meta.is_file() {
        return (StatusCode::NOT_FOUND, "Media file not found").into_response();
    }
    let file_size = meta.len();
    let mime = mime_for_media(&fp);

    let range_hdr = headers
        .get(header::RANGE)
        .and_then(|v| v.to_str().ok());

    let (status, start, end) = match range_hdr {
        Some(raw) => match parse_byte_range(raw, file_size) {
            Ok(Some((s, e))) => (StatusCode::PARTIAL_CONTENT, s, e),
            Ok(None) => (StatusCode::OK, 0, file_size.saturating_sub(1)),
            Err(()) => {
                return Response::builder()
                    .status(StatusCode::RANGE_NOT_SATISFIABLE)
                    .header(header::CONTENT_RANGE, format!("bytes */{file_size}"))
                    .body(Body::empty())
                    .unwrap();
            }
        },
        None => (StatusCode::OK, 0, file_size.saturating_sub(1)),
    };

    let length = if file_size == 0 { 0 } else { end - start + 1 };
    let Ok(mut file) = File::open(&fp).await else {
        return (StatusCode::NOT_FOUND, "Media file not found").into_response();
    };
    if start > 0 && file.seek(std::io::SeekFrom::Start(start)).await.is_err() {
        return (StatusCode::INTERNAL_SERVER_ERROR, "Failed seeking file").into_response();
    }

    let body_stream = stream::unfold((file, length), |(mut fh, remaining)| async move {
        if remaining == 0 {
            return None;
        }
        let chunk_len = remaining.min(65536) as usize;
        let mut buf = vec![0u8; chunk_len];
        match fh.read(&mut buf).await {
            Ok(0) => None,
            Ok(n) => {
                buf.truncate(n);
                Some((Ok::<_, std::io::Error>(buf), (fh, remaining - n as u64)))
            }
            Err(e) => Some((Err(e), (fh, 0))),
        }
    });

    let mut builder = Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, mime)
        .header(header::ACCEPT_RANGES, "bytes")
        .header(header::CONTENT_LENGTH, length.to_string());
    if status == StatusCode::PARTIAL_CONTENT {
        builder = builder.header(
            header::CONTENT_RANGE,
            format!("bytes {start}-{end}/{file_size}"),
        );
    }
    builder.body(Body::from_stream(body_stream)).unwrap()
}
