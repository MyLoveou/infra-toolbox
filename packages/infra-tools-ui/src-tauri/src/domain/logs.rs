use std::fs::{self, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

use super::manifest::Manifest;
use super::models::Tool;

pub const LOG_DIR: &str = "logs";
pub const LAUNCHER_LOG: &str = "launcher.log";
pub const MAX_BYTES: u64 = 5 * 1024 * 1024;
pub const KEEP: usize = 3;
pub const READ_BYTES: usize = 64 * 1024;

pub fn log_dir(manifest: &Manifest, tool: &Tool) -> PathBuf {
    manifest.tools_root.join(&tool.id).join(LOG_DIR)
}

pub fn log_path(manifest: &Manifest, tool: &Tool) -> PathBuf {
    log_dir(manifest, tool).join(format!("{}.log", tool.id))
}

pub fn launcher_log_path(manifest: &Manifest) -> PathBuf {
    manifest.tools_root.join(LAUNCHER_LOG)
}

pub fn rotate(path: &Path, max_bytes: u64, keep: usize) -> std::io::Result<bool> {
    let metadata = match fs::metadata(path) {
        Ok(value) => value,
        Err(_) => return Ok(false),
    };
    if metadata.len() < max_bytes {
        return Ok(false);
    }

    for index in (1..keep).rev() {
        let source = numbered(path, index);
        let target = numbered(path, index + 1);
        if source.exists() {
            let _ = fs::remove_file(&target);
            fs::rename(&source, &target)?;
        }
    }

    let first = numbered(path, 1);
    let _ = fs::remove_file(&first);
    fs::rename(path, &first)?;
    Ok(true)
}

pub fn append(path: &Path, text: &str) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    rotate(path, MAX_BYTES, KEEP)?;
    let mut file = OpenOptions::new().create(true).append(true).open(path)?;
    file.write_all(text.as_bytes())
}

pub fn clear(path: &Path) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let _ = fs::remove_file(path);
    fs::File::create(path).map(|_| ())
}

/// 从 offset 起读一块，只返回完整行，并给出下一次的 offset。
pub fn tail(
    path: &Path,
    offset: u64,
    max_lines: usize,
    read_bytes: usize,
) -> std::io::Result<(Vec<String>, u64)> {
    if !path.is_file() {
        return Ok((Vec::new(), 0));
    }

    let mut file = fs::File::open(path)?;
    let size = file.metadata()?.len();
    let start = if offset > size { 0 } else { offset };

    file.seek(SeekFrom::Start(start))?;
    let mut buffer = vec![0u8; read_bytes];
    let read = file.read(&mut buffer)?;
    if read == 0 {
        return Ok((Vec::new(), start));
    }
    buffer.truncate(read);

    let consumed = if buffer.last() == Some(&b'\n') {
        buffer.len()
    } else {
        match buffer.iter().rposition(|byte| *byte == b'\n') {
            Some(index) => index + 1,
            None => return Ok((Vec::new(), start)),
        }
    };

    let text = String::from_utf8_lossy(&buffer[..consumed]);
    let mut lines: Vec<String> = text.lines().map(|line| line.to_string()).collect();
    if lines.len() > max_lines {
        lines = lines.split_off(lines.len() - max_lines);
    }
    Ok((lines, start + consumed as u64))
}

fn numbered(path: &Path, index: usize) -> PathBuf {
    let name = path
        .file_name()
        .and_then(|value| value.to_str())
        .unwrap_or("log");
    path.with_file_name(format!("{name}.{index}"))
}
