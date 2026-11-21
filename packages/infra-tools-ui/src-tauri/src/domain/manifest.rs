use std::path::{Path, PathBuf};

use serde::Deserialize;

use super::errors::{Error, Result};
use super::models::{Artifact, LaunchSpec, Service, Tool};

pub const SCHEMA_VERSION: i64 = 1;
pub const MANIFEST_NAME: &str = "tools.toml";
pub const MANIFEST_ENV: &str = "INFRA_TOOLS_MANIFEST";
pub const DEFAULT_TOOLS_ROOT: &str = ".tools";

const KINDS: [&str; 4] = ["desktop-gui", "web-ui", "cli", "service"];
const STATUSES: [&str; 2] = ["active", "planned"];
const ARCHIVES: [&str; 3] = ["zip", "tar.gz", "none"];

#[derive(Debug, Clone)]
pub struct Manifest {
    pub path: PathBuf,
    pub tools_root: PathBuf,
    pub tools: Vec<Tool>,
}

impl Manifest {
    pub fn tool(&self, id: &str) -> Result<&Tool> {
        self.tools.iter().find(|tool| tool.id == id).ok_or_else(|| {
            let known = self
                .tools
                .iter()
                .map(|tool| tool.id.as_str())
                .collect::<Vec<_>>()
                .join(", ");
            Error::Manifest(format!("unknown tool: {id} (known: {known})"))
        })
    }
}

#[derive(Deserialize)]
struct RawManifest {
    schema_version: Option<i64>,
    tools_root: Option<String>,
    #[serde(default)]
    tool: Vec<RawTool>,
}

#[derive(Deserialize)]
struct RawTool {
    id: Option<String>,
    title: Option<String>,
    kind: Option<String>,
    status: Option<String>,
    version: Option<String>,
    license: Option<String>,
    redistribute: Option<bool>,
    homepage: Option<String>,
    provides: Option<Vec<String>>,
    consumed_by: Option<Vec<String>>,
    notes: Option<String>,
    service: Option<RawService>,
    launch: Option<RawLaunch>,
    #[serde(default)]
    artifact: Vec<RawArtifact>,
}

#[derive(Deserialize)]
struct RawService {
    port: Option<i64>,
    health: Option<String>,
    api_base: Option<String>,
    requires_api_key: Option<bool>,
    ui_url: Option<String>,
}

#[derive(Deserialize)]
struct RawLaunch {
    window_title: Option<String>,
}

#[derive(Deserialize)]
struct RawArtifact {
    platform: Option<String>,
    url: Option<String>,
    archive: Option<String>,
    size: Option<i64>,
    sha256: Option<String>,
    exe: Option<String>,
}

pub fn find_manifest(start: Option<&Path>) -> Result<PathBuf> {
    if let Ok(value) = std::env::var(MANIFEST_ENV) {
        let candidate = PathBuf::from(value);
        if !candidate.is_file() {
            return Err(Error::Manifest(format!(
                "{MANIFEST_ENV} points to a missing file: {}",
                candidate.display()
            )));
        }
        return Ok(candidate);
    }

    let mut current = match start {
        Some(path) => path.to_path_buf(),
        None => std::env::current_dir()?,
    };
    loop {
        let candidate = current.join(MANIFEST_NAME);
        if candidate.is_file() {
            return Ok(candidate);
        }
        if !current.pop() {
            break;
        }
    }
    Err(Error::Manifest(format!(
        "no {MANIFEST_NAME} found; pass --manifest or set {MANIFEST_ENV}"
    )))
}

pub fn load(path: &Path) -> Result<Manifest> {
    let text = std::fs::read_to_string(path)
        .map_err(|error| Error::Manifest(format!("cannot read {}: {error}", path.display())))?;
    let raw: RawManifest = toml::from_str(&text)
        .map_err(|error| Error::Manifest(format!("invalid TOML in {}: {error}", path.display())))?;
    parse(raw, path)
}

