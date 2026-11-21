//! infra-tools 的 Rust 实现：清单、安装、日志、进程、状态与本地 API。
//!
//! 与 Python 版保持同一套清单契约与 HTTP 契约，便于窗口与 CLI 共用，
//! 也便于在迁移期逐条对照测试。

pub mod domain;
pub mod server;

pub use domain::{errors, health, install, layout, logs, manifest, models, process, state};
