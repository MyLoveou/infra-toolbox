from __future__ import annotations

from infra.system.gpu import (
    _kind_from_text,
    _match_adapter,
    _vendor_from_pnp,
    parse_lspci,
    parse_macos_profiler,
    parse_nvidia_csv,
)
from infra.system.models import GpuAdapter, GpuInfo
from infra.system.system import format_bytes


def test_nvidia_csv_parser() -> None:
    rows = parse_nvidia_csv(
        "0, GPU-abc, NVIDIA RTX 5070, 00000000:01:00.0, 12288, 512, 7, 33, 610.88, Enabled"
    )

    assert rows[0]["name"] == "NVIDIA RTX 5070"
    assert rows[0]["memory_total"] == 12288 * 1024**2
    assert rows[0]["memory_used"] == 512 * 1024**2
    assert rows[0]["display_active"] == "Enabled"


def test_lspci_parser() -> None:
    text = """0000:00:02.0 VGA compatible controller: Intel Corporation Raptor Lake-P [Iris Xe Graphics] (rev 04)
	Kernel driver in use: i915
0000:01:00.0 3D controller: NVIDIA Corporation AD107M [GeForce RTX 4060 Max-Q] (rev a1)
	Kernel driver in use: nvidia
"""

    rows = parse_lspci(text)

    assert rows[0]["pci"] == "0000:00:02.0"
    assert rows[0]["name"].startswith("Intel Corporation Raptor Lake-P")
    assert rows[0]["driver"] == "i915"
    assert rows[1]["driver"] == "nvidia"


def test_macos_profiler_parser() -> None:
    data = {
        "SPDisplaysDataType": [
            {
                "spdisplays_ndrvs": [
                    {
                        "spdisplays_name": "Apple M3 Pro",
                        "spdisplays_vram": "18 GB",
                        "spdisplays_online": "spdisplays_yes",
                    },
                    {
                        "spdisplays_name": "AMD Radeon Pro 5500M",
                        "spdisplays_vram": "4 GB",
                        "spdisplays_online": "spdisplays_no",
                    },
                ]
            }
        ]
    }

    adapters = parse_macos_profiler(data)

    assert adapters[0].kind == "integrated"
    assert adapters[0].memory_total == 18 * 1024**3
    assert adapters[0].display_connected is True
    assert adapters[1].kind == "discrete"


def test_adapter_matching_and_vendor() -> None:
    adapters = [
        GpuAdapter(id="a", name="Intel(R) Graphics", vendor="intel", kind="integrated"),
        GpuAdapter(id="b", name="NVIDIA GeForce RTX 5070", vendor="nvidia", kind="discrete"),
    ]

    assert _match_adapter(adapters, "NVIDIA GeForce RTX 5070").id == "b"
    assert _vendor_from_pnp(r"PCI\VEN_10DE&DEV_2F04") == "nvidia"
    assert _kind_from_text("Intel(R) UHD Graphics") == "integrated"
    assert _kind_from_text("NVIDIA GeForce RTX 5070") == "discrete"


def test_gpu_info_schema_and_format_bytes() -> None:
    info = GpuInfo(adapters=[GpuAdapter(id="a", name="GPU")], platform="test")
    payload = info.to_dict()

    assert payload["schema_version"] == "1.0"
    assert payload["adapters"][0]["name"] == "GPU"
    assert format_bytes(1024**3) == "1.0 GB"
