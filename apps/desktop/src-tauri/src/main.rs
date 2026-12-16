#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::Serialize;
use std::{
    io::{Read, Write},
    net::TcpStream,
    path::PathBuf,
    process::{Child, Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
    thread,
    time::Duration,
};
use tauri::{
    image::Image,
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    utils::config::AppDirectoriesOverride,
    AppHandle, Emitter, Manager, State, WindowEvent, Wry,
};
use tauri_plugin_autostart::MacosLauncher;

struct Backend {
    port: u16,
    token: String,
    child: Child,
}

impl Backend {
    /// Closing stdin asks the service to finish its work and exit; killing it is the fallback.
    fn stop(&mut self) {
        drop(self.child.stdin.take());
        // Long enough to close a recording safely and collect its last words.
        for _ in 0..400 {
            if matches!(self.child.try_wait(), Ok(Some(_))) {
                return;
            }
            thread::sleep(Duration::from_millis(50));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[derive(Default)]
struct BackendState(Mutex<Option<Backend>>);

struct CloseToTray(AtomicBool);

/// What the interface says would be interrupted or lost by quitting.
#[derive(Default)]
struct Unfinished {
    recording: AtomicBool,
    edits: AtomicBool,
}

impl Unfinished {
    fn any(&self) -> bool {
        self.recording.load(Ordering::Relaxed) || self.edits.load(Ordering::Relaxed)
    }
}

struct TrayItems {
    stop: MenuItem<Wry>,
}

const TRAY: &str = "main";
/// Passed when Windows starts Trivim at sign-in.
const MINIMIZED: &str = "--minimized";

#[derive(Serialize)]
struct BackendConnection {
    port: u16,
    token: String,
}

fn app_data_dir(app: &AppHandle) -> Result<PathBuf, Box<dyn std::error::Error>> {
    if cfg!(debug_assertions) {
        if let Some(path) = std::env::var_os("TRIVIM_DATA_DIR") {
            return Ok(PathBuf::from(path));
        }
        Ok(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../work/runtime"))
    } else {
        // Not %LOCALAPPDATA%\Trivim: the installer puts the program there, and uninstalling must not touch recordings.
        Ok(app.path().app_local_data_dir()?)
    }
}

/// Returns the running local service, starting it when it is missing or has stopped.
/// Runs off the main thread because startup can take several seconds.
#[tauri::command(async)]
fn connect_backend(app: AppHandle, state: State<'_, BackendState>) -> Result<BackendConnection, String> {
    let mut slot = state.0.lock().map_err(|_| "The local service is in an unknown state.")?;
    let running = matches!(slot.as_mut().map(|backend| backend.child.try_wait()), Some(Ok(None)));
    if !running {
        *slot = Some(launch_backend(&app).map_err(|error| {
            eprintln!("Trivim backend launch failed: {error}");
            "The local service could not start.".to_string()
        })?);
    }
    let backend = slot.as_ref().ok_or("The local service is not running.")?;
    Ok(BackendConnection {
        port: backend.port,
        token: backend.token.clone(),
    })
}

#[tauri::command]
fn set_close_to_tray(enabled: bool, state: State<'_, CloseToTray>) {
    state.0.store(enabled, Ordering::Relaxed);
}

/// Keeps the tray honest while a recording runs, including when the window is hidden.
#[tauri::command]
fn set_recording(app: AppHandle, active: bool) -> tauri::Result<()> {
    app.state::<Unfinished>().recording.store(active, Ordering::Relaxed);
    app.state::<TrayItems>().stop.set_enabled(active)?;
    if let Some(tray) = app.tray_by_id(TRAY) {
        tray.set_tooltip(Some(if active { "Trivim is recording" } else { "Trivim" }))?;
        tray.set_icon(Some(tray_icon(&app, active)))?;
    }
    Ok(())
}

#[tauri::command]
fn set_unsaved_edits(app: AppHandle, unsaved: bool) {
    app.state::<Unfinished>().edits.store(unsaved, Ordering::Relaxed);
}

#[tauri::command]
fn quit(app: AppHandle) {
    app.exit(0);
}

/// The app icon, with a red dot while recording.
fn tray_icon(app: &AppHandle, recording: bool) -> Image<'static> {
    let icon = app.default_window_icon().expect("default app icon");
    let (width, height) = (icon.width(), icon.height());
    let mut pixels = icon.rgba().to_vec();
    if recording {
        let radius = width as f32 * 0.27;
        let (centre_x, centre_y) = (width as f32 - radius, height as f32 - radius);
        for y in 0..height {
            for x in 0..width {
                let distance = ((x as f32 + 0.5 - centre_x).powi(2) + (y as f32 + 0.5 - centre_y).powi(2)).sqrt();
                if distance <= radius {
                    let at = ((y * width + x) * 4) as usize;
                    pixels[at..at + 4].copy_from_slice(&[0xE5, 0x2B, 0x1D, 0xFF]);
                }
            }
        }
    }
    Image::new_owned(pixels, width, height)
}

fn show_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let show = MenuItem::with_id(app, "show", "Show Trivim", true, None::<&str>)?;
    let stop = MenuItem::with_id(app, "stop", "Stop recording", false, None::<&str>)?;
    let exit = MenuItem::with_id(app, "exit", "Exit", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show, &stop, &exit])?;
    app.manage(TrayItems { stop });
    TrayIconBuilder::with_id(TRAY)
        .menu(&menu)
        .show_menu_on_left_click(false)
        .tooltip("Trivim")
        .icon(tray_icon(app, false))
        .on_menu_event(|app, event| match event.id().as_ref() {
            "show" => show_window(app),
            "stop" => {
                let _ = app.emit("stop-requested", ());
            }
            "exit" => {
                if app.state::<Unfinished>().any() {
                    show_window(app);
                    let _ = app.emit("quit-requested", ());
                } else {
                    app.exit(0);
                }
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_window(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(())
}

fn backend_command(app: &AppHandle) -> Result<(Command, PathBuf), Box<dyn std::error::Error>> {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let development_python = manifest.join("../../../services/backend/.venv/Scripts/python.exe");
    if cfg!(debug_assertions) && development_python.exists() {
        let backend_dir = manifest.join("../../../services/backend");
        let mut command = Command::new(development_python);
        command.args(["-m", "app.main"]);
        return Ok((command, backend_dir));
    }
    let executable = app.path().resource_dir()?.join("backend/trivim-backend.exe");
    if !executable.exists() {
        return Err(format!("Packaged backend sidecar is missing: {}", executable.display()).into());
    }
    Ok((Command::new(executable), app_data_dir(app)?))
}

fn launch_backend(app: &AppHandle) -> Result<Backend, Box<dyn std::error::Error>> {
    use std::net::TcpListener;
    let listener = TcpListener::bind(("127.0.0.1", 0))?;
    let port = listener.local_addr()?.port();
    drop(listener);
    let token = uuid::Uuid::new_v4().to_string().replace('-', "");
    let data_dir = app_data_dir(app)?;
    std::fs::create_dir_all(&data_dir)?;
    let (mut command, working_dir) = backend_command(app)?;
    command
        .current_dir(working_dir)
        .env("TRIVIM_PORT", port.to_string())
        .env("TRIVIM_SESSION_TOKEN", &token)
        .env("TRIVIM_DATA_DIR", data_dir)
        .env("TRIVIM_DEV", if cfg!(debug_assertions) { "1" } else { "0" })
        .env("TRIVIM_EXIT_WITH_PARENT", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    let ffprobe = if cfg!(debug_assertions) {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../packaging/ffmpeg/bin/ffprobe.exe")
    } else {
        app.path().resource_dir()?.join("ffmpeg/bin/ffprobe.exe")
    };
    if ffprobe.is_file() {
        command.env("TRIVIM_FFPROBE_PATH", ffprobe);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    let mut child = command.spawn()?;
    let deadline = std::time::Instant::now() + Duration::from_secs(40);
    let mut ready = false;
    while std::time::Instant::now() < deadline {
        if let Ok(mut stream) = TcpStream::connect(("127.0.0.1", port)) {
            stream.set_read_timeout(Some(Duration::from_millis(500)))?;
            let request = format!(
                "GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Trivim-Token: {token}\r\nConnection: close\r\n\r\n"
            );
            if stream.write_all(request.as_bytes()).is_ok() {
                let mut response = String::new();
                if stream.read_to_string(&mut response).is_ok() && response.starts_with("HTTP/1.1 200") {
                    ready = true;
                    break;
                }
            }
        }
        if let Some(exit) = child.try_wait()? {
            return Err(format!("Backend exited during startup with status {exit}").into());
        }
        thread::sleep(Duration::from_millis(150));
    }
    if !ready {
        let _ = child.kill();
        return Err("Backend did not become ready before the startup deadline".into());
    }
    Ok(Backend { port, token, child })
}

fn main() {
    let mut context = tauri::generate_context!();
    if cfg!(debug_assertions) {
        context.config_mut().app.app_directories_override = Some(AppDirectoriesOverride::Root(
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../work/tauri-appdata"),
        ));
    }
    let app = tauri::Builder::default()
        // Must come first: a second launch hands over to the running window and exits.
        .plugin(tauri_plugin_single_instance::init(|app, _, _| show_window(app)))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, Some(vec![MINIMIZED])))
        .invoke_handler(tauri::generate_handler![connect_backend, set_close_to_tray, set_recording, set_unsaved_edits, quit])
        .manage(BackendState::default())
        .manage(CloseToTray(AtomicBool::new(true)))
        .manage(Unfinished::default())
        .setup(|app| {
            build_tray(app.handle())?;
            if let Some(window) = app.get_webview_window("main") {
                if !std::env::args().any(|argument| argument == MINIMIZED) {
                    window.show()?;
                }
                let handle = app.handle().clone();
                window.on_window_event(move |event| {
                    if let WindowEvent::CloseRequested { api, .. } = event {
                        if handle.state::<CloseToTray>().0.load(Ordering::Relaxed) {
                            api.prevent_close();
                            if let Some(window) = handle.get_webview_window("main") {
                                let _ = window.hide();
                            }
                        } else if handle.state::<Unfinished>().any() {
                            // The interface asks what to do with it first.
                            api.prevent_close();
                            let _ = handle.emit("quit-requested", ());
                        }
                    }
                });
            }
            Ok(())
        })
        .build(context)
        .expect("failed to build Trivim desktop shell");

    app.run(|app, event| {
        if matches!(event, tauri::RunEvent::Exit) {
            if let Some(state) = app.try_state::<BackendState>() {
                if let Ok(mut slot) = state.0.lock() {
                    if let Some(backend) = slot.as_mut() {
                        backend.stop();
                    }
                }
            }
        }
    });
}
