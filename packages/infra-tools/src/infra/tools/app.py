"""桌面启动器：原生窗口，复用 infra.tools 的清单、安装与进程管理。

窗口只做展示和转发，安装/启动/停止全部走 infra.tools 里的同一份实现，
所以 CLI 与窗口不会出现两套行为。
"""

from __future__ import annotations

import os
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox
from typing import Any

from .install import install_tool
from .layout import installation_dir
from .manifest import Manifest, find_manifest, load_manifest
from .platforms import current_platform
from .process import launch, status, stop
from .state import collect_findings, tool_payload

BG = "#0b1018"
PANEL = "#111a28"
BORDER = "#243149"
TEXT = "#e8eefc"
MUTED = "#8fa0bd"
ACCENT = "#60a5fa"
GREEN = "#4ade80"
YELLOW = "#fbbf24"
RED = "#f87171"
BUTTON_BG = "#1a2537"
BUTTON_HOVER = "#22304a"

UI_FONT = "Microsoft YaHei UI"
MONO_FONT = "Consolas"


class ToolCard:
    """一张工具卡：状态标签一次性建好，之后只改文字和颜色。"""

    def __init__(self, parent: tk.Widget, tool: Any, app: LauncherApp) -> None:
        self.tool = tool
        self.app = app

        self.frame = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        self.frame.pack(fill="x", padx=18, pady=(0, 12))

        self.accent = tk.Frame(self.frame, bg=BORDER, width=4)
        self.accent.pack(side="left", fill="y")

        body = tk.Frame(self.frame, bg=PANEL)
        body.pack(side="left", fill="both", expand=True, padx=16, pady=14)
        body.columnconfigure(0, weight=1)

        head = tk.Frame(body, bg=PANEL)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)

        tk.Label(head, text=tool.title, bg=PANEL, fg=TEXT, font=(UI_FONT, 12, "bold"), anchor="w").grid(
            row=0, column=0, sticky="w"
        )
        self.subtitle = tk.Label(
            head, text=f"{tool.id} · v{tool.version or '—'}", bg=PANEL, fg=MUTED, font=(UI_FONT, 9), anchor="w"
        )
        self.subtitle.grid(row=1, column=0, sticky="w")

        self.badges = tk.Frame(head, bg=PANEL)
        self.badges.grid(row=0, column=1, rowspan=2, sticky="e")
        self.badge_widgets: dict[str, tk.Label] = {}
        for key in ("kind", "status", "installed", "pinned"):
            label = tk.Label(
                self.badges,
                text="",
                bg=PANEL,
                fg=MUTED,
                font=(UI_FONT, 8),
                padx=8,
                pady=1,
                highlightthickness=1,
                highlightbackground=BORDER,
            )
            label.pack(side="left", padx=(6, 0))
            self.badge_widgets[key] = label

        details = tk.Frame(body, bg=PANEL)
        details.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        details.columnconfigure(1, weight=1)
        self.values: dict[str, tk.Label] = {}
        for index, key in enumerate(("service", "artifact", "location", "process")):
            tk.Label(
                details, text=key, bg=PANEL, fg=MUTED, font=(UI_FONT, 9), width=9, anchor="w"
            ).grid(row=index, column=0, sticky="w", pady=1)
            value = tk.Label(details, text="-", bg=PANEL, fg=TEXT, font=(MONO_FONT, 9), anchor="w")
            value.grid(row=index, column=1, sticky="w", pady=1)
            self.values[key] = value

        self.progress = tk.Canvas(body, height=3, bg=PANEL, highlightthickness=0)
        self.progress.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self.progress_bar = self.progress.create_rectangle(0, 0, 0, 3, fill=ACCENT, width=0)
        self.progress_text = tk.Label(body, text="", bg=PANEL, fg=MUTED, font=(UI_FONT, 8), anchor="w")
        self.progress_text.grid(row=3, column=0, sticky="w")

        actions = tk.Frame(body, bg=PANEL)
        actions.grid(row=4, column=0, sticky="w", pady=(10, 0))
        self.buttons: dict[str, tk.Button] = {}
        for key, text, command in (
            ("install", "安装", lambda: app.install(tool)),
            ("start", "启动", lambda: app.start(tool)),
            ("stop", "停止", lambda: app.stop_tool(tool)),
            ("folder", "打开目录", lambda: app.open_folder(tool)),
            ("home", "主页", lambda: app.open_home(tool)),
        ):
            button = _flat_button(actions, text, command)
            button.pack(side="left", padx=(0, 8))
            self.buttons[key] = button

    def update(self, payload: dict[str, Any], run: dict[str, Any], busy: bool) -> None:
        tool = self.tool
        installed = bool(payload["installed"])
        running = bool(run["running"])
        service_running = bool(payload.get("service_running"))
        artifact = payload.get("artifact")

        self.accent.configure(bg=GREEN if running else (ACCENT if installed else BORDER))
        self._badge("kind", tool.kind, MUTED, BORDER)
        planned = tool.status != "active"
        self._badge("status", tool.status, YELLOW if planned else GREEN, "#5f4a17" if planned else "#245c3f")
        self._badge(
            "installed",
            "installed" if installed else "not installed",
            GREEN if installed else YELLOW,
            "#245c3f" if installed else "#5f4a17",
        )
        pinned = bool(artifact and artifact.get("sha256"))
        self._badge(
            "pinned",
            "pinned" if pinned else "unpinned",
            GREEN if pinned else YELLOW,
            "#245c3f" if pinned else "#5f4a17",
        )

        port = tool.service.port
        dot = "● " if service_running else "○ "
        self.values["service"].configure(
            text=f"{dot}127.0.0.1:{port}" if port else "—",
            fg=GREEN if service_running else MUTED,
        )

        if artifact:
            size = (artifact.get("size") or 0) / 1024 / 1024
            digest = (artifact.get("sha256") or "")[:12]
            self.values["artifact"].configure(
                text=f"{artifact.get('archive')} · {size:.1f} MB · {digest or 'sha256 未固定'}"
            )
        else:
            self.values["artifact"].configure(text="当前平台无产物", fg=YELLOW)

        self.values["location"].configure(text=str(installation_dir(self.app.manifest, tool)))

        if running:
            minutes = int((run.get("uptime_seconds") or 0) // 60)
            self.values["process"].configure(text=f"运行中 · pid {run['pid']} · {minutes} 分钟", fg=GREEN)
        else:
            self.values["process"].configure(text="未运行", fg=MUTED)

        self.buttons["install"].configure(
            state="normal" if (not installed and not planned and not busy) else "disabled"
        )
        self.buttons["start"].configure(
            state="normal" if (installed and not running and not busy) else "disabled"
        )
        self.buttons["stop"].configure(state="normal" if running else "disabled")
        self.buttons["folder"].configure(state="normal" if installed else "disabled")
        self.buttons["home"].configure(state="normal" if tool.homepage else "disabled")

    def set_progress(self, fraction: float | None, text: str) -> None:
        width = max(self.progress.winfo_width(), 1)
        if fraction is None:
            self.progress.coords(self.progress_bar, 0, 0, 0, 3)
            self.progress.itemconfigure(self.progress_bar, fill=ACCENT)
        else:
            self.progress.coords(self.progress_bar, 0, 0, int(width * fraction), 3)
            self.progress.itemconfigure(self.progress_bar, fill=ACCENT if fraction < 1 else GREEN)
        self.progress_text.configure(text=text)

    def _badge(self, key: str, text: str, color: str, border: str) -> None:
        label = self.badge_widgets[key]
        label.configure(text=text, fg=color, highlightbackground=border)


def _flat_button(parent: tk.Widget, text: str, command: Any) -> tk.Button:
    button = tk.Button(
        parent,
        text=text,
        command=command,
        bg=BUTTON_BG,
        fg=TEXT,
        activebackground=BUTTON_HOVER,
        activeforeground=TEXT,
        disabledforeground="#4d5b73",
        relief="flat",
        bd=0,
        padx=12,
        pady=4,
        font=(UI_FONT, 9),
        cursor="hand2",
        highlightthickness=0,
    )
    return button


class LauncherApp(tk.Tk):
    """启动器主窗口。"""

    def __init__(self, manifest: Manifest) -> None:
        super().__init__()
        self.manifest = manifest
        self.platform = current_platform()
        self.cards: dict[str, ToolCard] = {}
        self.busy: set[str] = set()
        self.events: queue.Queue[tuple[Any, ...]] = queue.Queue()

        self.title("infra launcher")
        self.configure(bg=BG)
        self.geometry("980x660")
        self.minsize(860, 560)

        self._build()
        self._log(f"清单 {manifest.path}")
        self._log(f"平台 {self.platform}")
        findings = collect_findings(manifest, self.platform)
        errors = sum(1 for item in findings if item["level"] == "error")
        warnings = sum(1 for item in findings if item["level"] == "warn")
        self.summary.configure(text=f"{len(manifest.tools)} 个工具 · {errors} error · {warnings} warn")

        self.after(200, self._tick)

    def _build(self) -> None:
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=18, pady=(18, 12))
        header.columnconfigure(0, weight=1)

        tk.Label(header, text="infra launcher", bg=BG, fg=TEXT, font=(UI_FONT, 16, "bold")).grid(
            row=0, column=0, sticky="w"
        )
        tk.Label(
            header, text="外部工具 · 安装与启动", bg=BG, fg=MUTED, font=(UI_FONT, 9)
        ).grid(row=1, column=0, sticky="w")
        self.summary = tk.Label(header, text="-", bg=BG, fg=MUTED, font=(UI_FONT, 9))
        self.summary.grid(row=0, column=1, rowspan=2, sticky="e")

        self.cards_frame = tk.Frame(self, bg=BG)
        self.cards_frame.pack(fill="x", padx=0)

        for tool in self.manifest.tools:
            self.cards[tool.id] = ToolCard(self.cards_frame, tool, self)

        log_frame = tk.Frame(self, bg=BG)
        log_frame.pack(fill="both", expand=True, padx=18, pady=(6, 16))
        tk.Label(log_frame, text="日志", bg=BG, fg=MUTED, font=(UI_FONT, 9), anchor="w").pack(
            fill="x"
        )
        self.log = tk.Text(
            log_frame,
            bg=PANEL,
            fg=TEXT,
            insertbackground=TEXT,
            font=(MONO_FONT, 9),
            relief="flat",
            height=8,
            wrap="word",
            padx=10,
            pady=8,
        )
        self.log.pack(fill="both", expand=True)
        self.log.configure(state="disabled")

    def install(self, tool: Any) -> None:
        if tool.id in self.busy:
            return
        self.busy.add(tool.id)
        card = self.cards[tool.id]
        card.set_progress(0.0, "准备下载…")
        self._log(f"{tool.id}: 开始安装")
        threading.Thread(target=self._install_worker, args=(tool,), daemon=True).start()

    def _install_worker(self, tool: Any) -> None:
        try:
            install_tool(
                self.manifest,
                tool,
                self.platform,
                on_progress=lambda stage, done, total: self.events.put(
                    ("progress", tool.id, stage, done, total)
                ),
            )
        except Exception as error:
            self.events.put(("done", tool.id, str(error)))
            return
        self.events.put(("done", tool.id, None))

    def start(self, tool: Any) -> None:
        try:
            state = launch(self.manifest, tool, self.platform)
        except Exception as error:
            self._log(f"{tool.id}: 启动失败 —— {error}")
            return
        self._log(f"{tool.id}: 已启动 pid {state.pid}")
        if tool.service.port:
            self._log(f"{tool.id}: 本地 API 需在工具设置里开启一次，端口 {tool.service.port}")
        self._log(f"{tool.id}: 若窗口迟迟不出现，检查系统安全策略是否拦截了该程序")

    def stop_tool(self, tool: Any) -> None:
        killed = stop(self.manifest, tool)
        self._log(f"{tool.id}: " + ("已停止" if killed else "没有在运行的进程"))

    def open_folder(self, tool: Any) -> None:
        path = installation_dir(self.manifest, tool)
        if path.is_dir():
            os.startfile(str(path))

    def open_home(self, tool: Any) -> None:
        if tool.homepage:
            os.startfile(tool.homepage)

    def _tick(self) -> None:
        self._drain_events()
        self.refresh()
        self.after(1200, self._tick)

    def _drain_events(self) -> None:
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                return
            kind = event[0]
            if kind == "log":
                self._log(str(event[1]))
            elif kind == "progress":
                _, tool_id, stage, done, total = event
                card = self.cards.get(tool_id)
                if card is None:
                    continue
                if stage == "download" and total:
                    fraction = min(1.0, done / total)
                    card.set_progress(
                        fraction,
                        f"下载 {done / 1024 / 1024:.1f} / {total / 1024 / 1024:.1f} MB"
                        f"（{fraction * 100:.0f}%）",
                    )
                else:
                    card.set_progress(None, stage)
            elif kind == "done":
                _, tool_id, error = event
                self.busy.discard(tool_id)
                card = self.cards.get(tool_id)
                if card is not None:
                    card.set_progress(None, "")
                self._log(f"{tool_id}: 安装完成" if error is None else f"{tool_id}: 安装失败 —— {error}")

    def refresh(self) -> None:
        for tool in self.manifest.tools:
            card = self.cards[tool.id]
            payload = tool_payload(self.manifest, tool, self.platform)
            run = status(self.manifest, tool, tool.service.port)
            card.update(payload, run, tool.id in self.busy)

    def _log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", f"{time.strftime('%H:%M:%S')}  {text}\n")
        self.log.see("end")
        self.log.configure(state="disabled")


def main(manifest_path: str | None = None) -> int:
    """入口：定位清单并打开窗口。"""
    try:
        manifest = load_manifest(find_manifest(manifest_path))
    except Exception as error:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("infra launcher", f"无法读取工具清单：\n{error}")
        root.destroy()
        return 3

    app = LauncherApp(manifest)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
