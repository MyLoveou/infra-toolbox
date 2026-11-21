use std::collections::{HashMap, HashSet};
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde_json::{json, Value};
use tiny_http::{Header, Request, Response, Server, StatusCode};

use crate::domain::manifest::{is_loopback_url, Manifest};
use crate::domain::models::Tool;
use crate::domain::{health, install, layout, logs, process, state, webserver};

const TOKEN_HEADER: &str = "X-Infra-Token";

#[derive(Default)]
pub struct Bus {
    subscribers: Mutex<Vec<Sender<Value>>>,
}

impl Bus {
    pub fn subscribe(&self) -> Receiver<Value> {
        let (sender, receiver) = mpsc::channel();
        self.subscribers.lock().expect("bus lock").push(sender);
        receiver
    }

    pub fn publish(&self, event: Value) {
        let mut list = self.subscribers.lock().expect("bus lock");
        list.retain(|sender| sender.send(event.clone()).is_ok());
    }
}

pub struct Session {
    pub manifest: Manifest,
    pub token: String,
    pub platform: String,
    pub bus: Arc<Bus>,
    pub installing: Mutex<HashSet<String>>,
    pub opening: Mutex<HashSet<String>>,
    pub web: Mutex<HashMap<String, webserver::WebHandle>>,
    pub opener: Box<dyn Fn(&str) + Send + Sync>,
    pub revealer: Box<dyn Fn(&str) + Send + Sync>,
}

impl Session {
    pub fn new(manifest: Manifest, token: String, platform: String) -> Self {
        Session {
            manifest,
            token,
            platform,
            bus: Arc::new(Bus::default()),
            installing: Mutex::new(HashSet::new()),
            opening: Mutex::new(HashSet::new()),
            web: Mutex::new(HashMap::new()),
            opener: Box::new(open_external),
            revealer: Box::new(reveal_path),
        }
    }
}

/// 绑定 API 与 SSE 两个端口，返回 (api, events)。
pub fn serve(session: Arc<Session>, port: u16) -> std::io::Result<(u16, u16)> {
    let events_port = serve_events(Arc::clone(&session))?;

    let server = Server::http(("127.0.0.1", port))
        .map_err(|error| std::io::Error::new(std::io::ErrorKind::AddrInUse, error.to_string()))?;
    let actual = server
        .server_addr()
        .to_ip()
        .map(|address| address.port())
        .unwrap_or(port);

    thread::spawn(move || {
        for request in server.incoming_requests() {
            let session = Arc::clone(&session);
            thread::spawn(move || handle(session, request));
        }
    });
    Ok((actual, events_port))
}

/// SSE 单独一个监听：tiny_http 会缓冲长连接响应，流式响应拿不到头部。
pub fn serve_events(session: Arc<Session>) -> std::io::Result<u16> {
    let listener = TcpListener::bind("127.0.0.1:0")?;
    let port = listener.local_addr()?.port();
    thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let session = Arc::clone(&session);
            thread::spawn(move || handle_event_connection(stream, session));
        }
    });
    Ok(port)
}

