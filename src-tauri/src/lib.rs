//! Tauri 2 外壳：启动打包好的 Python sidecar（miband-core.exe），
//! 等本地 HTTP/SSE 服务就绪后，用 WebView2 原生窗口加载现有网页界面。

use std::collections::hash_map::RandomState;
use std::fs::{self, OpenOptions};
use std::hash::{BuildHasher, Hasher};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::os::windows::process::CommandExt;
use std::os::windows::io::AsRawHandle;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{Manager, WebviewUrl, WebviewWindowBuilder, WindowEvent};
use windows_sys::Win32::Foundation::{CloseHandle, GetLastError, ERROR_ALREADY_EXISTS};
use windows_sys::Win32::Graphics::Dwm::{
    DwmSetWindowAttribute, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND,
};
use windows_sys::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
    SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
};
use windows_sys::Win32::System::Threading::CreateMutexW;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

struct SidecarState {
    child: Mutex<Option<Child>>,
    job: Mutex<Option<isize>>,
}

impl SidecarState {
    fn new(child: Child, job: Option<isize>) -> Self {
        Self {
            child: Mutex::new(Some(child)),
            job: Mutex::new(job),
        }
    }

    fn kill(&self) {
        let job = self.job.lock().ok().and_then(|mut g| g.take());
        if let Ok(mut guard) = self.child.lock() {
            if let Some(mut child) = guard.take() {
                let pid = child.id();
                let _ = child.kill();
                let _ = child.wait();
                if job.is_none() {
                    // 兜底：没有 Job Object 时用 taskkill 结束 PyInstaller bootloader 的子进程
                    let _ = Command::new("taskkill")
                        .args(["/PID", &pid.to_string(), "/T", "/F"])
                        .creation_flags(CREATE_NO_WINDOW)
                        .stdin(Stdio::null())
                        .stdout(Stdio::null())
                        .stderr(Stdio::null())
                        .status();
                }
            }
        }
        // KILL_ON_JOB_CLOSE：关闭 Job 句柄会结束 sidecar 及其所有子进程（含 onefile 解压出的 Python 进程）
        if let Some(handle) = job {
            unsafe {
                CloseHandle(handle as _);
            }
        }
    }
}

impl Drop for SidecarState {
    fn drop(&mut self) {
        self.kill();
    }
}

fn data_dir() -> PathBuf {
    if let Ok(p) = std::env::var("MIBAND_DATA_DIR") {
        if !p.trim().is_empty() {
            return PathBuf::from(p);
        }
    }
    if let Ok(local) = std::env::var("LOCALAPPDATA") {
        if !local.trim().is_empty() {
            return PathBuf::from(local).join("MiBandPC");
        }
    }
    std::env::current_dir()
        .unwrap_or_else(|_| PathBuf::from("."))
        .join("MiBandPC")
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(8765)
}

fn generate_token() -> String {
    let mut out = String::with_capacity(48);
    for i in 0..3u64 {
        let s = RandomState::new();
        let mut h = s.build_hasher();
        h.write_u64(i);
        let v = h.finish();
        out.push_str(&format!("{:016x}", v));
    }
    out
}

fn rotate_log_if_large(path: &Path) {
    const MAX_LOG_BYTES: u64 = 2 * 1024 * 1024; // 2 MiB
    if let Ok(meta) = fs::metadata(path) {
        if meta.len() > MAX_LOG_BYTES {
            let old = path.with_extension("log.old");
            let _ = fs::remove_file(&old);
            let _ = fs::rename(path, &old);
        }
    }
}

fn append_log(dir: &Path, msg: &str) {
    let log_dir = dir.join("logs");
    let _ = fs::create_dir_all(&log_dir);
    let log_file = log_dir.join("launcher.log");
    rotate_log_if_large(&log_file);
    if let Ok(mut f) = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_file)
    {
        let _ = writeln!(f, "{}", msg);
    }
}

