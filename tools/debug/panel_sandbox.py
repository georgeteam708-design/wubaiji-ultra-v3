"""Isolated Single-Panel Launcher ("Storybook for Qt Panels").

Boots ANY single registered `wubaiji.ui.panels.*` panel inside a lightweight Warm-Ivory
sandbox window with an injected `ApplicationContext`, master QSS stylesheet, light brand icon,
Win11 light chrome, and a collapsible Live Telemetry Dock (DMX Universe 1 active channels,
EventBus tail, and Playback/Interlock controls) — without booting `MainWindow`.

Usage:
    python -m tools.debug.panel_sandbox --list
    python -m tools.debug.panel_sandbox programmer
    python -m tools.debug.panel_sandbox topview --project path/to/show.dmxt
    python -m tools.debug.panel_sandbox dispatch --check-boot
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import deque
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from wubaiji.app import build_runtime_context, discover_and_register_panels
from wubaiji.ui.shell.registry import WorkspaceRegistry


def list_registered_panels(*, ctx: Any | None = None) -> list[tuple[str, str, bool]]:
    """Headlessly discover all registered panels -> `[(panel_id, title, has_widget), ...]`."""
    owned_ctx = ctx is None
    runtime_ctx = build_runtime_context() if ctx is None else ctx
    try:
        registry = WorkspaceRegistry()
        discover_and_register_panels(registry, runtime_ctx)
        return [
            (spec.panel_id, spec.title, registry.has_plugin_widget(spec.panel_id))
            for spec in sorted(registry.list_specs(), key=lambda s: s.panel_id)
        ]
    finally:
        if owned_ctx and hasattr(runtime_ctx, "close"):
            runtime_ctx.close()


def _build_telemetry_dock(ctx: Any, parent: Any) -> Any:
    """Create a lightweight Warm-Ivory live telemetry dock (ZERO inline QSS)."""
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import (
        QDockWidget,
        QHBoxLayout,
        QLabel,
        QPlainTextEdit,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )

    from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

    dock = QDockWidget("Sandbox Telemetry", parent)
    dock.setObjectName("sandbox_telemetry_dock")
    dock.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea | Qt.DockWidgetArea.BottomDockWidgetArea)

    body = QWidget(dock)
    set_widget_semantic_props(body, role="panel", repolish=False)
    vbox = QVBoxLayout(body)
    vbox.setContentsMargins(8, 8, 8, 8)
    vbox.setSpacing(6)

    ctrl_row = QHBoxLayout()
    btn_play = QPushButton("Play", body)
    btn_stop = QPushButton("Stop", body)
    btn_arm = QPushButton("Arm", body)
    btn_bo = QPushButton("Blackout", body)
    for btn in (btn_play, btn_stop, btn_arm, btn_bo):
        set_widget_semantic_props(btn, role="pill", density="compact", repolish=False)
        ctrl_row.addWidget(btn)
    vbox.addLayout(ctrl_row)

    status_lbl = QLabel("DMX U1 active: 0 | Events: 0", body)
    set_widget_semantic_props(status_lbl, role="status", repolish=False)
    vbox.addWidget(status_lbl)

    log_view = QPlainTextEdit(body)
    log_view.setReadOnly(True)
    log_view.setPlaceholderText("Live EventBus & DMX telemetry...")
    vbox.addWidget(log_view, 1)

    recent_events: deque[str] = deque(maxlen=40)

    def _on_play() -> None:
        playback = getattr(ctx, "playback", None)
        if playback is not None and hasattr(playback, "play"):
            playback.play()
        recent_events.append("[sandbox] playback.play()")

    def _on_stop() -> None:
        playback = getattr(ctx, "playback", None)
        if playback is not None and hasattr(playback, "stop"):
            playback.stop()
        recent_events.append("[sandbox] playback.stop()")

    def _on_arm() -> None:
        mixer = getattr(ctx, "mixer", None)
        if mixer is not None and hasattr(mixer, "arm_interlock"):
            mixer.arm_interlock()
        recent_events.append("[sandbox] mixer.arm_interlock()")

    def _on_blackout() -> None:
        mixer = getattr(ctx, "mixer", None)
        if mixer is not None and hasattr(mixer, "trigger_blackout"):
            mixer.trigger_blackout("sandbox")
        recent_events.append("[sandbox] mixer.trigger_blackout()")

    btn_play.clicked.connect(_on_play)
    btn_stop.clicked.connect(_on_stop)
    btn_arm.clicked.connect(_on_arm)
    btn_bo.clicked.connect(_on_blackout)

    def _refresh() -> None:
        mixer = getattr(ctx, "mixer", None)
        active_ch = 0
        if mixer is not None and hasattr(mixer, "snapshot_universe"):
            snap = mixer.snapshot_universe(1)
            active_ch = sum(1 for b in snap if b > 0)
        events_obj = getattr(ctx, "events", None)
        pub_count = len(getattr(events_obj, "published", ())) if events_obj is not None else 0
        status_lbl.setText(f"DMX U1 active: {active_ch}/512 | Published: {pub_count}")
        if recent_events:
            log_view.setPlainText("\n".join(recent_events))

    timer = QTimer(dock)
    timer.setInterval(250)
    timer.timeout.connect(_refresh)
    timer.start()
    dock.setWidget(body)
    return dock


def launch_panel_sandbox(
    panel_id: str,
    *,
    project_path: Path | None = None,
    theme: str = "warm_ivory",
    dpi_percent: float = 100.0,
    width: int = 1080,
    height: int = 720,
    check_boot: bool = False,
) -> int:
    """Launch a single registered panel in an isolated Warm-Ivory sandbox window."""
    if check_boot and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMainWindow

    from wubaiji.ui.shell.win32_chrome import apply_win11_light_chrome, set_windows_app_id
    from wubaiji.ui.theme.fonts import build_editor_ivory_palette, install_brand_fonts
    from wubaiji.ui.theme.icons import load_app_icon
    from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

    ctx = build_runtime_context()
    try:
        if project_path is not None and project_path.is_file():
            session = getattr(ctx, "session", None)
            if session is not None and hasattr(session, "open_file"):
                session.open_file(str(project_path))

        registry = WorkspaceRegistry()
        discover_and_register_panels(registry, ctx)
        if registry.get_spec(panel_id) is None and registry.get_panel(panel_id) is None:
            known = ", ".join(s.panel_id for s in sorted(registry.list_specs(), key=lambda s: s.panel_id))
            sys.stderr.write(f"Unknown panel_id {panel_id!r}. Available: {known}\n")
            return 2

        set_windows_app_id()
        existing = QApplication.instance()
        app = existing if isinstance(existing, QApplication) else QApplication(sys.argv[:1])
        app.setStyle("Fusion")
        app.setPalette(build_editor_ivory_palette())
        install_brand_fonts(app, settings=getattr(ctx, "settings", None))
        icon = load_app_icon()
        if not icon.isNull():
            app.setWindowIcon(icon)
        apply_master_stylesheet(app, variant=theme, dpi_percent=dpi_percent)

        win = QMainWindow()
        spec = registry.get_spec(panel_id)
        title = spec.title if spec is not None else panel_id
        win.setWindowTitle(f"雾白纪 ULTRA Sandbox — {title} ({panel_id})")
        if not icon.isNull():
            win.setWindowIcon(icon)

        widget = registry.create_panel_widget(panel_id, ctx, parent=win)
        win.setCentralWidget(widget)
        telemetry_dock = _build_telemetry_dock(ctx, win)
        win.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, telemetry_dock)
        win.resize(width, height)

        if check_boot:
            win.show()
            app.processEvents()
            ok = widget is not None and win.centralWidget() is widget
            win.close()
            app.processEvents()
            return 0 if ok else 3

        win.show()
        apply_win11_light_chrome(win)
        return int(app.exec())
    finally:
        if hasattr(ctx, "close"):
            ctx.close()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.debug.panel_sandbox",
        description="Launch any single Wubaiji ULTRA panel in an isolated Warm-Ivory sandbox.",
    )
    parser.add_argument("panel_id", nargs="?", default="", help="Registered panel_id (e.g. programmer, topview)")
    parser.add_argument("--list", action="store_true", help="List all registered panel IDs headlessly and exit")
    parser.add_argument("--project", type=Path, default=None, help="Optional .dmxt/.depence project to load")
    parser.add_argument("--theme", choices=("warm_ivory", "rhine_dark"), default="warm_ivory")
    parser.add_argument("--dpi", type=float, default=100.0, help="DPI percentage (100 / 150 / 200)")
    parser.add_argument("--width", type=int, default=1080)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--check-boot", action="store_true", help="Create panel, render 1 tick, teardown and exit")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(list(argv) if argv is not None else None)
    if args.list:
        rows = list_registered_panels()
        sys.stdout.write(f"{'PANEL ID':<24} {'WIDGET':<8} {'TITLE'}\n")
        sys.stdout.write("-" * 64 + "\n")
        for pid, title, has_widget in rows:
            sys.stdout.write(f"{pid:<24} {'ready' if has_widget else 'stub':<8} {title}\n")
        return 0
    if not args.panel_id:
        sys.stderr.write("Error: specify <panel_id> or pass --list.\n")
        return 2
    return launch_panel_sandbox(
        args.panel_id,
        project_path=args.project,
        theme=args.theme,
        dpi_percent=args.dpi,
        width=args.width,
        height=args.height,
        check_boot=bool(args.check_boot),
    )


if __name__ == "__main__":
    raise SystemExit(main())