fn parse(raw: RawManifest, path: &Path) -> Result<Manifest> {
    let mut problems = Vec::new();

    if raw.schema_version != Some(SCHEMA_VERSION) {
        problems.push(format!(
            "schema_version must be {SCHEMA_VERSION} (got {:?})",
            raw.schema_version
        ));
    }

    let root_text = raw.tools_root.unwrap_or_else(|| DEFAULT_TOOLS_ROOT.to_string());
    if root_text.trim().is_empty() {
        problems.push("tools_root must be a non-empty string".to_string());
    }
    let base = path.parent().unwrap_or(Path::new("."));
    let tools_root = normalize(base.join(&root_text));

    let mut tools = Vec::new();
    let mut seen = Vec::new();
    for (index, item) in raw.tool.into_iter().enumerate() {
        match parse_tool(item, index, &mut seen, &mut problems) {
            Some(tool) => tools.push(tool),
            None => continue,
        }
    }

    if !problems.is_empty() {
        return Err(Error::Manifest(problems.join("\n")));
    }

    Ok(Manifest {
        path: normalize(path.to_path_buf()),
        tools_root,
        tools,
    })
}

fn parse_tool(
    raw: RawTool,
    index: usize,
    seen: &mut Vec<String>,
    problems: &mut Vec<String>,
) -> Option<Tool> {
    let id = required(raw.id, &format!("tool[{index}]"), "id", problems)?;
    let scope = format!("tool[{id}]");

    if !valid_id(&id) {
        problems.push(format!("{scope}.id must match [a-z0-9][a-z0-9._-]*"));
    }
    if seen.contains(&id) {
        problems.push(format!("duplicate tool id: {id}"));
    }
    seen.push(id.clone());

    let title = required(raw.title, &scope, "title", problems)?;
    let kind = required(raw.kind, &scope, "kind", problems)?;
    if !KINDS.contains(&kind.as_str()) {
        problems.push(format!("{scope}.kind must be one of: {}", KINDS.join(", ")));
    }

    let status = raw.status.unwrap_or_else(|| "active".to_string());
    if !STATUSES.contains(&status.as_str()) {
        problems.push(format!(
            "{scope}.status must be one of: {}",
            STATUSES.join(", ")
        ));
    }

    let version = raw.version.unwrap_or_default();
    if status == "active" && version.trim().is_empty() {
        problems.push(format!("{scope}.version is required when status is active"));
    }

    let license = required(raw.license, &scope, "license", problems)?;

    let redistribute = match raw.redistribute {
        Some(value) => value,
        None => {
            problems.push(format!("{scope}.redistribute is required"));
            false
        }
    };

    let service = parse_service(raw.service, &scope, problems);
    let launch = parse_launch(raw.launch, &scope, problems);
    let artifacts = parse_artifacts(raw.artifact, &scope, problems);

    Some(Tool {
        id,
        title,
        kind,
        status,
        version,
        license,
        redistribute,
        homepage: raw.homepage.unwrap_or_default(),
        provides: raw.provides.unwrap_or_default(),
        consumed_by: raw.consumed_by.unwrap_or_default(),
        notes: raw.notes.unwrap_or_default(),
        service,
        launch,
        artifacts,
    })
}

fn parse_service(raw: Option<RawService>, scope: &str, problems: &mut Vec<String>) -> Service {
    let Some(raw) = raw else {
        return Service::default();
    };
    let inner = format!("{scope}.service");

    let port = match raw.port {
        Some(value) if (1..=65535).contains(&value) => Some(value as u16),
        Some(value) => {
            problems.push(format!("{inner}.port must be between 1 and 65535 (got {value})"));
            None
        }
        None => None,
    };

    let health = raw.health.unwrap_or_default();
    if !health.is_empty() && !starts_http(&health) {
        problems.push(format!("{inner}.health must be an http(s) URL"));
    }

    let api_base = raw.api_base.unwrap_or_default();
    if !api_base.is_empty() && !starts_http(&api_base) {
        problems.push(format!("{inner}.api_base must be an http(s) URL"));
    }

    let ui_url = raw.ui_url.unwrap_or_default();
    if !ui_url.is_empty() && !is_loopback_url(&ui_url) {
        problems.push(format!(
            "{inner}.ui_url must point at 127.0.0.1, ::1 or localhost"
        ));
    }

    Service {
        port,
        health,
        api_base,
        requires_api_key: raw.requires_api_key.unwrap_or(false),
        ui_url,
    }
}

