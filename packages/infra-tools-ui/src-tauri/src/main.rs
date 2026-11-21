#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use infra_tools::domain::manifest::{self, Manifest};
use infra_tools::domain::platforms;
use infra_tools::server::{self, Session};

fn empty_manifest() -> Manifest {
    let mut path = std::env::current_dir().unwrap_or_default();
    path.push(manifest::MANIFEST_NAME);
    Manifest {
        path,
        tools_root: std::env::current_dir()
            .unwrap_or_default()
            .join(manifest::DEFAULT_TOOLS_ROOT),
        tools: Vec::new(),
    }
}

fn random_token() -> String {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|value| value.as_nanos())
        .unwrap_or(0);
    format!("{:x}{:x}", nanos, std::process::id())
}

fn main() {
    let manifest = match manifest::find_manifest(None).and_then(|path| manifest::load(&path)) {
        Ok(manifest) => manifest,
        Err(error) => {
            eprintln!("[launcher] {error}");
            empty_manifest()
        }
    };

    let token = random_token();
    let session = Arc::new(Session::new(manifest, token.clone(), platforms::current()));
    let (port, events_port) = match server::serve(session, 0) {
        Ok(ports) => ports,
        Err(error) => {
            eprintln!("[launcher] cannot start local API: {error}");
            return;
        }
    };

    let script = format!(
        "window.__INFRA__ = {{ base: 'http://127.0.0.1:{port}', events: 'http://127.0.0.1:{events_port}', token: '{token}' }};"
    );

    tauri::Builder::default()
        .setup(move |app| {
            let window = tauri::WebviewWindowBuilder::new(app, "main", tauri::WebviewUrl::default())
                .title("infra launcher")
                .inner_size(1200.0, 760.0)
                .min_inner_size(1000.0, 620.0)
                .decorations(false)
                .transparent(true)
                .shadow(false)
                .initialization_script(&script)
                .build()?;
            #[cfg(windows)]
            apply_rounded_corners(&window);
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("failed to run infra launcher");
}

#[cfg(windows)]
fn apply_rounded_corners(window: &tauri::WebviewWindow) {
    use std::ffi::c_void;

    #[link(name = "dwmapi")]
    extern "system" {
        fn DwmSetWindowAttribute(
            hwnd: isize,
            attribute: u32,
            value: *const c_void,
            size: u32,
        ) -> i32;
    }

    let Ok(handle) = window.hwnd() else {
        return;
    };
    let preference: i32 = 2;
    unsafe {
        DwmSetWindowAttribute(
            handle.0 as isize,
            33,
            &preference as *const i32 as *const c_void,
            std::mem::size_of::<i32>() as u32,
        );
    }
}
