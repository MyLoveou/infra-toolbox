use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread::{self, JoinHandle};
use std::time::Duration;

use super::errors::{Error, Result};

const COOP: &str = "Cross-Origin-Opener-Policy";
const COEP: &str = "Cross-Origin-Embedder-Policy";

/// 静态站点的托管句柄；停止时立刻释放监听端口。
pub struct WebHandle {
    pub port: u16,
    stop: Arc<AtomicBool>,
    worker: Option<JoinHandle<()>>,
}

impl WebHandle {
    pub fn stop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

impl Drop for WebHandle {
    fn drop(&mut self) {
        self.stop();
    }
}

pub fn content_type(path: &Path) -> &'static str {
    let suffix = path
        .extension()
        .and_then(|value| value.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    match suffix.as_str() {
        "html" => "text/html; charset=utf-8",
        "js" | "mjs" => "text/javascript; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "json" => "application/json; charset=utf-8",
        "wasm" => "application/wasm",
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "svg" => "image/svg+xml",
        "ico" => "image/x-icon",
        "woff" => "font/woff",
        "woff2" => "font/woff2",
        "ttf" => "font/ttf",
        "otf" => "font/otf",
        _ => "application/octet-stream",
    }
}

/// 把本地目录托管成静态站点，供 web 版工具在浏览器里使用。
pub fn start(root: PathBuf, port: u16) -> Result<WebHandle> {
    if !root.join("index.html").is_file() {
        return Err(Error::Tool(format!(
            "static root has no index.html: {}",
            root.display()
        )));
    }

    let listener = TcpListener::bind(("127.0.0.1", port))
        .map_err(|error| Error::Tool(format!("cannot bind 127.0.0.1:{port}: {error}")))?;
    let actual = listener
        .local_addr()
        .map(|address| address.port())
        .unwrap_or(port);
    listener.set_nonblocking(true).map_err(Error::Io)?;

    let stop = Arc::new(AtomicBool::new(false));
    let flag = Arc::clone(&stop);
    let worker = thread::spawn(move || {
        while !flag.load(Ordering::SeqCst) {
            match listener.accept() {
                Ok((stream, _)) => {
                    let root = root.clone();
                    thread::spawn(move || handle_connection(stream, &root));
                }
                Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {
                    thread::sleep(Duration::from_millis(40));
                }
                Err(_) => break,
            }
        }
    });

    Ok(WebHandle {
        port: actual,
        stop,
        worker: Some(worker),
    })
}

fn handle_connection(mut stream: TcpStream, root: &Path) {
    let _ = stream.set_read_timeout(Some(Duration::from_secs(5)));
    let mut head = Vec::new();
    let mut buffer = [0u8; 4096];
    loop {
        match stream.read(&mut buffer) {
            Ok(0) => break,
            Ok(read) => {
                head.extend_from_slice(&buffer[..read]);
                if head.windows(4).any(|window| window == b"\r\n\r\n") || head.len() > 16 * 1024 {
                    break;
                }
            }
            Err(_) => return,
        }
    }

    let text = String::from_utf8_lossy(&head).to_string();
    let mut lines = text.lines();
    let Some(request_line) = lines.next() else {
        return;
    };
    let mut parts = request_line.split_whitespace();
    let method = parts.next().unwrap_or("").to_ascii_uppercase();
    let target = parts.next().unwrap_or("/");

    if method != "GET" && method != "HEAD" {
        let _ = write_response(&mut stream, 405, "text/plain; charset=utf-8", b"method not allowed", method == "HEAD");
        return;
    }

    let path = target.split('?').next().unwrap_or("/");
    let Some(file) = resolve(root, path) else {
        let _ = write_response(&mut stream, 404, "text/plain; charset=utf-8", b"not found", method == "HEAD");
        return;
    };

    let mut body = Vec::new();
    if std::fs::File::open(&file)
        .and_then(|mut handle| handle.read_to_end(&mut body))
        .is_err()
    {
        let _ = write_response(&mut stream, 404, "text/plain; charset=utf-8", b"not found", method == "HEAD");
        return;
    }

    let _ = write_response(
        &mut stream,
        200,
        content_type(&file),
        &body,
        method == "HEAD",
    );
}

fn write_response(
    stream: &mut TcpStream,
    status: u16,
    content_type: &str,
    body: &[u8],
    head_only: bool,
) -> std::io::Result<()> {
    let reason = match status {
        200 => "OK",
        404 => "Not Found",
        405 => "Method Not Allowed",
        _ => "Error",
    };
    let mut head = format!(
        "HTTP/1.1 {status} {reason}\r\nContent-Type: {content_type}\r\nContent-Length: {}\r\nConnection: close\r\n{COOP}: same-origin\r\n{COEP}: require-corp\r\nCross-Origin-Resource-Policy: cross-origin\r\nCache-Control: no-store\r\n\r\n",
        body.len()
    )
    .into_bytes();
    if head_only {
        return stream.write_all(&head);
    }
    head.extend_from_slice(body);
    stream.write_all(&head)?;
    stream.flush()
}

/// 解析请求路径到站点根内的文件；`..` 与跨越盘符一律拒绝。
pub fn resolve(root: &Path, url_path: &str) -> Option<PathBuf> {
    let decoded = decode(url_path);
    let mut parts: Vec<&str> = Vec::new();
    for part in decoded.split('/') {
        if part.is_empty() || part == "." {
            continue;
        }
        if part == ".." || part.contains('\\') || part.contains(':') {
            return None;
        }
        parts.push(part);
    }

    let candidate = if parts.is_empty() {
        root.join("index.html")
    } else {
        parts
            .iter()
            .fold(root.to_path_buf(), |base, part| base.join(part))
    };

    if candidate.is_file() {
        return Some(candidate);
    }
    if candidate.is_dir() {
        let index = candidate.join("index.html");
        if index.is_file() {
            return Some(index);
        }
    }
    if parts.is_empty() {
        return None;
    }
    Some(root.join("index.html"))
}

fn decode(value: &str) -> String {
    let bytes = value.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%' && index + 2 < bytes.len() {
            if let Ok(hex) = std::str::from_utf8(&bytes[index + 1..index + 3]) {
                if let Ok(byte) = u8::from_str_radix(hex, 16) {
                    out.push(byte);
                    index += 3;
                    continue;
                }
            }
        }
        out.push(bytes[index]);
        index += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_traversal() {
        let root = Path::new("C:/tools/web");
        assert!(resolve(root, "/../secret.txt").is_none());
        assert!(resolve(root, "/a/../../x").is_none());
        assert!(resolve(root, "/a\\b").is_none());
        assert!(resolve(root, "/%2e%2e/secret").is_none());
    }

    #[test]
    fn serves_wasm_mime() {
        assert_eq!(content_type(Path::new("main.dart.wasm")), "application/wasm");
        assert_eq!(
            content_type(Path::new("drift_worker.js")),
            "text/javascript; charset=utf-8"
        );
        assert_eq!(content_type(Path::new("noext")), "application/octet-stream");
    }

    #[test]
    fn decodes_percent_escapes() {
        assert_eq!(decode("/a%20b.css"), "/a b.css");
    }
}
