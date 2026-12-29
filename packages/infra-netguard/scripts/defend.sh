#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PKG_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

needs_root=1
for arg in "$@"; do
  case "$arg" in
    -h|--help|--dry-run) needs_root=0 ;;
  esac
done
if [[ "${needs_root}" -eq 1 && "$(id -u)" -ne 0 ]]; then
  echo "infra-netguard defend 需要 root 权限（写入 Nginx 配置并 reload）。请用 sudo 运行。" >&2
  exit 1
fi

if [[ -n "${PYTHON:-}" ]]; then
  PY="${PYTHON}"
elif command -v python3 >/dev/null 2>&1; then
  PY="python3"
elif command -v python >/dev/null 2>&1; then
  PY="python"
else
  echo "未找到 python3；请设置 PYTHON=/path/to/python。" >&2
  exit 1
fi

if command -v infra-netguard >/dev/null 2>&1; then
  exec infra-netguard defend "$@"
fi

export PYTHONPATH="${PKG_ROOT}/src${PYTHONPATH:+:${PYTHONPATH}}"
exec "${PY}" -m infra.netguard defend "$@"
