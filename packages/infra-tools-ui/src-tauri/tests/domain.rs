use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use infra_tools::domain::endpoint;
use infra_tools::domain::layout;
use infra_tools::domain::logs;
use infra_tools::domain::manifest;
use infra_tools::domain::models::Tool;
use infra_tools::domain::platforms;

const SAMPLE: &str = r#"
schema_version = 1
tools_root = "tools"

[[tool]]
id = "demo"
title = "Demo"
kind = "web-ui"
status = "active"
version = "1.0.0"
license = "MIT"
redistribute = false

[tool.service]
port = 8188
health = "http://127.0.0.1:8188/health"
ui_url = "http://127.0.0.1:8188/"

[[tool.artifact]]
platform = "windows-x64"
url = "https://example.com/demo.zip"
archive = "zip"
size = 10
sha256 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
exe = "demo.exe"
"#;

fn temp_dir(tag: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|value| value.as_nanos())
        .unwrap_or(0);
    let path = std::env::temp_dir().join(format!("infra-rs-{tag}-{nanos}"));
    fs::create_dir_all(&path).expect("temp dir");
    path
}

fn write_manifest(dir: &Path, text: &str) -> PathBuf {
    let path = dir.join("tools.toml");
    fs::write(&path, text).expect("write manifest");
    path
}

fn demo_tool(manifest: &manifest::Manifest) -> Tool {
    manifest.tools.first().expect("one tool").clone()
}

#[test]
fn parses_manifest_and_service() {
    let dir = temp_dir("parse");
    let path = write_manifest(&dir, SAMPLE);
    let loaded = manifest::load(&path).expect("load");

    assert_eq!(loaded.tools.len(), 1);
    let tool = demo_tool(&loaded);
    assert_eq!(tool.id, "demo");
    assert_eq!(tool.service.port, Some(8188));
    assert_eq!(tool.service.ui_url, "http://127.0.0.1:8188/");
}

#[test]
fn rejects_duplicate_ids() {
    let dir = temp_dir("dupe");
    let doubled = SAMPLE.replace("schema_version = 1\ntools_root = \"tools\"\n", "");
    let text = format!(
        "schema_version = 1\ntools_root = \"tools\"\n{doubled}\n{doubled}"
    );
    let path = write_manifest(&dir, &text);

    let error = manifest::load(&path).expect_err("must reject");
    assert!(error.to_string().contains("duplicate tool id"));
}

#[test]
fn rejects_non_loopback_ui_url() {
    let dir = temp_dir("url");
    let text = SAMPLE.replace("http://127.0.0.1:8188/", "https://example.com/");
    let path = write_manifest(&dir, &text);

    let error = manifest::load(&path).expect_err("must reject");
    assert!(error.to_string().contains("ui_url must point at"));
}

#[test]
fn endpoint_view_marks_ready() {
    let dir = temp_dir("endpoint");
    let path = write_manifest(&dir, SAMPLE);
    let loaded = manifest::load(&path).expect("load");
    let tool = demo_tool(&loaded);

    let view = endpoint::view(&tool, true);
    assert_eq!(view.kind, "web");
    assert!(view.ready);
    assert_eq!(view.url, "http://127.0.0.1:8188/");
}

#[test]
fn finds_executable_recursively() {
    let dir = temp_dir("layout");
    let path = write_manifest(&dir, SAMPLE);
    let loaded = manifest::load(&path).expect("load");
    let tool = demo_tool(&loaded);
    let platform = platforms::current();

    let target = layout::installation_dir(&loaded, &tool);
    fs::create_dir_all(target.join("bin")).expect("dirs");
    fs::write(target.join("bin").join("demo.exe"), b"x").expect("exe");

    let found = layout::find_executable(&loaded, &tool, &platform).expect("found");
    assert!(found.ends_with("demo.exe"));
    assert!(layout::is_installed(&loaded, &tool, &platform));
}

#[test]
fn tail_reads_complete_lines_only() {
    let dir = temp_dir("tail");
    let path = dir.join("demo.log");
    fs::write(&path, b"one\ntwo\npart").expect("write");

    let (lines, offset) = logs::tail(&path, 0, 500, 65536).expect("tail");
    assert_eq!(lines, vec!["one", "two"]);
    assert_eq!(offset, 8);

    let mut file = fs::OpenOptions::new().append(true).open(&path).expect("open");
    file.write_all(b"\nthree\n").expect("append");

    let (lines, offset) = logs::tail(&path, offset, 500, 65536).expect("tail");
    assert_eq!(lines, vec!["part", "three"]);
    assert_eq!(offset, 19);
}

#[test]
fn rotate_keeps_three_generations() {
    let dir = temp_dir("rotate");
    let path = dir.join("demo.log");
    for _ in 0..4 {
        fs::write(&path, b"generation\n").expect("write");
        logs::rotate(&path, 1, 3).expect("rotate");
    }
    assert!(!path.exists());
    for index in 1..=3 {
        assert!(dir.join(format!("demo.log.{index}")).exists());
    }
    assert!(!dir.join("demo.log.4").exists());
}

#[test]
fn clear_truncates_file() {
    let dir = temp_dir("clear");
    let path = dir.join("demo.log");
    fs::write(&path, b"data\n").expect("write");

    logs::clear(&path).expect("clear");
    assert!(path.exists());
    assert_eq!(fs::metadata(&path).expect("meta").len(), 0);
}