fn sidecar_candidates(app: &tauri::App) -> Vec<PathBuf> {
    let mut list: Vec<PathBuf> = Vec::new();
    if let Ok(p) = std::env::var("MIBAND_CORE_PATH") {
        if !p.trim().is_empty() {
            list.push(PathBuf::from(p));
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            list.push(dir.join("miband-core.exe"));
            list.push(dir.join("binaries").join("miband-core.exe"));
            list.push(dir.join("resources").join("miband-core.exe"));
        }
    }
    if let Ok(res) = app.path().resource_dir() {
        list.push(res.join("miband-core.exe"));
        list.push(res.join("binaries").join("miband-core.exe"));
        list.push(res.join("resources").join("miband-core.exe"));
    }
    if let Ok(cwd) = std::env::current_dir() {
        list.push(cwd.join("binaries").join("miband-core.exe"));
        list.push(cwd.join("src-tauri").join("binaries").join("miband-core.exe"));
    }
    list
}

fn wait_ready(port: u16, child: &mut Child, timeout: Duration) -> bool {
    let addr: SocketAddr = match format!("127.0.0.1:{}", port).parse() {
        Ok(a) => a,
        Err(_) => return false,
    };
    let start = Instant::now();
    while start.elapsed() < timeout {
        match child.try_wait() {
            Ok(Some(_)) => return false,
            Ok(None) => {}
            Err(_) => return false,
        }
        if TcpStream::connect_timeout(&addr, Duration::from_millis(200)).is_ok() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(150));
    }
    false
}

/// 单实例互斥锁：返回 Some(handle) 表示当前是首个实例；返回 None 表示已有实例在运行。
fn acquire_single_instance_mutex() -> Option<isize> {
    let name: Vec<u16> = "Local\\MiBandPC_SingleInstance_v1\0".encode_utf16().collect();
    unsafe {
        let h = CreateMutexW(std::ptr::null(), 0, name.as_ptr());
        if h.is_null() {
            return Some(0);
        }
        if GetLastError() == ERROR_ALREADY_EXISTS {
            CloseHandle(h);
            return None;
        }
        Some(h as isize)
    }
}

/// 通知已在运行的实例把主窗口唤起到前台。
fn notify_existing_instance(dir: &Path) {
    let port_file = dir.join("state").join("ctl_port.txt");
    let Ok(raw) = fs::read_to_string(port_file) else {
        return;
    };
    let Ok(port) = raw.trim().parse::<u16>() else {
        return;
    };
    let ctl_tok = fs::read_to_string(dir.join("state").join("ctl_token.txt"))
        .unwrap_or_default()
        .trim()
        .to_string();
    let Ok(addr) = format!("127.0.0.1:{}", port).parse::<SocketAddr>() else {
        return;
    };
    if let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(800)) {
        let _ = stream.set_write_timeout(Some(Duration::from_millis(800)));
        let req = format!(
            "POST /window/show HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-MiBand-Ctl-Token: {}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
            port, ctl_tok
        );
        let _ = stream.write_all(req.as_bytes());
        let _ = stream.flush();
    }
}

fn post_sidecar_api(port: u16, api_token: &str, path: &str, json_body: &str) {
    let tok = api_token.to_string();
    let p = path.to_string();
    let body = json_body.to_string();
    std::thread::spawn(move || {
        let Ok(addr) = format!("127.0.0.1:{}", port).parse::<SocketAddr>() else {
            return;
        };
        if let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(1200)) {
            let _ = stream.set_write_timeout(Some(Duration::from_millis(1200)));
            let req = format!(
                "POST {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nContent-Type: application/json\r\nX-MiBand-Token: {}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                p, port, tok, body.len(), body
            );
            let _ = stream.write_all(req.as_bytes());
            let _ = stream.flush();
        }
    });
}

fn load_overlay_pos(app_handle: &tauri::AppHandle, dir: &Path) -> Option<(f64, f64)> {
    let raw = fs::read_to_string(dir.join("state").join("overlay_pos.json")).ok()?;
    let v: serde_json::Value = serde_json::from_str(&raw).ok()?;
    let x = v.get("x")?.as_f64()?;
    let y = v.get("y")?.as_f64()?;
    if !x.is_finite() || !y.is_finite() {
        return None;
    }
    // 校验坐标是否落在任意可用显示器可见范围内（防止拔掉副屏后浮窗跑丢）
    if let Ok(monitors) = app_handle.available_monitors() {
        if !monitors.is_empty() {
            let visible = monitors.iter().any(|m| {
                let s = m.scale_factor().max(0.5);
                let mx = m.position().x as f64 / s;
                let my = m.position().y as f64 / s;
                let mw = m.size().width as f64 / s;
                let mh = m.size().height as f64 / s;
                x >= mx - 160.0 && x <= mx + mw - 40.0 && y >= my - 40.0 && y <= my + mh - 30.0
            });
            if !visible {
                return None;
            }
        }
    }
    Some((x, y))
}

