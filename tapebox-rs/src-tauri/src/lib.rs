pub mod manager;
pub mod models;
pub mod server;
pub mod util;

use crate::manager::DownloadManager;
use crate::models::APP_NAME;
use crate::server::{build_router, ShutdownCallback};
use std::sync::{Arc, OnceLock};
use tauri::{Manager, WebviewUrl, WebviewWindowBuilder};
use tokio::net::TcpListener;

struct AppRuntime {
    manager: Arc<DownloadManager>,
}

pub fn run() {
    // Allow running the embedded HTTP server headless for automated testing.
    if let Some(port_arg) = std::env::args().find(|a| a.starts_with("--headless-port=")) {
        let port: u16 = port_arg
            .split_once('=')
            .and_then(|(_, v)| v.parse().ok())
            .unwrap_or(8765);
        let rt = tokio::runtime::Runtime::new().expect("tokio runtime");
        rt.block_on(async move {
            let manager = DownloadManager::new();
            let (tx, rx) = tokio::sync::oneshot::channel::<()>();
            let tx_cell = Arc::new(std::sync::Mutex::new(Some(tx)));
            let cb: ShutdownCallback = Arc::new(move || {
                if let Some(sender) = tx_cell.lock().unwrap().take() {
                    let _ = sender.send(());
                }
            });
            let router = build_router(Arc::clone(&manager), cb);
            let listener = TcpListener::bind(("127.0.0.1", port))
                .await
                .expect("bind headless port");
            let bound = listener.local_addr().unwrap();
            println!("{APP_NAME} running at http://{bound}");
            axum::serve(listener, router)
                .with_graceful_shutdown(async {
                    let _ = rx.await;
                })
                .await
                .expect("axum serve");
            manager.shutdown_all();
        });
        return;
    }

    let manager_cell: Arc<OnceLock<Arc<DownloadManager>>> = Arc::new(OnceLock::new());
    let manager_for_setup = Arc::clone(&manager_cell);

    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(win) = app.get_webview_window("main") {
                let _ = win.unminimize();
                let _ = win.show();
                let _ = win.set_focus();
            }
        }))
        .setup(move |app| {
            let app_handle = app.handle().clone();
            let rt = tokio::runtime::Runtime::new()
                .map_err(|e| format!("Failed to start async runtime: {e}"))?;

            let (url_tx, url_rx) = std::sync::mpsc::channel::<Result<String, String>>();
            let mgr_out = Arc::clone(&manager_for_setup);

            std::thread::Builder::new()
                .name("tapebox-server".to_string())
                .spawn(move || {
                    rt.block_on(async move {
                        let manager = DownloadManager::new();
                        let _ = mgr_out.set(Arc::clone(&manager));

                        let listener = match TcpListener::bind(("127.0.0.1", 0)).await {
                            Ok(l) => l,
                            Err(e) => {
                                let _ = url_tx.send(Err(format!("Failed to bind local port: {e}")));
                                return;
                            }
                        };
                        let port = match listener.local_addr() {
                            Ok(a) => a.port(),
                            Err(e) => {
                                let _ = url_tx.send(Err(format!("Failed to read local port: {e}")));
                                return;
                            }
                        };

                        let exit_handle = app_handle.clone();
                        let shutdown_cb: ShutdownCallback = Arc::new(move || {
                            exit_handle.exit(0);
                        });
                        let router = build_router(Arc::clone(&manager), shutdown_cb);
                        let _ = url_tx.send(Ok(format!("http://127.0.0.1:{port}")));
                        let _ = axum::serve(listener, router).await;
                        manager.shutdown_all();
                    });
                })
                .map_err(|e| format!("Failed to spawn server thread: {e}"))?;

            let url = url_rx
                .recv()
                .map_err(|_| "Local server thread terminated unexpectedly.".to_string())??;

            if let Some(mgr) = manager_for_setup.get() {
                app.manage(AppRuntime {
                    manager: Arc::clone(mgr),
                });
            }

            let parsed_url: url::Url = url
                .parse()
                .map_err(|e| format!("Invalid local server URL: {e}"))?;

            WebviewWindowBuilder::new(app, "main", WebviewUrl::External(parsed_url))
                .title(APP_NAME)
                .inner_size(1240.0, 820.0)
                .min_inner_size(760.0, 560.0)
                .center()
                .build()
                .map_err(|e| format!("Failed to create main window: {e}"))?;

            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { .. } = event {
                if let Some(runtime) = window.try_state::<AppRuntime>() {
                    runtime.manager.shutdown_all();
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running Tapebox");
}

#[cfg(test)]
mod tests {
    use crate::server::parse_byte_range;
    use crate::util::{
        atomic_write_json, clean_title, format_bytes, format_duration, format_views,
        parse_ffmpeg_out_time, parse_ffmpeg_speed, parse_timecode, sanitize_subtitles_lang,
    };

    #[test]
    fn test_format_helpers() {
        assert_eq!(format_duration(None), "");
        assert_eq!(format_duration(Some(f64::INFINITY)), "");
        assert_eq!(format_duration(Some(f64::NAN)), "");
        assert_eq!(format_duration(Some(-5.0)), "0:00");
        assert_eq!(format_duration(Some(3661.0)), "1:01:01");
        assert_eq!(format_bytes(Some(f64::INFINITY)), "");
        assert_eq!(format_bytes(Some(-1.0)), "");
        assert_eq!(format_bytes(Some(1536.0)), "1.5 KB");
        assert_eq!(format_views(Some(2_500_000.0)), "2.5M views");
        assert_eq!(clean_title(Some("\u{2800}  "), "Untitled"), "Untitled");
        assert_eq!(sanitize_subtitles_lang("en, ja; rm -rf"), "en,jarm-rf");
    }

    #[test]
    fn test_parse_timecode() {
        assert_eq!(parse_timecode(Some("")).unwrap(), None);
        assert_eq!(parse_timecode(Some("90:00")).unwrap(), Some(5400.0));
        assert_eq!(parse_timecode(Some("2:10:00")).unwrap(), Some(7800.0));
        assert_eq!(parse_timecode(Some("12.5")).unwrap(), Some(12.5));
        for bad in ["inf:00", "nan:00", "1:75", "1:90:00", "1:00:60", "-1:00", "1:2:3:4"] {
            assert!(parse_timecode(Some(bad)).is_err(), "expected err for {bad}");
        }
    }

    #[test]
    fn test_ffmpeg_parsers() {
        assert_eq!(parse_ffmpeg_out_time("00:01:30.500000"), Some(90.5));
        assert_eq!(parse_ffmpeg_out_time("N/A"), None);
        assert_eq!(parse_ffmpeg_speed("3.95x"), Some(3.95));
        assert_eq!(parse_ffmpeg_speed("N/A"), None);
    }

    #[test]
    fn test_byte_ranges() {
        assert_eq!(parse_byte_range("bytes=-5", 18), Ok(Some((13, 17))));
        assert_eq!(parse_byte_range("bytes=0-3", 18), Ok(Some((0, 3))));
        assert_eq!(parse_byte_range("bytes=10-", 18), Ok(Some((10, 17))));
        assert_eq!(parse_byte_range("bytes=-0", 18), Err(()));
        assert_eq!(parse_byte_range("bytes=99-", 18), Err(()));
        assert_eq!(parse_byte_range("bytes=-", 18), Ok(None));
    }

    #[test]
    fn test_atomic_write() {
        let dir = std::env::temp_dir().join(format!("tapebox-test-{}", uuid::Uuid::new_v4()));
        let file = dir.join("settings.json");
        atomic_write_json(&file, &serde_json::json!({ "ok": true })).unwrap();
        let text = std::fs::read_to_string(&file).unwrap();
        assert!(text.contains("\"ok\": true"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_prefer_h264_default_and_selectors() {
        assert!(crate::models::Settings::default().prefer_h264);
        assert!(
            crate::manager::video_format_selector("video_audio", "best", true)
                .starts_with("bv*[vcodec^=avc1]+ba[ext=m4a]/")
        );
        assert!(
            crate::manager::video_format_selector("video_audio", "1080", true)
                .starts_with("bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/")
        );
        assert!(
            !crate::manager::video_format_selector("video_audio", "2160", true)
                .contains("avc1")
        );
        assert!(
            crate::manager::video_format_selector("video_only", "best", true)
                .starts_with("bv*[vcodec^=avc1]/")
        );
        assert!(
            crate::manager::video_format_selector("video_only", "1080", true)
                .starts_with("bv*[height<=1080][vcodec^=avc1]/")
        );
        assert_eq!(
            crate::manager::video_format_selector("video_only", "best", false),
            "bv*"
        );
        assert!(
            !crate::manager::video_format_selector("video_only", "2160", true)
                .contains("avc1")
        );
    }
}
