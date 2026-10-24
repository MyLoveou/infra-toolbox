# myloveou-infra-system

跨平台系统和多 GPU 信息查询工具。重点不是简单列出显卡，而是区分：

```text
active_display  → 哪个 GPU 在驱动显示器
active_render   → 哪个 GPU 是 OpenGL / Vulkan 默认渲染器
active_compute  → 哪个 GPU 正在跑计算任务
```

Optimus / PRIME / 混合显卡下，这三者可能不是同一个 GPU。

## 安装

```powershell
.\install-infra.ps1 -Feature system -Version v0.4.2
```

或源码安装：

```bash
pip install -e packages/infra-system
```

基础包不依赖 `psutil` 或 `torch`，只调用系统原生接口和可选命令。

## 使用

```bash
# 系统信息 + GPU
infra-system info

# JSON
infra-system info --json

# 只查 GPU
infra-system gpu
infra-system gpu --json

# 深度模式：额外查询 glxinfo / prime-select / switcherooctl
infra-system gpu --deep

# 检查本机可用探针
infra-system doctor
```

## 输出示例

```json
{
  "schema_version": "1.0",
  "platform": "win32",
  "adapters": [
    {
      "id": "PCI\\VEN_10DE...",
      "vendor": "nvidia",
      "name": "NVIDIA GeForce RTX 5070",
      "kind": "discrete",
      "memory_total": 12820938752,
      "memory_used": 3438280704,
      "driver": "610.88",
      "display_connected": true,
      "utilization": 5.0,
      "temperature": 33.0,
      "source": "nvidia-smi",
      "confidence": "high"
    },
    {
      "id": "PCI\\VEN_8086...",
      "vendor": "intel",
      "name": "Intel(R) Graphics",
      "kind": "integrated",
      "display_connected": true,
      "source": "Win32_VideoController",
      "confidence": "medium"
    }
  ],
  "active": {
    "display": {
      "id": "PCI\\VEN_10DE...",
      "source": "EnumDisplayDevices",
      "confidence": "high"
    },
    "render": {
      "id": null,
      "source": null,
      "confidence": "low"
    },
    "compute": {
      "id": "PCI\\VEN_10DE...",
      "source": "nvidia-smi pmon",
      "confidence": "high"
    }
  },
  "hybrid": {
    "supported": true,
    "automatic_switching": null,
    "policy": null
  }
}
```

## 平台策略

### Windows

- `Win32_VideoController`：显卡列表、驱动、显存初值
- `EnumDisplayDevicesW`：当前显示器由哪块 GPU 驱动
- `nvidia-smi`：NVIDIA 显存、驱动、利用率、温度
- `nvidia-smi --query-compute-apps`：NVIDIA 计算进程

Windows 的 `AdapterRAM` 对大显存不可靠，NVIDIA 会使用 `nvidia-smi` 覆盖。

### Linux

- `lspci -Dnnk`：GPU、驱动
- `/sys/class/drm`：连接状态、`boot_vga`、电源状态
- `glxinfo -B`：OpenGL renderer
- `nvidia-smi` / `rocm-smi`：厂商信息
- `prime-select` / `switcherooctl`：混合显卡策略

### macOS

- `system_profiler SPDisplaysDataType -json`
- `spdisplays_online`：是否驱动显示
- `spdisplays_automatic_graphics_switching`：自动切换支持

## 重要限制

- 没有跨平台统一的“当前 GPU” API。
- `active_display`、`active_render`、`active_compute` 分开返回。
- 查不到就返回 `null`，不根据顺序猜测。
- 每个结果带 `source` 和 `confidence`。
- Windows 的 `AdapterRAM` 可能不准确。
- Linux 的 `glxinfo` / `switcherooctl` 需要额外安装。
- macOS 的自动切换是系统策略，不能精确到某个应用的实时 GPU。
- 默认不输出 MAC、序列号等设备标识。

## 后续

- per-process GPU 使用率
- USB / 摄像头 / 音频设备
- `watch` 实时模式
- 与 `infra-watermark`、`infra-audio` 共享 GPU 检测结果