fn save_overlay_pos(dir: &Path, x: f64, y: f64) {
    if !x.is_finite() || !y.is_finite() {
        return;
    }
    let state_dir = dir.join("state");
    let _ = fs::create_dir_all(&state_dir);
    let body = format!("{{\"x\":{:.1},\"y\":{:.1}}}", x, y);
    let _ = fs::write(state_dir.join("overlay_pos.json"), body);
}

/// 创建 Windows Job Object（KILL_ON_JOB_CLOSE），返回句柄数值。
fn create_kill_on_close_job() -> Option<isize> {
    unsafe {
        let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        if job.is_null() {
            return None;
        }
        let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let ok = SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &info as *const _ as *const _,
            std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        );
        if ok == 0 {
            CloseHandle(job);
            return None;
        }
        Some(job as isize)
    }
}

fn percent_encode(input: &str) -> String {
    let mut out = String::new();
    for b in input.as_bytes() {
        match *b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(*b as char)
            }
            _ => out.push_str(&format!("%{:02X}", b)),
        }
    }
    out
}

fn error_page_url(log_path: &Path) -> String {
    let safe_log = log_path
        .to_string_lossy()
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;");
    let html = format!(
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>启动失败</title></head>\
         <body style=\"margin:0;background:#f7f2ec;color:#2b2118;font-family:'Microsoft YaHei',sans-serif;padding:36px 26px;\">\
         <h2 style=\"margin:0 0 12px;font-size:22px;\">后台服务启动失败</h2>\
         <p style=\"line-height:1.8;color:#6f655b;font-size:14px;\">没有找到或无法启动 <b>miband-core.exe</b>。<br>\
         请查看日志：</p><p style=\"font-family:Consolas,monospace;font-size:12px;word-break:break-all;background:#fff;padding:12px;border-radius:10px;\">{}</p>\
         <p style=\"line-height:1.8;color:#6f655b;font-size:14px;\">若从源码运行，请先执行 <code>python scripts/build_sidecar.py</code> 生成 sidecar；\
         若已安装，请确认安装目录中的 <code>binaries\\miband-core.exe</code> 未被删除。</p></body></html>",
        safe_log
    );
    format!("data:text/html;charset=utf-8,{}", percent_encode(&html))
}

