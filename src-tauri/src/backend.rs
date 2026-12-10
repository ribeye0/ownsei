use serde_json::{json, Value};
use std::{
    env, fs,
    io::{self, BufRead, BufReader, Write},
    path::{Path, PathBuf},
    process::{ChildStdin, Command, Stdio},
    sync::{
        atomic::{AtomicBool, AtomicU16, Ordering},
        Condvar, Mutex,
    },
    thread,
    time::Duration,
};
use tauri::{AppHandle, Manager};

#[derive(Default)]
pub struct Host {
    pub port: AtomicU16,
    pub closing: AtomicBool,
    pub exiting: AtomicBool,
    input: Mutex<Option<ChildStdin>>,
    finished: (Mutex<bool>, Condvar),
}

impl Host {
    pub fn finish(&self) {
        *self.finished.0.lock().unwrap() = true;
        self.finished.1.notify_all();
    }
    pub fn wait_for_shutdown(&self) {
        let finished = self.finished.0.lock().unwrap();
        let _result =
            self.finished
                .1
                .wait_timeout_while(finished, Duration::from_secs(10), |done| !*done);
    }
    pub fn disconnect(&self) {
        self.input.lock().unwrap().take();
    }
    pub fn send(&self, message: Value) -> io::Result<()> {
        let mut input = self.input.lock().unwrap();
        let pipe = input.as_mut().ok_or(io::ErrorKind::BrokenPipe)?;
        writeln!(pipe, "{message}")?;
        pipe.flush()
    }
}

fn runtime(app: &AppHandle) -> tauri::Result<PathBuf> {
    let packaged = app.path().resource_dir()?.join("runtime");
    if packaged.is_dir() {
        return Ok(packaged);
    }
    if cfg!(debug_assertions) {
        return Ok(Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .to_path_buf());
    }
    Err(io::Error::new(
        io::ErrorKind::NotFound,
        "Packaged Ownsei runtime is missing",
    )
    .into())
}

pub fn supervise(app: &AppHandle, log: &Path) -> Result<(), Box<dyn std::error::Error>> {
    let root = runtime(app)?;
    let packaged = root.join("python").is_dir();
    let python = match (cfg!(windows), packaged) {
        (true, true) => "python/python.exe",
        (true, false) => ".venv/Scripts/python.exe",
        (false, true) => "python/bin/python3.12",
        (false, false) => ".venv/bin/python",
    };
    let mut command = Command::new(root.join(python));
    command
        .args(["-s", "-u", "-m", "onsei.desktop"])
        .current_dir(&root)
        .env("ONSEI_ROOT", &root)
        .env("PYTHONPATH", root.join("src"))
        .env("PYTHONUTF8", "1")
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .env(
            "OWNSEI_RUNTIME_STATE",
            app.path().app_local_data_dir()?.join("runtime-state"),
        )
        .env_remove("OWNSEI_UPDATE_LAUNCHER")
        .env_remove("PYTHONHOME")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(fs::File::create(log)?);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000); // CREATE_NO_WINDOW
    }
    let mut child = command.spawn()?;
    let host = app.state::<Host>();
    {
        let mut input = host.input.lock().unwrap();
        let pipe = child.stdin.take();
        if !host.exiting.load(Ordering::Acquire) {
            *input = pipe;
        }
    }
    let result = (|| -> Result<(), Box<dyn std::error::Error>> {
        for line in BufReader::new(child.stdout.take().unwrap()).lines() {
            let event: Value = serde_json::from_str(&line?)?;
            let window = app.get_webview_window("main").ok_or("Main window closed")?;
            match event["event"].as_str() {
                Some("ready") => {
                    let port = event["port"]
                        .as_u64()
                        .and_then(|p| u16::try_from(p).ok())
                        .ok_or("Invalid port")?;
                    let path = event["path"]
                        .as_str()
                        .filter(|p| p.starts_with("/_desktop/"))
                        .ok_or("Invalid session")?;
                    host.port.store(port, Ordering::Release);
                    window.navigate(format!("http://127.0.0.1:{port}{path}").parse()?)?;
                }
                Some("pick") => {
                    let app = app.clone();
                    thread::spawn(move || {
                        let mut picker = rfd::FileDialog::new();
                        if let Some(initial) = event["initial"].as_str().filter(|v| !v.is_empty()) {
                            let p = Path::new(initial);
                            if let Some(dir) = if p.is_dir() { Some(p) } else { p.parent() } {
                                picker = picker.set_directory(dir);
                            }
                        }
                        let path = match event["kind"].as_str() {
                            Some("directory") => picker.pick_folder(),
                            Some("model") => picker.add_filter("ZIP", &["zip"]).pick_file(),
                            Some("file") => picker
                                .add_filter("Audio", &["wav", "mp3", "flac", "m4a", "ogg", "opus"])
                                .pick_file(),
                            _ => None,
                        };
                        let _ = app
                            .state::<Host>()
                            .send(json!({"action":"picked","id":event["id"],"path":path}));
                    });
                }
                Some("close_status") => {
                    if host.closing.swap(true, Ordering::AcqRel) {
                        continue;
                    }
                    if event["busy"] != true && event["dirty"] != true {
                        app.exit(0);
                    } else {
                        let app = app.clone();
                        thread::spawn(move || {
                            if event["busy"] != true {
                                let message = match event["locale"].as_str() {
                                    Some("zh-Hant") => "有尚未儲存的字幕修改。確定放棄並退出？",
                                    Some("zh-Hans") => "有尚未保存的字幕修改。确定放弃并退出？",
                                    _ => "Discard unsaved subtitle edits and quit?",
                                };
                                if rfd::MessageDialog::new()
                                    .set_title("Ownsei")
                                    .set_description(message)
                                    .set_buttons(rfd::MessageButtons::OkCancel)
                                    .show()
                                    == rfd::MessageDialogResult::Ok
                                {
                                    app.exit(0);
                                }
                                app.state::<Host>().closing.store(false, Ordering::Release);
                                return;
                            }
                            let message = match event["locale"].as_str() {
                                Some("zh-Hant") => "任務仍在進行。選「是」在背景繼續（再次啟動 Ownsei 可返回），選「否」停止任務並退出，或取消返回。",
                                Some("zh-Hans") => "任务仍在进行。选“是”在后台继续（再次启动 Ownsei 可返回），选“否”停止任务并退出，或取消返回。",
                                _ => "Work is in progress. Yes: continue in the background (launch Ownsei again to return). No: stop and quit. Cancel: return to Ownsei."
                            };
                            match rfd::MessageDialog::new()
                                .set_title("Ownsei")
                                .set_description(message)
                                .set_buttons(rfd::MessageButtons::YesNoCancel)
                                .show()
                            {
                                rfd::MessageDialogResult::Yes => {
                                    let _ = window.hide();
                                }
                                rfd::MessageDialogResult::No => app.exit(0),
                                _ => {}
                            }
                            app.state::<Host>().closing.store(false, Ordering::Release);
                        });
                    }
                }
                _ => return Err("Unknown backend message".into()),
            }
        }
        Ok(())
    })();
    host.disconnect();
    let status = child.wait()?;
    host.port.store(0, Ordering::Release);
    result?;
    if !host.exiting.load(Ordering::Acquire) {
        return Err(format!("Backend stopped ({status})").into());
    }
    Ok(())
}
