use std::net::{SocketAddr, TcpStream};
use std::thread;
use std::time::{Duration, Instant};

/// 探测本机端口是否有服务在监听。
pub fn port_open(port: u16) -> bool {
    let address = SocketAddr::from(([127, 0, 0, 1], port));
    TcpStream::connect_timeout(&address, Duration::from_millis(300)).is_ok()
}

/// 轮询直到端口就绪或超时；退避从 0.5s 起，最多 2s。
pub fn wait_ready(port: Option<u16>, timeout: Duration) -> bool {
    let Some(port) = port else {
        return false;
    };
    let deadline = Instant::now() + timeout;
    let mut delay = Duration::from_millis(500);
    loop {
        if port_open(port) {
            return true;
        }
        let now = Instant::now();
        if now >= deadline {
            return false;
        }
        let remaining = deadline - now;
        thread::sleep(delay.min(remaining));
        delay = (delay * 2).min(Duration::from_secs(2));
    }
}