fn apply_overlay_window(
    app_handle: &tauri::AppHandle,
    dir: &Path,
    sidecar_port: u16,
    enabled: Option<bool>,
    always_on_top: Option<bool>,
    click_through: Option<bool>,
) {
    let top = always_on_top.unwrap_or(true);
    let ct = click_through.unwrap_or(false);
    if let Some(win) = app_handle.get_webview_window("overlay") {
        if let Some(aot) = always_on_top {
            let _ = win.set_always_on_top(aot);
        }
        if let Some(ignore) = click_through {
            let _ = win.set_ignore_cursor_events(ignore);
        }
        if let Some(en) = enabled {
            if en {
                let _ = win.show();
                if !ct {
                    let _ = win.set_focus();
                }
            } else {
                let _ = win.hide();
            }
        }
        return;
    }
    if enabled != Some(true) {
        return;
    }
    let url_str = format!("http://127.0.0.1:{}/overlay.html", sidecar_port);
    let parsed: tauri::Url = match url_str.parse() {
        Ok(u) => u,
        Err(e) => {
            append_log(dir, &format!("overlay bad url: {}", e));
            return;
        }
    };
    let (pos_x, pos_y) = load_overlay_pos(app_handle, dir).unwrap_or_else(|| {
        app_handle
            .get_webview_window("main")
            .and_then(|m| {
                let scale = m.scale_factor().unwrap_or(1.0);
                m.outer_position().ok().map(|p| {
                    let x = (p.x as f64 / scale) - 224.0;
                    let y = (p.y as f64 / scale) + 24.0;
                    (if x > 20.0 { x } else { 120.0 }, if y > 20.0 { y } else { 120.0 })
                })
            })
            .unwrap_or((120.0, 120.0))
    });

    match WebviewWindowBuilder::new(app_handle, "overlay", WebviewUrl::External(parsed))
        .title("心率浮窗")
        .inner_size(204.0, 78.0)
        .position(pos_x, pos_y)
        .transparent(true)
        .decorations(false)
        .shadow(false)
        .skip_taskbar(true)
        .resizable(false)
        .always_on_top(top)
        .build()
    {
        Ok(w) => {
            if ct {
                let _ = w.set_ignore_cursor_events(true);
            }
            let dir_mv = dir.to_path_buf();
            let w_mv = w.clone();
            w.on_window_event(move |ev| {
                if let WindowEvent::Moved(pos) = ev {
                    let scale = w_mv.scale_factor().unwrap_or(1.0).max(0.5);
                    save_overlay_pos(&dir_mv, pos.x as f64 / scale, pos.y as f64 / scale);
                }
            });
            append_log(dir, &format!("overlay created at ({:.0}, {:.0}) aot={} ct={}", pos_x, pos_y, top, ct));
        }
        Err(e) => append_log(dir, &format!("overlay build error: {}", e)),
    }
}

fn read_http_request(stream: &mut TcpStream) -> Option<(String, String, String, String)> {
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let mut data: Vec<u8> = Vec::with_capacity(1024);
    let mut chunk = [0u8; 1024];
    let mut header_end: Option<usize> = None;
    let mut content_len: usize = 0;

    loop {
        match stream.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => {
                data.extend_from_slice(&chunk[..n]);
                if header_end.is_none() {
                    if let Some(pos) = data.windows(4).position(|w| w == b"\r\n\r\n") {
                        header_end = Some(pos + 4);
                        let hdr_str = String::from_utf8_lossy(&data[..pos]);
                        for line in hdr_str.lines() {
                            if let Some((k, v)) = line.split_once(':') {
                                if k.trim().eq_ignore_ascii_case("content-length") {
                                    content_len = v.trim().parse::<usize>().unwrap_or(0);
                                }
                            }
                        }
                    }
                }
                if let Some(he) = header_end {
                    if data.len() >= he + content_len {
                        break;
                    }
                }
                if data.len() > 16384 {
                    break;
                }
            }
            Err(_) => break,
        }
    }
    let he = header_end?;
    let hdr_str = String::from_utf8_lossy(&data[..he]);
    let first_line = hdr_str.lines().next().unwrap_or("");
    let path = first_line.split_whitespace().nth(1).unwrap_or("").to_string();
    let mut host = String::new();
    let mut token = String::new();
    for line in hdr_str.lines().skip(1) {
        if let Some((k, v)) = line.split_once(':') {
            if k.trim().eq_ignore_ascii_case("host") {
                host = v.trim().to_ascii_lowercase();
            } else if k.trim().eq_ignore_ascii_case("x-miband-ctl-token") {
                token = v.trim().to_string();
            }
        }
    }
    let body_end = (he + content_len).min(data.len());
    let body = String::from_utf8_lossy(&data[he..body_end]).trim().to_string();
    Some((path, host, token, body))
}

