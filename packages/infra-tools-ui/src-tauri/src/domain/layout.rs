use std::collections::VecDeque;
use std::path::{Path, PathBuf};

use super::manifest::Manifest;
use super::models::Tool;

pub fn installation_dir(manifest: &Manifest, tool: &Tool) -> PathBuf {
    let version = if tool.version.is_empty() {
        "unversioned"
    } else {
        tool.version.as_str()
    };
    manifest.tools_root.join(&tool.id).join(version)
}

pub fn find_executable(manifest: &Manifest, tool: &Tool, platform: &str) -> Option<PathBuf> {
    let artifact = tool.artifact_for(platform)?;
    if artifact.exe.is_empty() {
        return None;
    }
    let base = installation_dir(manifest, tool);
    if !base.is_dir() {
        return None;
    }
    find_file(&base, &artifact.exe)
}

pub fn is_installed(manifest: &Manifest, tool: &Tool, platform: &str) -> bool {
    match tool.artifact_for(platform) {
        Some(artifact) if !artifact.exe.is_empty() => {
            find_executable(manifest, tool, platform).is_some()
        }
        Some(_) if tool.kind == "web-ui" => {
            installation_dir(manifest, tool).join("index.html").is_file()
        }
        _ => installation_dir(manifest, tool).is_dir(),
    }
}

fn find_file(base: &Path, name: &str) -> Option<PathBuf> {
    let direct = base.join(name);
    if direct.is_file() {
        return Some(direct);
    }

    let mut queue: VecDeque<PathBuf> = VecDeque::new();
    queue.push_back(base.to_path_buf());
    while let Some(directory) = queue.pop_front() {
        let Ok(entries) = std::fs::read_dir(&directory) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() {
                queue.push_back(path);
            } else if path
                .file_name()
                .and_then(|value| value.to_str())
                .is_some_and(|value| value.eq_ignore_ascii_case(name))
            {
                return Some(path);
            }
        }
    }
    None
}
