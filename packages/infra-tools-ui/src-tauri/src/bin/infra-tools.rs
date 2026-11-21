use std::path::PathBuf;
use std::process::ExitCode;

use infra_tools::domain::manifest::{self, Manifest};
use infra_tools::domain::models::Tool;
use infra_tools::domain::{install, layout, platforms, process, state};

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.is_empty() {
        print_help();
        return ExitCode::from(2);
    }

    let manifest_path = match manifest::find_manifest(None) {
        Ok(path) => path,
        Err(error) => {
            eprintln!("[tools] {error}");
            return ExitCode::from(3);
        }
    };
    let manifest = match manifest::load(&manifest_path) {
        Ok(manifest) => manifest,
        Err(error) => {
            eprintln!("[tools] {error}");
            return ExitCode::from(3);
        }
    };

    let platform = platforms::current();
    let command = args[0].as_str();

    let result = match command {
        "list" => list(&manifest, &platform),
        "status" => with_tool(&args, &manifest, |tool| status(&manifest, tool, &platform)),
        "install" => with_tool(&args, &manifest, |tool| {
            install_tool(&manifest, tool, &platform, args.iter().any(|item| item == "--force"))
        }),
        "run" => with_tool(&args, &manifest, |tool| run(&manifest, tool, &platform)),
        "stop" => with_tool(&args, &manifest, |tool| {
            let stopped = process::stop(&manifest, tool);
            println!("{}: {}", tool.id, if stopped { "stopped" } else { "not running" });
            true
        }),
        "doctor" => doctor(&manifest, &platform),
        "serve" => {
            let port = args
                .iter()
                .position(|item| item == "--port")
                .and_then(|index| args.get(index + 1))
                .and_then(|value| value.parse::<u16>().ok())
                .unwrap_or(0);
            let token = args
                .iter()
                .position(|item| item == "--token")
                .and_then(|index| args.get(index + 1))
                .cloned()
                .unwrap_or_else(|| "dev-token".to_string());
            serve(manifest, platform, port, token)
        }
        _ => {
            print_help();
            false
        }
    };

    if result {
        ExitCode::SUCCESS
    } else {
        ExitCode::FAILURE
    }
}

fn with_tool(
    args: &[String],
    manifest: &Manifest,
    action: impl Fn(&Tool) -> bool,
) -> bool {
    let Some(id) = args.get(1) else {
        eprintln!("[tools] missing tool id");
        return false;
    };
    match manifest.tool(id) {
        Ok(tool) => action(tool),
        Err(error) => {
            eprintln!("[tools] {error}");
            false
        }
    }
}

fn list(manifest: &Manifest, platform: &str) -> bool {
    println!("platform: {platform}");
    println!("manifest: {}", manifest.path.display());
    println!();
    println!("{:<12} {:<8} {:<12} {:<8} installed", "id", "version", "kind", "status");
    for tool in &manifest.tools {
        println!(
            "{:<12} {:<8} {:<12} {:<8} {}",
            tool.id,
            if tool.version.is_empty() { "-" } else { &tool.version },
            tool.kind,
            tool.status,
            if layout::is_installed(manifest, tool, platform) {
                "yes"
            } else {
                "no"
            }
        );
    }
    true
}

fn status(manifest: &Manifest, tool: &Tool, platform: &str) -> bool {
    let value = process::status(manifest, tool, tool.service.port);
    let running = value.get("running").and_then(|item| item.as_bool()).unwrap_or(false);
    if running {
        let pid = value.get("pid").and_then(|item| item.as_u64()).unwrap_or(0);
        println!("{}: running, pid {pid}", tool.id);
    } else {
        println!("{}: not running", tool.id);
    }
    if let Some(port) = tool.service.port {
        println!(
            "{}: service 127.0.0.1:{port} {}",
            tool.id,
            if infra_tools::domain::health::port_open(port) {
                "up"
            } else {
                "down"
            }
        );
    }
    match layout::find_executable(manifest, tool, platform) {
        Some(path) => println!("{}: executable {}", tool.id, path.display()),
        None => println!("{}: not installed", tool.id),
    }
    true
}

fn install_tool(manifest: &Manifest, tool: &Tool, platform: &str, force: bool) -> bool {
    let mut last = 0u64;
    let mut progress = |stage: &str, done: u64, total: u64| {
        if stage == "download" {
            let percent = (done * 100).checked_div(total).unwrap_or(0);
            if percent != last {
                last = percent;
                eprint!("\r[tools] downloading {percent:3}%");
            }
        } else {
            eprint!("\r[tools] {stage:<28}");
        }
    };

    match install::install(manifest, tool, platform, force, &mut progress) {
        Ok(path) => {
            eprintln!();
            println!("[tools] installed {} {} -> {}", tool.id, tool.version, path.display());
            true
        }
        Err(error) => {
            eprintln!();
            eprintln!("[tools] {error}");
            false
        }
    }
}

fn run(manifest: &Manifest, tool: &Tool, platform: &str) -> bool {
    if tool.kind == "web-ui" {
        return serve_web(manifest, tool, platform);
    }
    match process::launch(manifest, tool, platform) {
        Ok(state) => {
            println!("[tools] {} running, pid {}", tool.id, state.pid);
            true
        }
        Err(error) => {
            eprintln!("[tools] {error}");
            false
        }
    }
}

fn serve_web(manifest: &Manifest, tool: &Tool, platform: &str) -> bool {
    let Some(port) = tool.service.port else {
        eprintln!("[tools] {} has no service.port", tool.id);
        return false;
    };
    if !layout::is_installed(manifest, tool, platform) {
        eprintln!("[tools] {} is not installed", tool.id);
        return false;
    }
    let root = layout::installation_dir(manifest, tool);
    match infra_tools::domain::webserver::start(root, port) {
        Ok(handle) => {
            println!(
                "[tools] serving {} on http://127.0.0.1:{}/  (Ctrl+C to stop)",
                tool.id, handle.port
            );
            loop {
                std::thread::sleep(std::time::Duration::from_secs(3600));
            }
        }
        Err(error) => {
            eprintln!("[tools] {error}");
            false
        }
    }
}

fn doctor(manifest: &Manifest, platform: &str) -> bool {
    let findings = state::collect_findings(manifest, platform);
    let mut errors = 0;
    for finding in &findings {
        if finding.level == "error" {
            errors += 1;
        }
        println!("{:>6} {:<12} {}", finding.level, finding.tool, finding.message);
    }
    errors == 0
}

fn serve(manifest: Manifest, platform: String, port: u16, token: String) -> bool {
    let session = std::sync::Arc::new(infra_tools::server::Session::new(manifest, token, platform));
    match infra_tools::server::serve(session, port) {
        Ok((api, events)) => {
            println!("{{\"event\":\"listening\",\"port\":{api},\"events\":{events}}}");
            loop {
                std::thread::sleep(std::time::Duration::from_secs(60));
            }
        }
        Err(error) => {
            eprintln!("[tools] cannot serve: {error}");
            false
        }
    }
}

fn print_help() {
    println!("infra-tools <command> [args]");
    println!("  list                列出清单里的工具");
    println!("  status <id>         查看运行状态");
    println!("  install <id> [--force]  下载并安装");
    println!("  run <id>            启动");
    println!("  stop <id>           停止");
    println!("  doctor              校验清单与安装状态");
}

#[allow(dead_code)]
fn unused(_path: PathBuf) {}
