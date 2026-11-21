use std::fs::{self, OpenOptions};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::json;

use super::errors::{Error, Result};
use super::layout::{find_executable, installation_dir};
use super::logs::{log_path, rotate, MAX_BYTES, KEEP};
use super::manifest::Manifest;
use super::models::{RunState, Tool};

pub const RUN_STATE: &str = ".run.json";

pub fn state_path(manifest: &Manifest, tool: &Tool) -> PathBuf {
    manifest.tools_root.join(&tool.id).join(RUN_STATE)
}

pub fn read_state(manifest: &Manifest, tool: &Tool) -> Option<RunState> {
    let text = fs::read_to_string(state_path(manifest, tool)).ok()?;
    serde_json::from_str(&text).ok()
}

pub fn write_state(manifest: &Manifest, tool: &Tool, state: &RunState) -> Result<()> {
    let path = state_path(manifest, tool);
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let text = serde_json::to_string_pretty(state)
        .map_err(|error| Error::Tool(format!("cannot encode run state: {error}")))?;
    fs::write(path, text)?;
    Ok(())
}

pub fn clear_state(manifest: &Manifest, tool: &Tool) {
    let _ = fs::remove_file(state_path(manifest, tool));
}

pub fn launch(
    manifest: &Manifest,
    tool: &Tool,
    platform: &str,
) -> Result<RunState> {
    let exe = find_executable(manifest, tool, platform)
        .ok_or_else(|| Error::Tool(format!("{} is not installed for {platform}", tool.id)))?;

    if let Some(current) = read_state(manifest, tool) {
        if is_alive(current.pid) {
            return Ok(current);
        }
    }

    let workdir = installation_dir(manifest, tool);
    let log = log_path(manifest, tool);
    if let Some(parent) = log.parent() {
        fs::create_dir_all(parent)?;
    }
    let _ = rotate(&log, MAX_BYTES, KEEP)?;
    let log_file = OpenOptions::new().create(true).append(true).open(&log)?;
    let stderr = log_file.try_clone()?;

    let mut command = Command::new(&exe);
    command
        .current_dir(&workdir)
        .stdin(Stdio::null())
        .stdout(Stdio::from(log_file.try_clone()?))
        .stderr(Stdio::from(stderr));    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0000_0200);
    }

    let child = command.spawn()?;
    let pid = child.id();
    let started = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|value| value.as_secs())
        .unwrap_or(0);

    let state = RunState {
        tool: tool.id.clone(),
        pid,
        started_at: format_rfc3339(started),
        exe: exe.display().to_string(),
        log_path: log.display().to_string(),
        started_epoch: started,
    };
    write_state(manifest, tool, &state)?;
    Ok(state)
}

pub fn stop(manifest: &Manifest, tool: &Tool) -> bool {
    let Some(state) = read_state(manifest, tool) else {
        return false;
    };
    if !is_alive(state.pid) {
        clear_state(manifest, tool);
        return false;
    }

    #[cfg(windows)]
    {
        let _ = Command::new("taskkill")
            .args(["/F", "/T", "/PID", &state.pid.to_string()])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    #[cfg(not(windows))]
    {
        let _ = Command::new("kill")
            .args(["-TERM", &state.pid.to_string()])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }

    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(8);
    while std::time::Instant::now() < deadline {
        if !is_alive(state.pid) {
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
    clear_state(manifest, tool);
    true
}

pub fn status(manifest: &Manifest, tool: &Tool, port: Option<u16>) -> serde_json::Value {
    let state = read_state(manifest, tool);
    let running = state.as_ref().is_some_and(|item| is_alive(item.pid));
    if state.is_some() && !running {
        clear_state(manifest, tool);
    }

    json!({
        "tool": tool.id,
        "running": running,
        "pid": if running { state.as_ref().map(|item| item.pid) } else { None },
        "started_at": if running { state.as_ref().map(|item| item.started_at.clone()) } else { None },
        "uptime_seconds": if running { state.as_ref().map(uptime) } else { None },
        "log_path": if running { state.as_ref().map(|item| item.log_path.clone()) } else { None },
        "port": port,
    })
}

pub fn is_alive(pid: u32) -> bool {
    if pid == 0 {
        return false;
    }
    #[cfg(windows)]
    {
        windows_alive(pid)
    }
    #[cfg(not(windows))]
    {
        unix_alive(pid)
    }
}

fn uptime(state: &RunState) -> u64 {
    if state.started_epoch == 0 {
        return 0;
    }
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|value| value.as_secs())
        .unwrap_or(0);
    now.saturating_sub(state.started_epoch)
}

#[cfg(windows)]
fn windows_alive(pid: u32) -> bool {
    use std::ffi::c_void;

    extern "system" {
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> *mut c_void;
        fn WaitForSingleObject(handle: *mut c_void, millis: u32) -> u32;
        fn CloseHandle(handle: *mut c_void) -> i32;
    }

    const QUERY_LIMITED: u32 = 0x1000;
    const SYNCHRONIZE: u32 = 0x0010_0000;
    const WAIT_TIMEOUT: u32 = 0x0000_0102;

    unsafe {
        let handle = OpenProcess(QUERY_LIMITED | SYNCHRONIZE, 0, pid);
        if handle.is_null() {
            return false;
        }
        let result = WaitForSingleObject(handle, 0);
        CloseHandle(handle);
        result == WAIT_TIMEOUT
    }
}

fn format_rfc3339(epoch_seconds: u64) -> String {
    let days = (epoch_seconds / 86_400) as i64;
    let seconds_of_day = (epoch_seconds % 86_400) as i64;
    let (year, month, day) = civil_from_days(days);
    let hour = seconds_of_day / 3600;
    let minute = (seconds_of_day % 3600) / 60;
    let second = seconds_of_day % 60;
    format!("{year:04}-{month:02}-{day:02}T{hour:02}:{minute:02}:{second:02}Z")
}

fn civil_from_days(days_since_epoch: i64) -> (i64, i64, i64) {
    let z = days_since_epoch + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (if m <= 2 { y + 1 } else { y }, m, d)
}

#[cfg(not(windows))]
fn unix_alive(pid: u32) -> bool {
    use std::path::Path;
    Path::new(&format!("/proc/{pid}")).exists()
}
