use std::fs::{self, File};
use std::io::{Read, Write};
use std::path::{Component, Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use flate2::read::GzDecoder;
use sha2::{Digest, Sha256};

use super::errors::{Error, Result};
use super::layout::{find_executable, installation_dir, is_installed};
use super::manifest::Manifest;
use super::models::Tool;

const CHUNK: usize = 256 * 1024;

pub fn install(
    manifest: &Manifest,
    tool: &Tool,
    platform: &str,
    force: bool,
    progress: &mut dyn FnMut(&str, u64, u64),
) -> Result<PathBuf> {
    if tool.status != "active" {
        return Err(Error::Tool(format!(
            "{} is {}; install unavailable",
            tool.id, tool.status
        )));
    }

    let artifact = tool
        .artifact_for(platform)
        .ok_or_else(|| Error::Tool(format!("{} has no artifact for {platform}", tool.id)))?
        .clone();

    if artifact.sha256.is_empty() {
        return Err(Error::Tool(format!(
            "{} has no pinned sha256; refusing to install",
            tool.id
        )));
    }
    if artifact.url.is_empty() {
        return Err(Error::Tool(format!("{} artifact has no url", tool.id)));
    }

    let target = installation_dir(manifest, tool);
    if !force && is_installed(manifest, tool, platform) {
        progress("already installed", 0, 0);
        return Ok(target);
    }

    let parent = target
        .parent()
        .map(Path::to_path_buf)
        .unwrap_or_else(|| manifest.tools_root.clone());
    fs::create_dir_all(&parent)?;
    let staging = parent.join(format!(".staging-{}", unique_suffix()));
    let _ = fs::remove_dir_all(&staging);
    fs::create_dir_all(&staging)?;

    let result = (|| -> Result<PathBuf> {
        let archive = staging.join(format!("payload.{}", suffix(&artifact.archive)));
        download(&artifact.url, &archive, artifact.size, progress)?;
        progress("checksum", 0, 0);
        let digest = sha256_of(&archive)?;
        if digest != artifact.sha256 {
            return Err(Error::Tool(format!(
                "sha256 mismatch for {}: expected {}, got {}",
                tool.id, artifact.sha256, digest
            )));
        }

        let root = staging.join("root");
        fs::create_dir_all(&root)?;
        extract(&archive, &root, &artifact.archive)?;
        progress("extracted", 0, 0);

        if target.exists() {
            fs::remove_dir_all(&target)?;
        }
        fs::rename(&root, &target).map_err(|error| {
            Error::Io(std::io::Error::new(
                error.kind(),
                format!("cannot move into {}: {error}", target.display()),
            ))
        })?;
        Ok(target.clone())
    })();

    let _ = fs::remove_dir_all(&staging);
    let target = result?;

    if !artifact.exe.is_empty() && find_executable(manifest, tool, platform).is_none() {
        return Err(Error::Tool(format!(
            "{} installed but {} was not found",
            tool.id, artifact.exe
        )));
    }
    Ok(target)
}

pub fn download(
    url: &str,
    destination: &Path,
    expected_size: u64,
    progress: &mut dyn FnMut(&str, u64, u64),
) -> Result<()> {
    let response = agent()
        .get(url)
        .call()
        .map_err(|error| Error::Network(error.to_string()))?;

    let total = response
        .header("Content-Length")
        .and_then(|value| value.parse::<u64>().ok())
        .filter(|value| *value > 0)
        .unwrap_or(expected_size);

    let mut reader = response.into_reader();
    let mut file = File::create(destination)?;
    let mut buffer = vec![0u8; CHUNK];
    let mut done: u64 = 0;

    loop {
        let read = reader.read(&mut buffer)?;
        if read == 0 {
            break;
        }
        file.write_all(&buffer[..read])?;
        done += read as u64;
        progress("download", done, total);
    }
    file.flush()?;

    if expected_size > 0 {
        let actual = file.metadata()?.len();
        if actual != expected_size {
            return Err(Error::Tool(format!(
                "size mismatch: expected {expected_size}, got {actual}"
            )));
        }
    }
    Ok(())
}

/// 下载用 agent：带代理与超时。国内直连 GitHub 通常只有几 KB/s，必须走系统代理。
fn agent() -> ureq::Agent {
    let mut builder = ureq::AgentBuilder::new()
        .user_agent("infra-tools/1.0")
        .timeout_connect(Duration::from_secs(20))
        .timeout_read(Duration::from_secs(120))
        .timeout_write(Duration::from_secs(30));
    if let Some(address) = configured_proxy() {
        if let Ok(proxy) = ureq::Proxy::new(&address) {
            builder = builder.proxy(proxy);
        }
    }
    builder.build()
}

fn configured_proxy() -> Option<String> {
    for key in [
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
    ] {
        if let Ok(value) = std::env::var(key) {
            let text = value.trim().to_string();
            if !text.is_empty() {
                return Some(text);
            }
        }
    }
    #[cfg(windows)]
    {
        wininet_proxy()
    }
    #[cfg(not(windows))]
    {
        None
    }
}

/// 读 Windows 的「Internet 选项」代理；curl 与浏览器会自动用它，ureq 不会。
#[cfg(windows)]
fn wininet_proxy() -> Option<String> {
    use std::os::windows::process::CommandExt;
    let output = std::process::Command::new("reg")
        .args([
            "query",
            r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ])
        .creation_flags(0x0800_0000)
        .output()
        .ok()?;
    parse_wininet(&String::from_utf8_lossy(&output.stdout))
}

fn parse_wininet(text: &str) -> Option<String> {
    let mut enabled = false;
    let mut server = String::new();
    for line in text.lines() {
        let fields: Vec<&str> = line.split_whitespace().collect();
        if fields.len() < 3 {
            continue;
        }
        match fields[0] {
            "ProxyEnable" => {
                let value = fields[2].trim_start_matches("0x");
                enabled = u32::from_str_radix(value, 16).unwrap_or(0) != 0;
            }
            "ProxyServer" => server = fields[2..].join(""),
            _ => {}
        }
    }
    if !enabled || server.is_empty() {
        return None;
    }
    let pick = |scheme: &str| -> Option<String> {
        server
            .split(';')
            .find_map(|pair| pair.strip_prefix(scheme).map(|value| value.trim().to_string()))
    };
    pick("https=")
        .or_else(|| pick("http="))
        .or_else(|| Some(server.trim().to_string()))
}

pub fn sha256_of(path: &Path) -> Result<String> {    let mut file = File::open(path)?;
    let mut hasher = Sha256::new();
    let mut buffer = vec![0u8; CHUNK];
    loop {
        let read = file.read(&mut buffer)?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read]);
    }
    Ok(to_hex(&hasher.finalize()))
}

