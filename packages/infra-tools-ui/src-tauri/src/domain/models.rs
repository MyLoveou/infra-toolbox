use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Artifact {
    pub platform: String,
    #[serde(default)]
    pub url: String,
    #[serde(default = "default_archive")]
    pub archive: String,
    #[serde(default)]
    pub size: u64,
    #[serde(default)]
    pub sha256: String,
    #[serde(default)]
    pub exe: String,
}

fn default_archive() -> String {
    "zip".to_string()
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Service {
    #[serde(default)]
    pub port: Option<u16>,
    #[serde(default)]
    pub health: String,
    #[serde(default)]
    pub api_base: String,
    #[serde(default)]
    pub requires_api_key: bool,
    #[serde(default)]
    pub ui_url: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct LaunchSpec {
    #[serde(default)]
    pub window_title: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Tool {
    pub id: String,
    pub title: String,
    pub kind: String,
    pub status: String,
    pub version: String,
    pub license: String,
    pub redistribute: bool,
    #[serde(default)]
    pub homepage: String,
    #[serde(default)]
    pub provides: Vec<String>,
    #[serde(default)]
    pub consumed_by: Vec<String>,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub service: Service,
    #[serde(default)]
    pub launch: LaunchSpec,
    #[serde(default)]
    pub artifacts: Vec<Artifact>,
}

impl Tool {
    pub fn artifact_for(&self, platform: &str) -> Option<&Artifact> {
        self.artifacts
            .iter()
            .find(|artifact| artifact.platform == platform)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RunState {
    pub tool: String,
    pub pid: u32,
    pub started_at: String,
    pub exe: String,
    #[serde(default)]
    pub log_path: String,
    #[serde(default)]
    pub started_epoch: u64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Endpoint {
    pub url: String,
    pub ready: bool,
    pub kind: &'static str,
}
