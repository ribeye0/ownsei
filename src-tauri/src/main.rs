#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod backend;
use backend::Host;
use std::{fs, sync::atomic::Ordering, thread};
use tauri::{DragDropEvent, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder, WindowEvent};

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.show();
                let _ = w.unminimize();
                let _ = w.set_focus();
            }
        }))
        .manage(Host::default())
        .setup(|app| {
            let handle = app.handle().clone();
            let w = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("Ownsei").inner_size(1280.0, 840.0).min_inner_size(680.0, 480.0)
                .initialization_script("window.ownseiDesktop = true")
                .on_navigation(move |url| {
                    let port = handle.state::<Host>().port.load(Ordering::Acquire);
                    (url.host_str() == Some("localhost") && url.scheme() == "tauri")
                        || (url.host_str() == Some("tauri.localhost") && matches!(url.scheme(),"http"|"https"))
                        || (port != 0 && url.scheme() == "http" && url.host_str() == Some("127.0.0.1") && url.port() == Some(port))
                })
                .on_new_window(|url, _| {
                    if url.scheme() == "https" && matches!(url.host_str(),Some("github.com"|"huggingface.co")) {
                        let _ = open::that_detached(url.as_str());
                    }
                    tauri::webview::NewWindowResponse::Deny
                })
                .build()?;
            let handle = app.handle().clone();
            w.on_window_event(move |event| {
                let host = handle.state::<Host>();
                if let Some(w) = handle.get_webview_window("main") {
                    match event {
                        WindowEvent::CloseRequested { api, .. } if host.port.load(Ordering::Acquire) != 0 => {
                            api.prevent_close();
                            if !host.closing.load(Ordering::Acquire) {
                                if host.send(serde_json::json!({"action":"close"})).is_err() { handle.exit(0); }
                            }
                        }
                        WindowEvent::DragDrop(DragDropEvent::Drop { paths, .. }) => {
                            if let Ok(value) = serde_json::to_string(paths) {
                                let _ = w.eval(format!("window.dispatchEvent(new CustomEvent('ownsei-drop',{{detail:{value}}}))"));
                            }
                        }
                        _ => {}
                    }
                }
            });
            let app = app.handle().clone();
            let dir = app.path().app_log_dir()?;
            fs::create_dir_all(&dir)?;
            let log = dir.join("backend.log");
            thread::spawn(move || {
                let result = backend::supervise(&app, &log);
                app.state::<Host>().finish();
                if let Err(error) = result {
                    if !app.state::<Host>().exiting.load(Ordering::Acquire) {
                        let detail = fs::read_to_string(&log).unwrap_or_default();
                        let last = detail.lines().last().unwrap_or("");
                        let message = format!("{error}\n{last}\n\n{}", log.display());
                        rfd::MessageDialog::new().set_title("Ownsei").set_description(message)
                            .set_level(rfd::MessageLevel::Error).show();
                        app.exit(1);
                    }
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!()).expect("Ownsei desktop startup failed");
    app.run(|app, event| {
        if let RunEvent::Exit = event {
            let host = app.state::<Host>();
            host.exiting.store(true, Ordering::Release);
            host.disconnect(); // EOF requests graceful Uvicorn shutdown, even if the window was killed.
            host.wait_for_shutdown();
        }
    });
}
