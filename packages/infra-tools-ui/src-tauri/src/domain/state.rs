use serde::Serialize;
use serde_json::{json, Value};
use std::collections::HashSet;

use super::endpoint;
use super::health::port_open;
use super::layout::{find_executable, installation_dir, is_installed};
use super::logs::log_path;
use super::manifest::Manifest;
use super::models::Tool;
use super::process;

pub const OUTPUT_SCHEMA: &str = "1.0";

#[derive(Debug, Clone, Serialize)]
pub struct Finding {
    pub tool: String,
    pub level: &'static str,
    pub message: String,
}

pub fn tool_payload(manifest: &Manifest, tool: &Tool, platform: &str, served: bool) -> Value {
    let artifact = tool.artifact_for(platform);
    let executable = find_executable(manifest, tool, platform);
    let installed = is_installed(manifest, tool, platform);
    let service_running = tool.service.port.map(port_open);
    let ready = service_running.unwrap_or(false) || served;
    let endpoint = endpoint::view(tool, ready);
    let run = if tool.kind == "web-ui" {
        json!({
            "tool": tool.id,
            "running": served,
            "pid": Value::Null,
            "port": tool.service.port,
            "url": tool.service.ui_url,
        })
    } else {
        process::status(manifest, tool, tool.service.port)
    };

    let mut base = serde_json::to_value(tool).unwrap_or_else(|_| json!({}));
    if let Value::Object(map) = &mut base {
        map.insert("platform".to_string(), json!(platform));
        map.insert(
            "artifact".to_string(),
            artifact
                .map(|item| serde_json::to_value(item).unwrap_or(Value::Null))
                .unwrap_or(Value::Null),
        );
        map.insert("installed".to_string(), json!(installed));
        map.insert(
            "install_dir".to_string(),
            json!(installation_dir(manifest, tool).display().to_string()),
        );
        map.insert(
            "executable".to_string(),
            executable
                .map(|path| json!(path.display().to_string()))
                .unwrap_or(Value::Null),
        );
        map.insert(
            "service_running".to_string(),
            json!(service_running.unwrap_or(false) || served),
        );
        map.insert("served".to_string(), json!(served));
        map.insert(
            "endpoint".to_string(),
            serde_json::to_value(endpoint).unwrap_or(Value::Null),
        );
        map.insert(
            "log_path".to_string(),
            json!(log_path(manifest, tool).display().to_string()),
        );
        map.insert("run".to_string(), run.clone());
    }
    base
}

pub fn collect_findings(manifest: &Manifest, platform: &str) -> Vec<Finding> {
    let mut findings = Vec::new();
    for tool in &manifest.tools {
        if tool.status == "planned" {
            findings.push(Finding {
                tool: tool.id.clone(),
                level: "warn",
                message: "status is planned; install unavailable".to_string(),
            });
        } else {
            match tool.artifact_for(platform) {
                None => findings.push(Finding {
                    tool: tool.id.clone(),
                    level: "error",
                    message: format!("no artifact for {platform}"),
                }),
                Some(artifact) => {
                    if artifact.sha256.is_empty() {
                        findings.push(Finding {
                            tool: tool.id.clone(),
                            level: "warn",
                            message: "sha256 not pinned; install must be refused".to_string(),
                        });
                    }
                    if artifact.size == 0 {
                        findings.push(Finding {
                            tool: tool.id.clone(),
                            level: "warn",
                            message: "size not recorded".to_string(),
                        });
                    }
                    if tool.kind == "desktop-gui" && artifact.exe.is_empty() {
                        findings.push(Finding {
                            tool: tool.id.clone(),
                            level: "error",
                            message: "desktop-gui requires exe".to_string(),
                        });
                    }
                    if tool.kind == "web-ui" && !artifact.exe.is_empty() {
                        findings.push(Finding {
                            tool: tool.id.clone(),
                            level: "error",
                            message: "web-ui must not declare exe".to_string(),
                        });
                    }
                }
            }

            if is_installed(manifest, tool, platform) {
                findings.push(Finding {
                    tool: tool.id.clone(),
                    level: "ok",
                    message: "installed".to_string(),
                });
            } else {
                findings.push(Finding {
                    tool: tool.id.clone(),
                    level: "warn",
                    message: "not installed".to_string(),
                });
            }
        }

        if tool.kind == "web-ui" {
            if tool.service.ui_url.trim().is_empty() {
                findings.push(Finding {
                    tool: tool.id.clone(),
                    level: "error",
                    message: "web-ui requires service.ui_url".to_string(),
                });
            }
            if tool.service.port.is_none() {
                findings.push(Finding {
                    tool: tool.id.clone(),
                    level: "error",
                    message: "web-ui requires service.port".to_string(),
                });
            }
        }

        if let Some(port) = tool.service.port {
            findings.push(Finding {
                tool: tool.id.clone(),
                level: "info",
                message: format!(
                    "service 127.0.0.1:{port} {}",
                    if port_open(port) {
                        "reachable"
                    } else {
                        "not reachable"
                    }
                ),
            });
        }
    }
    findings
}

pub fn snapshot(manifest: &Manifest, platform: &str, served: &HashSet<String>) -> Value {
    let tools: Vec<Value> = manifest
        .tools
        .iter()
        .map(|tool| tool_payload(manifest, tool, platform, served.contains(&tool.id)))
        .collect();

    let findings = collect_findings(manifest, platform);
    let errors = findings.iter().filter(|item| item.level == "error").count();
    let warnings = findings.iter().filter(|item| item.level == "warn").count();

    json!({
        "schema_version": OUTPUT_SCHEMA,
        "platform": platform,
        "manifest": manifest.path.display().to_string(),
        "tools_root": manifest.tools_root.display().to_string(),
        "tools": tools,
        "findings": findings,
        "summary": { "errors": errors, "warnings": warnings },
    })
}