fn spawn_control_server(
    listener: TcpListener,
    app_handle: tauri::AppHandle,
    dir: PathBuf,
    sidecar_port: u16,
    ctl_token: String,
) {
    std::thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let mut stream = stream;
            let Some((path, host, token, body)) = read_http_request(&mut stream) else {
                continue;
            };
            let host_ok = host.starts_with("127.0.0.1") || host.starts_with("localhost");
            if !host_ok || token != ctl_token {
                let _ = stream.write_all(b"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain\r\nContent-Length: 9\r\nConnection: close\r\n\r\nforbidden");
                let _ = stream.flush();
                continue;
            }
            if path == "/overlay/drag" {
                let h = app_handle.clone();
                let _ = app_handle.run_on_main_thread(move || {
                    if let Some(w) = h.get_webview_window("overlay") {
                        let _ = w.start_dragging();
                    }
                });
            } else if path == "/window/drag" {
                let h = app_handle.clone();
                let _ = app_handle.run_on_main_thread(move || {
                    if let Some(w) = h.get_webview_window("main") {
                        let _ = w.start_dragging();
                    }
                });
            } else if path == "/window/minimize" {
                let h = app_handle.clone();
                let _ = app_handle.run_on_main_thread(move || {
                    if let Some(w) = h.get_webview_window("main") {
                        let _ = w.minimize();
                    }
                });
            } else if path == "/window/close" {
                let h = app_handle.clone();
                let _ = app_handle.run_on_main_thread(move || {
                    if let Some(w) = h.get_webview_window("main") {
                        let _ = w.hide();
                    }
                });
            } else if path == "/window/show" {
                let h = app_handle.clone();
                let _ = app_handle.run_on_main_thread(move || {
                    if let Some(w) = h.get_webview_window("main") {
                        let _ = w.show();
                        let _ = w.unminimize();
                        let _ = w.set_focus();
                    }
                });
            } else if path == "/overlay" {
                let v: serde_json::Value = serde_json::from_str(&body).unwrap_or_default();
                let enabled = v.get("enabled").and_then(|x| x.as_bool());
                let always_on_top = v.get("alwaysOnTop").and_then(|x| x.as_bool());
                let click_through = v.get("clickThrough").and_then(|x| x.as_bool());
                let h = app_handle.clone();
                let d = dir.clone();
                let _ = app_handle.run_on_main_thread(move || {
                    apply_overlay_window(&h, &d, sidecar_port, enabled, always_on_top, click_through);
                });
            }
            let _ = stream.write_all(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok");
            let _ = stream.flush();
        }
    });
}