fn parse_launch(raw: Option<RawLaunch>, _scope: &str, _problems: &mut Vec<String>) -> LaunchSpec {
    LaunchSpec {
        window_title: raw.and_then(|item| item.window_title).unwrap_or_default(),
    }
}

fn parse_artifacts(raw: Vec<RawArtifact>, scope: &str, problems: &mut Vec<String>) -> Vec<Artifact> {
    let mut artifacts = Vec::new();
    let mut seen: Vec<String> = Vec::new();

    for (index, item) in raw.into_iter().enumerate() {
        let inner = format!("{scope}.artifact[{index}]");
        let platform = match item.platform {
            Some(value) if !value.trim().is_empty() => value,
            _ => {
                problems.push(format!("{inner}.platform must not be empty"));
                continue;
            }
        };
        if seen.contains(&platform) {
            problems.push(format!("duplicate artifact platform: {platform}"));
        }
        seen.push(platform.clone());

        let url = item.url.unwrap_or_default();
        if !url.is_empty() && !url.starts_with("https://") {
            problems.push(format!("{inner}.url must use https"));
        }

        let archive = item.archive.unwrap_or_else(|| "zip".to_string());
        if !ARCHIVES.contains(&archive.as_str()) {
            problems.push(format!(
                "{inner}.archive must be one of: {}",
                ARCHIVES.join(", ")
            ));
        }

        let size = match item.size {
            Some(value) if value >= 0 => value as u64,
            Some(value) => {
                problems.push(format!("{inner}.size must be >= 0 (got {value})"));
                0
            }
            None => 0,
        };

        let sha256 = item.sha256.unwrap_or_default();
        if !sha256.is_empty() && !valid_sha256(&sha256) {
            problems.push(format!(
                "{inner}.sha256 must be 64 lowercase hex characters"
            ));
        }

        artifacts.push(Artifact {
            platform,
            url,
            archive,
            size,
            sha256,
            exe: item.exe.unwrap_or_default(),
        });
    }

    artifacts
}

fn required(
    value: Option<String>,
    scope: &str,
    key: &str,
    problems: &mut Vec<String>,
) -> Option<String> {
    match value {
        Some(text) if !text.trim().is_empty() => Some(text),
        _ => {
            problems.push(format!("{scope}.{key} must not be empty"));
            None
        }
    }
}

fn valid_id(value: &str) -> bool {
    let mut chars = value.chars();
    match chars.next() {
        Some(first) if first.is_ascii_lowercase() || first.is_ascii_digit() => {}
        _ => return false,
    }
    value
        .chars()
        .all(|ch| ch.is_ascii_lowercase() || ch.is_ascii_digit() || matches!(ch, '.' | '_' | '-'))
}

fn valid_sha256(value: &str) -> bool {
    value.len() == 64
        && value
            .chars()
            .all(|ch| ch.is_ascii_digit() || ('a'..='f').contains(&ch))
}

fn starts_http(value: &str) -> bool {
    value.starts_with("http://") || value.starts_with("https://")
}

pub fn is_loopback_url(url: &str) -> bool {
    if !starts_http(url) {
        return false;
    }
    let rest = url.split("://").nth(1).unwrap_or("");
    let authority = rest.split('/').next().unwrap_or("");
    let host = if let Some(stripped) = authority.strip_prefix('[') {
        stripped.split(']').next().unwrap_or("")
    } else {
        authority.split(':').next().unwrap_or("")
    };
    matches!(host, "127.0.0.1" | "localhost" | "::1")
}

fn normalize(path: PathBuf) -> PathBuf {
    let canonical = path.canonicalize().unwrap_or(path);
    if let Some(text) = canonical.to_str() {
        if let Some(stripped) = text.strip_prefix(r"\\?\") {
            return PathBuf::from(stripped);
        }
    }
    canonical
}