fn handle_event_connection(mut stream: TcpStream, session: Arc<Session>) {
    let mut buffer = [0u8; 8192];
    let read = stream.read(&mut buffer).unwrap_or(0);
    if read == 0 {
        return;
    }
    let head = String::from_utf8_lossy(&buffer[..read]).to_string();

    let authorized = head.lines().any(|line| {
        let lower = line.to_ascii_lowercase();
        if let Some((_, value)) = line.split_once(':') {
            if lower.starts_with("authorization:") {
                return value.trim().trim_start_matches("Bearer ").trim() == session.token;
            }
            if lower.starts_with("x-infra-token:") {
                return value.trim() == session.token;
            }
        }
        false
    });

    if !authorized {
        let _ = stream.write_all(
            b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        );
        return;
    }

    let head = "HTTP/1.1 200 OK\r\n\
                Content-Type: text/event-stream; charset=utf-8\r\n\
                Cache-Control: no-cache\r\n\
                Connection: keep-alive\r\n\
                Access-Control-Allow-Origin: *\r\n\r\n";
    if stream.write_all(head.as_bytes()).is_err() {
        return;
    }
    let _ = stream.write_all(b": connected\n\n");
    let _ = stream.flush();

    let receiver = session.bus.subscribe();
    loop {
        match receiver.recv_timeout(Duration::from_secs(15)) {
            Ok(value) => {
                let frame = format!(
                    "data: {}\n\n",
                    serde_json::to_string(&value).unwrap_or_else(|_| "{}".to_string())
                );
                if stream.write_all(frame.as_bytes()).is_err() {
                    return;
                }
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {
                if stream.write_all(b": ping\n\n").is_err() {
                    return;
                }
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => return,
        }
        if stream.flush().is_err() {
            return;
        }
    }
}

pub fn free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0")
        .and_then(|listener| listener.local_addr())
        .map(|address| address.port())
        .unwrap_or(8787)
}

fn handle(session: Arc<Session>, request: Request) {
    let method = request.method().as_str().to_uppercase();
    let url = request.url().to_string();
    let (path, query) = match url.split_once('?') {
        Some((path, query)) => (path.to_string(), query.to_string()),
        None => (url.clone(), String::new()),
    };

    if method == "OPTIONS" {
        let mut response = Response::empty(StatusCode(204));
        for header in cors() {
            response = response.with_header(header);
        }
        let _ = request.respond(response);
        return;
    }

    if path == "/health" {
        return send_json(request, 200, &json!({"status": "ok"}));
    }

    if !authorized(&session, &request) {
        return send_json(
            request,
            401,
            &json!({"error": {"code": "unauthorized", "message": "missing or invalid token"}}),
        );
    }

    let segments: Vec<&str> = path
        .trim_matches('/')
        .split('/')
        .filter(|part| !part.is_empty())
        .collect();

    if method == "GET" && (segments == ["api", "state"] || segments == ["api", "tools"]) {
        let served = served_ids(&session);
        return send_json(request, 200, &state::snapshot(&session.manifest, &session.platform, &served));
    }

    if method == "GET" && segments == ["api", "events"] {
        return send_json(
            request,
            410,
            &json!({
                "error": {
                    "code": "moved",
                    "message": "events are served on the dedicated events port"
                }
            }),
        );
    }

    if segments.len() < 3 || segments[0] != "api" || segments[1] != "tools" {
        return send_json(
            request,
            404,
            &json!({"error": {"code": "not_found", "message": path}}),
        );
    }

    let tool_id = segments[2].to_string();
    let action = segments.get(3).copied().unwrap_or("");
    let tool = match session.manifest.tool(&tool_id) {
        Ok(tool) => tool.clone(),
        Err(error) => {
            return send_json(
                request,
                404,
                &json!({"error": {"code": "unknown_tool", "message": error.to_string()}}),
            )
        }
    };

    match (method.as_str(), action) {
        ("POST", "install") => {
            start_install(&session, &tool);
            send_json(
                request,
                202,
                &json!({"tool": tool.id, "state": "installing"}),
            )
        }
        ("POST", "start") => {
            if tool.kind == "web-ui" {
                return start_web(Arc::clone(&session), request, &tool);
            }
            match process::launch(&session.manifest, &tool, &session.platform) {
                Ok(run) => {
                    session
                        .bus
                        .publish(json!({"type": "started", "tool": tool.id, "pid": run.pid}));
                    schedule_open(Arc::clone(&session), tool.clone());
                    send_json(request, 202, &json!(run))
                }
                Err(error) => send_json(
                    request,
                    400,
                    &json!({"error": {"code": "tool_error", "message": error.to_string()}}),
                ),
            }
        }
        ("POST", "stop") => {
            let served = session.web.lock().expect("web lock").remove(&tool.id);
            let stopped = match served {
                Some(mut handle) => {
                    handle.stop();
                    true
                }
                None => process::stop(&session.manifest, &tool),
            };
            send_json(request, 200, &json!({"tool": tool.id, "stopped": stopped}))
        }
        ("POST", "open") => handle_open(&session, request, &tool),
        ("POST", "reveal") => handle_reveal(&session, request, &tool),
        ("GET", "logs") => {
            let offset = query_value(&query, "offset")
                .and_then(|value| value.parse::<u64>().ok())
                .unwrap_or(0);
            let (lines, next) = logs::tail(&logs::log_path(&session.manifest, &tool), offset, 500, 65536)
                .unwrap_or_default();
            send_json(
                request,
                200,
                &json!({"tool": tool.id, "lines": lines, "next_offset": next}),
            )
        }
        ("POST", "logs") if segments.get(4) == Some(&"clear") => {
            let _ = logs::clear(&logs::log_path(&session.manifest, &tool));
            send_json(request, 200, &json!({"tool": tool.id, "cleared": true}))
        }
        _ => send_json(
            request,
            404,
            &json!({"error": {"code": "not_found", "message": path}}),
        ),
    }
}

fn served_ids(session: &Session) -> HashSet<String> {
    session.web.lock().expect("web lock").keys().cloned().collect()
}

/// web 版工具没有进程：由启动器在回环端口托管它的静态构建。
fn start_web(session: Arc<Session>, request: Request, tool: &Tool) {
    let port = match tool.service.port {
        Some(port) => port,
        None => {
            return send_json(
                request,
                400,
                &json!({"error": {"code": "no_port", "message": format!("{} has no service.port", tool.id)}}),
            )
        }
    };

    if session.web.lock().expect("web lock").contains_key(&tool.id) {
        return send_json(
            request,
            200,
            &json!({"tool": tool.id, "serving": true, "port": port, "url": tool.service.ui_url}),
        );
    }

    if !layout::is_installed(&session.manifest, tool, &session.platform) {
        return send_json(
            request,
            409,
            &json!({"error": {"code": "not_installed", "message": format!("{} is not installed", tool.id)}}),
        );
    }

    let root = layout::installation_dir(&session.manifest, tool);
    match webserver::start(root, port) {
        Ok(handle) => {
            let actual = handle.port;
            session
                .web
                .lock()
                .expect("web lock")
                .insert(tool.id.clone(), handle);
            session.bus.publish(json!({
                "type": "started",
                "tool": tool.id,
                "port": actual,
                "kind": "web",
            }));
            schedule_open(Arc::clone(&session), tool.clone());
            send_json(
                request,
                202,
                &json!({
                    "tool": tool.id,
                    "serving": true,
                    "port": actual,
                    "url": tool.service.ui_url,
                }),
            )
        }
        Err(error) => send_json(
            request,
            409,
            &json!({"error": {"code": "serve_failed", "message": error.to_string()}}),
        ),
    }
}

fn handle_open(session: &Session, request: Request, tool: &Tool) {
    let url = tool.service.ui_url.trim().to_string();
    if url.is_empty() {
        return send_json(
            request,
            400,
            &json!({"error": {"code": "no_address", "message": format!("{} has no ui_url", tool.id)}}),
        );
    }
    if !is_loopback_url(&url) {
        return send_json(
            request,
            400,
            &json!({"error": {"code": "unsafe_url", "message": url}}),
        );
    }
    if let Some(port) = tool.service.port {
        if !health::port_open(port) {
            return send_json(
                request,
                409,
                &json!({"error": {"code": "not_ready", "message": format!("{} is not listening on {port}", tool.id)}}),
            );
        }
    }
    (session.opener)(&url);
    send_json(request, 200, &json!({"opened": true, "url": url}))
}

fn handle_reveal(session: &Session, request: Request, tool: &Tool) {
    let path = layout::installation_dir(&session.manifest, tool);
    if !path.is_dir() {
        return send_json(
            request,
            409,
            &json!({"error": {"code": "not_installed", "message": path.display().to_string()}}),
        );
    }
    (session.revealer)(&path.display().to_string());
    send_json(
        request,
        200,
        &json!({"revealed": true, "path": path.display().to_string()}),
    )
}

fn start_install(session: &Arc<Session>, tool: &Tool) {
    {
        let mut installing = session.installing.lock().expect("install lock");
        if !installing.insert(tool.id.clone()) {
            return;
        }
    }

    let session = Arc::clone(session);
    let tool = tool.clone();
    thread::spawn(move || {
        let bus = Arc::clone(&session);
        let id = tool.id.clone();
        let mut progress = move |stage: &str, done: u64, total: u64| {
            bus.bus.publish(json!({
                "type": "install_progress",
                "tool": id,
                "stage": stage,
                "done": done,
                "total": total,
            }));
        };

        let outcome = install::install(&session.manifest, &tool, &session.platform, false, &mut progress);
        match outcome {
            Ok(path) => session.bus.publish(json!({
                "type": "install_done",
                "tool": tool.id,
                "install_dir": path.display().to_string(),
            })),
            Err(error) => session.bus.publish(json!({
                "type": "install_failed",
                "tool": tool.id,
                "message": error.to_string(),
            })),
        }
        session.installing.lock().expect("install lock").remove(&tool.id);
    });
}

fn schedule_open(session: Arc<Session>, tool: Tool) {
    let url = tool.service.ui_url.trim().to_string();
    if url.is_empty() {
        return;
    }
    if !session.opening.lock().expect("open lock").insert(tool.id.clone()) {
        return;
    }

    thread::spawn(move || {
        let ready = health::wait_ready(tool.service.port, Duration::from_secs(30));
        session.opening.lock().expect("open lock").remove(&tool.id);
        if ready {
            (session.opener)(&url);
            session
                .bus
                .publish(json!({"type": "opened", "tool": tool.id, "url": url}));
        } else {
            session.bus.publish(
                json!({"type": "health_timeout", "tool": tool.id, "url": url}),
            );
        }
    });
}

fn authorized(session: &Session, request: &Request) -> bool {
    for header in request.headers() {
        if header.field.equiv("Authorization") {
            let value = header.value.as_str().trim();
            if let Some(token) = value.strip_prefix("Bearer ") {
                if token.trim() == session.token {
                    return true;
                }
            }
        }
        if header.field.equiv(TOKEN_HEADER) && header.value.as_str().trim() == session.token {
            return true;
        }
    }
    false
}

fn query_value(query: &str, key: &str) -> Option<String> {
    for pair in query.split('&') {
        let (name, value) = pair.split_once('=')?;
        if name == key {
            return Some(value.to_string());
        }
    }
    None
}

fn send_json(request: Request, status: u16, value: &Value) {
    let body = serde_json::to_string_pretty(value).unwrap_or_else(|_| "{}".to_string());
    let mut response = Response::from_string(body)
        .with_status_code(StatusCode(status))
        .with_header(header("Content-Type", "application/json; charset=utf-8"))
        .with_header(header("Cache-Control", "no-store"));
    for item in cors() {
        response = response.with_header(item);
    }
    let _ = request.respond(response);
}

fn cors() -> Vec<Header> {
    vec![
        header("Access-Control-Allow-Origin", "*"),
        header("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
        header(
            "Access-Control-Allow-Headers",
            "Authorization, Content-Type, X-Infra-Token",
        ),
    ]
}

fn header(name: &str, value: &str) -> Header {
    Header::from_bytes(name.as_bytes(), value.as_bytes()).expect("valid header")
}

fn open_external(url: &str) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let _ = std::process::Command::new("rundll32")
            .args(["url.dll,FileProtocolHandler", url])
            .creation_flags(0x0800_0000)
            .spawn();
    }
    #[cfg(not(windows))]
    {
        let _ = std::process::Command::new("xdg-open").arg(url).spawn();
    }
}

fn reveal_path(path: &str) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let _ = std::process::Command::new("explorer")
            .arg(path)
            .creation_flags(0x0800_0000)
            .spawn();
    }
    #[cfg(not(windows))]
    {
        let _ = std::process::Command::new("xdg-open").arg(path).spawn();
    }
}

#[allow(dead_code)]
fn write_all(mut writer: impl Write, bytes: &[u8]) {
    let _ = writer.write_all(bytes);
}