pub fn run() {
    let dir_pre = data_dir();
    let Some(_instance_mutex) = acquire_single_instance_mutex() else {
        notify_existing_instance(&dir_pre);
        return;
    };

    let app = tauri::Builder::default()
        .setup(|app| {
            let dir = data_dir();
            let _ = fs::create_dir_all(dir.join("logs"));
            append_log(&dir, &format!("launcher start; data_dir={}", dir.display()));

            let candidates = sidecar_candidates(app);
            let sidecar = candidates.iter().find(|p| p.is_file()).cloned();
            let port = free_port();
            let ctl_token = generate_token();
            let api_token = generate_token();
            let ctl_listener = TcpListener::bind("127.0.0.1:0").ok();
            let ctl_port = ctl_listener
                .as_ref()
                .and_then(|l| l.local_addr().ok())
                .map(|a| a.port());
            if let Some(cp) = ctl_port {
                let _ = fs::create_dir_all(dir.join("state"));
                let _ = fs::write(dir.join("state").join("ctl_port.txt"), cp.to_string());
                let _ = fs::write(dir.join("state").join("ctl_token.txt"), &ctl_token);
            }
            let mut running: Option<(Child, Option<isize>)> = None;
            let mut failure_reason = String::new();

            match sidecar {
                Some(path) => {
                    append_log(&dir, &format!("sidecar={}; port={}", path.display(), port));
                    let sidecar_log_path = dir.join("logs").join("sidecar.log");
                    rotate_log_if_large(&sidecar_log_path);
                    let stdout_file = OpenOptions::new()
                        .create(true)
                        .append(true)
                        .open(&sidecar_log_path)
                        .ok();
                    let stderr_file = OpenOptions::new()
                        .create(true)
                        .append(true)
                        .open(&sidecar_log_path)
                        .ok();
                    let mut cmd = Command::new(&path);
                    cmd.args(["--no-browser", "--port", &port.to_string()]);
                    cmd.env("MIBAND_DATA_DIR", &dir);
                    cmd.env("MIBAND_APP_VERSION", env!("CARGO_PKG_VERSION"));
                    cmd.env("MIBAND_API_TOKEN", &api_token);
                    cmd.env("PYTHONUTF8", "1");
                    cmd.env("PYTHONIOENCODING", "utf-8");
                    if let Ok(exe_path) = std::env::current_exe() {
                        cmd.env("MIBAND_EXE_PATH", exe_path);
                    }
                    if let Some(cp) = ctl_port {
                        cmd.env("MIBAND_TAURI_CTL", format!("http://127.0.0.1:{}", cp));
                        cmd.env("MIBAND_TAURI_CTL_TOKEN", &ctl_token);
                    }
                    // 手环 MAC 地址：优先使用环境变量，其次读取数据目录下的 config.json
                    if std::env::var_os("MIBAND_ADDR").is_none() {
                        if let Ok(raw) = fs::read_to_string(dir.join("config.json")) {
                            if let Ok(v) = serde_json::from_str::<serde_json::Value>(&raw) {
                                if let Some(addr) = v.get("address").and_then(|x| x.as_str()) {
                                    if !addr.trim().is_empty() {
                                        cmd.env("MIBAND_ADDR", addr.trim());
                                    }
                                }
                            }
                        }
                    }
                    cmd.stdin(Stdio::null());
                    if let Some(f) = stdout_file {
                        cmd.stdout(Stdio::from(f));
                    } else {
                        cmd.stdout(Stdio::null());
                    }
                    if let Some(f) = stderr_file {
                        cmd.stderr(Stdio::from(f));
                    } else {
                        cmd.stderr(Stdio::null());
                    }
                    cmd.creation_flags(CREATE_NO_WINDOW);

                    match cmd.spawn() {
                        Ok(mut child) => {
                            let job = create_kill_on_close_job();
                            if let Some(job_handle) = job {
                                let ok = unsafe {
                                    AssignProcessToJobObject(job_handle as _, child.as_raw_handle() as _)
                                };
                                if ok == 0 {
                                    append_log(&dir, "warning: AssignProcessToJobObject failed");
                                }
                            }
                            if wait_ready(port, &mut child, Duration::from_secs(45)) {
                                append_log(&dir, &format!("sidecar ready; pid={}", child.id()));
                                running = Some((child, job));
                            } else {
                                failure_reason = "后端服务在 45 秒内没有就绪".to_string();
                                let _ = child.kill();
                                let _ = child.wait();
                                if let Some(job_handle) = job {
                                    unsafe { CloseHandle(job_handle as _); }
                                }
                                append_log(&dir, "sidecar not ready in 45s");
                            }
                        }
                        Err(e) => {
                            failure_reason = format!("无法启动 sidecar：{}", e);
                            append_log(&dir, &format!("spawn error: {}", e));
                        }
                    }
                }
                None => {
                    failure_reason = "未找到 miband-core.exe".to_string();
                    append_log(&dir, "miband-core.exe not found");
                }
            }

            let log_path = dir.join("logs").join("sidecar.log");
            let url = if let Some((child, job)) = running {
                app.manage(SidecarState::new(child, job));
                if let Some(listener) = ctl_listener {
                    spawn_control_server(listener, app.handle().clone(), dir.clone(), port, ctl_token.clone());
                }
                format!("http://127.0.0.1:{}/", port)
            } else {
                append_log(&dir, &format!("startup failed: {}", failure_reason));
                error_page_url(&log_path)
            };

            let parsed: tauri::Url = url
                .parse()
                .map_err(|e| std::io::Error::other(format!("bad window url: {}", e)))?;

            let start_minimized = std::env::args().any(|a| a == "--minimized");
            let win = WebviewWindowBuilder::new(app, "main", WebviewUrl::External(parsed))
                .title("手环 · PC")
                .inner_size(420.0, 810.0)
                .min_inner_size(420.0, 810.0)
                .decorations(false)
                .shadow(true)
                .visible(!start_minimized)
                .resizable(true)
                .center()
                .build()?;

            // 无边框模式下启用 Windows 11 原生圆角（保留阴影与边缘缩放，渐变背景直通窗口顶边）
            if let Ok(hwnd) = win.hwnd() {
                let corner_pref: u32 = DWMWCP_ROUND as u32;
                unsafe {
                    let _ = DwmSetWindowAttribute(
                        hwnd.0 as _,
                        DWMWA_WINDOW_CORNER_PREFERENCE as u32,
                        &corner_pref as *const u32 as *const _,
                        std::mem::size_of::<u32>() as u32,
                    );
                }
            }

            // 若上次已开启桌面心率浮窗，启动时自动恢复
            if let Ok(raw) = fs::read_to_string(dir.join("state").join("settings.json")) {
                if let Ok(v) = serde_json::from_str::<serde_json::Value>(&raw) {
                    if v.get("overlayEnabled").and_then(|x| x.as_bool()) == Some(true) {
                        let aot = v.get("overlayAlwaysOnTop").and_then(|x| x.as_bool()).unwrap_or(true);
                        let ct = v.get("overlayClickThrough").and_then(|x| x.as_bool()).unwrap_or(false);
                        apply_overlay_window(app.handle(), &dir, port, Some(true), Some(aot), Some(ct));
                    }
                }
            }

            // 系统托盘常驻：关闭窗口时隐藏到托盘，托盘左键唤起，右键可切换浮窗/解锁穿透/立即同步/显示主窗口/完全退出
            let show_item = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
            let overlay_item = MenuItem::with_id(app, "toggle_overlay", "显示/隐藏心率浮窗", true, None::<&str>)?;
            let unlock_item = MenuItem::with_id(app, "unlock_overlay", "解锁浮窗鼠标穿透", true, None::<&str>)?;
            let sync_item = MenuItem::with_id(app, "sync_now", "立即同步健康数据", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "退出程序", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show_item, &overlay_item, &unlock_item, &sync_item, &quit_item])?;
            let sidecar_port_for_tray = port;
            let api_token_for_tray = api_token.clone();
            let dir_for_tray = dir.clone();
            let mut tray_builder = TrayIconBuilder::new()
                .tooltip("小米手环 PC 伴侣")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(move |app_handle, event| match event.id.as_ref() {
                    "show" => {
                        if let Some(w) = app_handle.get_webview_window("main") {
                            let _ = w.show();
                            let _ = w.unminimize();
                            let _ = w.set_focus();
                        }
                    }
                    "toggle_overlay" => {
                        if let Some(w) = app_handle.get_webview_window("overlay") {
                            let visible = w.is_visible().unwrap_or(false);
                            if visible {
                                let _ = w.hide();
                            } else {
                                let _ = w.show();
                            }
                            post_sidecar_api(
                                sidecar_port_for_tray,
                                &api_token_for_tray,
                                "/api/overlay",
                                if visible { "{\"enabled\":false}" } else { "{\"enabled\":true}" },
                            );
                        } else {
                            apply_overlay_window(app_handle, &dir_for_tray, sidecar_port_for_tray, Some(true), Some(true), Some(false));
                            post_sidecar_api(sidecar_port_for_tray, &api_token_for_tray, "/api/overlay", "{\"enabled\":true}");
                        }
                    }
                    "unlock_overlay" => {
                        if let Some(w) = app_handle.get_webview_window("overlay") {
                            let _ = w.set_ignore_cursor_events(false);
                            let _ = w.show();
                        }
                        post_sidecar_api(sidecar_port_for_tray, &api_token_for_tray, "/api/overlay", "{\"clickThrough\":false}");
                    }
                    "sync_now" => {
                        post_sidecar_api(sidecar_port_for_tray, &api_token_for_tray, "/api/sync-health", "{\"days\":30}");
                    }
                    "quit" => {
                        if let Some(state) = app_handle.try_state::<SidecarState>() {
                            state.kill();
                        }
                        app_handle.exit(0);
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
                        let app_handle = tray.app_handle();
                        if let Some(w) = app_handle.get_webview_window("main") {
                            let _ = w.show();
                            let _ = w.unminimize();
                            let _ = w.set_focus();
                        }
                    }
                });
            if let Some(icon) = app.default_window_icon().cloned() {
                tray_builder = tray_builder.icon(icon);
            }
            let _tray = tray_builder.build(app)?;

            let win_clone = win.clone();
            win.on_window_event(move |event| {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                    let _ = win_clone.hide();
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application");

    app.run(|app_handle, event| {
        if let tauri::RunEvent::Exit = event {
            if let Some(state) = app_handle.try_state::<SidecarState>() {
                state.kill();
            }
        }
    });
}