pub fn extract(archive: &Path, destination: &Path, kind: &str) -> Result<()> {
    match kind {
        "zip" => extract_zip(archive, destination),
        "tar.gz" => extract_tar(archive, destination),
        "none" => {
            let name = archive
                .file_name()
                .map(PathBuf::from)
                .unwrap_or_else(|| PathBuf::from("payload"));
            fs::copy(archive, destination.join(name))?;
            Ok(())
        }
        other => Err(Error::Tool(format!("unsupported archive: {other}"))),
    }
}

fn extract_zip(archive: &Path, destination: &Path) -> Result<()> {
    let file = File::open(archive)?;
    let mut bundle = zip::ZipArchive::new(file)
        .map_err(|error| Error::Tool(format!("cannot open zip: {error}")))?;

    for index in 0..bundle.len() {
        let mut entry = bundle
            .by_index(index)
            .map_err(|error| Error::Tool(format!("cannot read zip entry: {error}")))?;
        let Some(relative) = entry.enclosed_name() else {
            return Err(Error::Tool(format!(
                "unsafe archive member: {}",
                entry.name()
            )));
        };
        let target = destination.join(&relative);
        if entry.is_dir() {
            fs::create_dir_all(&target)?;
            continue;
        }
        if let Some(parent) = target.parent() {
            fs::create_dir_all(parent)?;
        }
        let mut output = File::create(&target)?;
        std::io::copy(&mut entry, &mut output)?;
    }
    Ok(())
}

fn extract_tar(archive: &Path, destination: &Path) -> Result<()> {
    let file = File::open(archive)?;
    let mut bundle = tar::Archive::new(GzDecoder::new(file));

    for entry in bundle
        .entries()
        .map_err(|error| Error::Tool(format!("cannot read tar: {error}")))?
    {
        let mut entry = entry.map_err(|error| Error::Tool(format!("bad tar entry: {error}")))?;
        let path = entry
            .path()
            .map_err(|error| Error::Tool(format!("bad tar path: {error}")))?
            .to_path_buf();
        let Some(target) = safe_join(destination, &path) else {
            return Err(Error::Tool(format!(
                "unsafe archive member: {}",
                path.display()
            )));
        };
        let kind = entry.header().entry_type();
        if kind.is_dir() {
            fs::create_dir_all(&target)?;
            continue;
        }
        if !kind.is_file() {
            continue;
        }
        if let Some(parent) = target.parent() {
            fs::create_dir_all(parent)?;
        }
        let mut output = File::create(&target)?;
        std::io::copy(&mut entry, &mut output)?;
    }
    Ok(())
}

fn safe_join(base: &Path, member: &Path) -> Option<PathBuf> {
    if member.is_absolute() {
        return None;
    }
    let mut target = base.to_path_buf();
    for component in member.components() {
        match component {
            Component::Normal(part) => target.push(part),
            Component::CurDir => {}
            _ => return None,
        }
    }
    Some(target)
}

fn to_hex(bytes: &[u8]) -> String {
    let mut text = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        text.push_str(&format!("{byte:02x}"));
    }
    text
}

fn suffix(kind: &str) -> &'static str {
    match kind {
        "tar.gz" => "tar.gz",
        "zip" => "zip",
        _ => "bin",
    }
}

fn unique_suffix() -> String {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|value| value.as_nanos())
        .unwrap_or(0);
    format!("{:x}{:x}", nanos, std::process::id())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wininet_prefers_https_entry() {
        let sample = "HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings\n    ProxyEnable    REG_DWORD    0x1\n    ProxyServer    REG_SZ    http=127.0.0.1:7890;https=127.0.0.1:7890\n";
        assert_eq!(parse_wininet(sample), Some("127.0.0.1:7890".to_string()));
    }

    #[test]
    fn wininet_honours_disable_and_plain_server() {
        let disabled = "    ProxyEnable    REG_DWORD    0x0\n    ProxyServer    REG_SZ    127.0.0.1:7890\n";
        assert_eq!(parse_wininet(disabled), None);
        let plain = "    ProxyEnable    REG_DWORD    0x1\n    ProxyServer    REG_SZ    127.0.0.1:1080\n";
        assert_eq!(parse_wininet(plain), Some("127.0.0.1:1080".to_string()));
    }
}