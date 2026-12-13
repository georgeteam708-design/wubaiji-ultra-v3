"""Multi-mode CLI entrypoint and composition bootstrap for Wubaiji ULTRA.

Supported modes:
- Default desktop GUI (`wubaiji`)
- `--fountain3d`: standalone DX12 3D viewport window
- `--mcp`: on-demand FastMCP server
- `--ui-mode classic|minimal`: initial presentation mode
- `--workspace construction|arrangement|control|oarsmen|quad`: initial Classic layout
- `--project <path>`: project file to open on boot
- `--prepare-stage <path> --stage-id <id>`: offline DMXT to Godot preview
- `--check-boot`: clean startup, dynamic panel discovery, and teardown verification probe

Design invariants:
- ZERO `tools/` imports in production code.
- Dynamically discovers and invokes `register_panels(registry, ctx)` for every
  installed `wubaiji.ui.panels.*` subpackage.
- Delegates runtime wiring to `wubaiji.application.context.create_application_context`
  when available, falling back cleanly to a typed `ShellFallbackContext` for isolated boot.
"""

from __future__ import annotations

import argparse
import importlib
import logging
import os
import pkgutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from wubaiji.domain.enums import InterlockState, PlaybackState, UiMode, Visual3DMode
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.config.settings import AppSettingsStore
from wubaiji.ports.fakes import FakeAudioEngine, FakeClock, FakeDmxTransport, FakeEventBus, FakeRender3DHost
from wubaiji.ports.services import PlaybackTelemetry

if TYPE_CHECKING:
    from wubaiji.ui.shell.registry import WorkspaceRegistry

_LOG = logging.getLogger("wubaiji.app")


@dataclass(frozen=True, slots=True)
class CliOptions:
    """Parsed command-line options for Wubaiji ULTRA."""

    fountain3d: bool = False
    mcp: bool = False
    ui_mode: UiMode | None = None
    workspace: str | None = None
    project: str | None = None
    check_boot: bool = False
    theme: str = "warm_ivory"
    dpi_percent: float = 100.0
    prepare_stage: str | None = None
    stage_id: str | None = None
    focus_panel: str | None = None
    stage_cues: str | None = None


def is_stage_request(argv: Sequence[str]) -> bool:
    """Select the headless worker before importing the Qt shell or creating services."""
    return any(arg.partition("=")[0] in ("--prepare-stage", "--stage-id") for arg in argv)


def build_arg_parser(*, stage_only: bool = False) -> argparse.ArgumentParser:
    """Construct the canonical CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="wubaiji",
        description="雾白纪 ULTRA — Commercial-grade DMX, Fountain & Stage Show Control Suite",
        allow_abbrev=not stage_only,
    )
    parser.add_argument("--prepare-stage", metavar="FILE", help="Prepare a local DMXT preview for Godot")
    parser.add_argument("--stage-id", metavar="ID", help="Godot request ID (32 lowercase hexadecimal digits)")
    if stage_only:
        return parser
    from wubaiji.ui.shell.registry import ALL_LAYOUT_IDS, STUDIO_PANEL_SPECS

    parser.add_argument("--focus-panel", choices=tuple(s.panel_id for s in STUDIO_PANEL_SPECS))
    parser.add_argument("--stage-cues", metavar="ID")

    parser.add_argument(
        "--fountain3d",
        action="store_true",
        help="Launch standalone DX12 3D viewport window",
    )
    parser.add_argument(
        "--mcp",
        action="store_true",
        help="Run on-demand FastMCP automation server",
    )
    parser.add_argument(
        "--ui-mode",
        choices=("classic", "minimal"),
        default=None,
        help="Initial workbench presentation mode (classic | minimal)",
    )
    parser.add_argument(
        "--workspace",
        "--layout",
        dest="workspace",
        choices=ALL_LAYOUT_IDS,
        default=None,
        help="Initial workspace layout (classic layouts or minimal_studio)",
    )
    parser.add_argument(
        "--project",
        type=str,
        default=None,
        help="Project file (.dmxt / .depence) to open after startup",
    )
    parser.add_argument(
        "--check-boot",
        action="store_true",
        help="Run clean startup + panel discovery + MainWindow teardown verification probe",
    )
    parser.add_argument(
        "--theme",
        choices=("warm_ivory", "rhine_dark"),
        default="warm_ivory",
        help="Theme variant for master QSS stylesheet",
    )
    parser.add_argument(
        "--dpi-percent",
        type=float,
        default=100.0,
        help="Override UI DPI scaling percentage (100 / 150 / 200)",
    )
    return parser


def parse_args(argv: Sequence[str] | None = None) -> CliOptions:
    """Parse CLI arguments into a frozen `CliOptions` struct."""
    args = sys.argv[1:] if argv is None else list(argv)
    stage_only = is_stage_request(args)
    ns = build_arg_parser(stage_only=stage_only).parse_args(args)
    if stage_only or ns.prepare_stage is not None or ns.stage_id is not None:
        return CliOptions(prepare_stage=ns.prepare_stage, stage_id=ns.stage_id)

    from wubaiji.ui.shell.registry import CLASSIC_LAYOUT_IDS, MINIMAL_WORKSPACE_ID

    ui_mode = UiMode(ns.ui_mode) if ns.ui_mode is not None else None
    if ui_mode is None and ns.workspace == MINIMAL_WORKSPACE_ID:
        ui_mode = UiMode.MINIMAL
    elif ui_mode is None and ns.workspace in CLASSIC_LAYOUT_IDS:
        ui_mode = UiMode.CLASSIC
    return CliOptions(
        fountain3d=bool(ns.fountain3d),
        mcp=bool(ns.mcp),
        ui_mode=ui_mode,
        workspace=ns.workspace,
        project=ns.project,
        focus_panel=ns.focus_panel,
        stage_cues=ns.stage_cues,
        check_boot=bool(ns.check_boot),
        theme=str(ns.theme),
        dpi_percent=float(ns.dpi_percent),
    )


class _FallbackMixer:
    """Minimal safe in-memory mixer used only when full `ApplicationContext` is absent."""

    def __init__(self) -> None:
        self._gain: float = 1.0
        self._state: InterlockState = InterlockState.DISARMED

    def grand_master(self) -> float:
        return self._gain

    def set_grand_master(self, gain: float) -> None:
        self._gain = max(0.0, min(1.0, float(gain)))

    @property
    def interlock_state(self) -> InterlockState:
        return self._state

    def trigger_blackout(self, reason: str = "") -> None:
        _ = reason
        self._state = InterlockState.BLACKOUT

    def reset_interlock(self) -> None:
        self._state = InterlockState.ARMED

    def release_all(self) -> None:
        return None


class _FallbackPlayback:
    """Minimal headless playback stub used only in isolated shell boot."""

    def __init__(self) -> None:
        self._state = PlaybackState.IDLE
        self._pos = 0.0

    def play(self, *, start_time_s: float | None = None) -> None:
        if start_time_s is not None:
            self._pos = max(0.0, float(start_time_s))
        self._state = PlaybackState.PLAYING

    def pause(self) -> None:
        self._state = PlaybackState.PAUSED

    def stop(self) -> None:
        self._state = PlaybackState.IDLE
        self._pos = 0.0

    def seek(self, position_s: float) -> None:
        self._pos = max(0.0, float(position_s))

    def telemetry(self) -> PlaybackTelemetry:
        return PlaybackTelemetry(state=self._state, position_s=self._pos)


class _FallbackSession:
    """Minimal immutable project session holder for isolated shell boot."""

    def __init__(self) -> None:
        self.document = ProjectDocument()
        self.file_path: str | None = None
        self.is_dirty: bool = False


@dataclass
class ShellFallbackContext:
    """Self-contained service bundle enabling clean shell boot even without L2 services."""

    clock: FakeClock = field(default_factory=FakeClock)
    events: FakeEventBus = field(default_factory=FakeEventBus)
    settings: AppSettingsStore = field(default_factory=AppSettingsStore)
    transport: FakeDmxTransport = field(default_factory=FakeDmxTransport)
    render3d: FakeRender3DHost = field(default_factory=FakeRender3DHost)
    audio: FakeAudioEngine = field(default_factory=FakeAudioEngine)
    mixer: _FallbackMixer = field(default_factory=_FallbackMixer)
    playback: _FallbackPlayback = field(default_factory=_FallbackPlayback)
    session: _FallbackSession = field(default_factory=_FallbackSession)

    def close(self) -> None:
        self.render3d.close()
        self.audio.close()
        self.transport.close()


def build_runtime_context(*, settings_path: Path | None = None) -> Any:
    """Create the L2 `ApplicationContext` if present, otherwise return `ShellFallbackContext`."""
    try:
        ctx_mod = importlib.import_module("wubaiji.application.context")
        factory = getattr(ctx_mod, "create_application_context", None)
        if callable(factory):
            if settings_path is not None:
                return factory(settings_path=settings_path)
            return factory()
    except ImportError:
        _LOG.info("wubaiji.application.context not yet available; booting shell with fallback context")
    except (RuntimeError, ValueError, OSError):
        _LOG.warning("create_application_context failed; falling back to ShellFallbackContext", exc_info=True)
    return ShellFallbackContext(settings=AppSettingsStore(path=settings_path))


class _DefaultDx12ViewportFactory:
    """Default `Dx12ViewportWidget` factory replaceable by `MainWindow`."""

    is_default_dx12_factory: bool = True

    def __call__(self, ctx: Any, parent: Any = None) -> Any:
        from wubaiji.ui.shell.dx12_viewport import Dx12ViewportWidget

        return Dx12ViewportWidget(
            getattr(ctx, "render3d", None),
            initial_mode=Visual3DMode.FANTASY_AAA,
            parent=parent,
        )


_DEFAULT_DX12_VIEWPORT_FACTORY = _DefaultDx12ViewportFactory()


def discover_and_register_panels(registry: WorkspaceRegistry, ctx: Any) -> list[str]:
    """Dynamically discover every `wubaiji.ui.panels.*` package and invoke `register_panels(registry, ctx)`."""
    discovered: list[str] = []
    try:
        panels_pkg = importlib.import_module("wubaiji.ui.panels")
    except ImportError:
        _LOG.debug("wubaiji.ui.panels package not present; using placeholder panels")
        return discovered

    pkg_paths = getattr(panels_pkg, "__path__", None)
    if not pkg_paths:
        return discovered

    for mod_info in sorted(pkgutil.iter_modules(pkg_paths), key=lambda m: m.name):
        fq_name = f"wubaiji.ui.panels.{mod_info.name}"
        try:
            module = importlib.import_module(fq_name)
        except (ImportError, SyntaxError, RuntimeError):
            _LOG.warning("Skipping panel package %s due to import error", fq_name, exc_info=True)
            continue

        registrar = getattr(module, "register_panels", None)
        if callable(registrar):
            try:
                registrar(registry, ctx)
                discovered.append(mod_info.name)
            except (TypeError, ValueError, RuntimeError, KeyError):
                _LOG.warning("register_panels failed for %s", fq_name, exc_info=True)

    # Ensure canonical 3D viewport slots always resolve to a real `Dx12ViewportWidget`
    for vp_id in ("scene3d_view", "viewer"):
        if not registry.has_plugin_widget(vp_id):
            registry.register_widget_factory(vp_id, _DEFAULT_DX12_VIEWPORT_FACTORY)
    return discovered


def _load_brand_fonts(app: Any = None, *, settings: Any = None) -> None:
    from wubaiji.ui.theme.fonts import install_brand_fonts

    install_brand_fonts(app, settings=settings)


def _create_qt_application(options: CliOptions, *, settings: Any = None) -> Any:
    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtWidgets import QApplication

    from wubaiji.ui.shell.win32_chrome import install_standard_translations, set_windows_app_id
    from wubaiji.ui.theme.fonts import build_editor_ivory_palette
    from wubaiji.ui.theme.icons import load_app_icon
    from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

    if options.check_boot and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"

    set_windows_app_id()
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication(sys.argv[:1])
    app.setApplicationName("WubaijiUltra")
    app.setOrganizationName("Wubaiji")
    app.setStyle("Fusion")
    app.setPalette(build_editor_ivory_palette())
    install_standard_translations(app)
    _load_brand_fonts(app, settings=settings)

    icon = load_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)

    apply_master_stylesheet(app, variant=options.theme, dpi_percent=options.dpi_percent)
    return app


def _run_mcp_server(options: CliOptions, ctx: Any) -> int:
    try:
        mcp_mod = importlib.import_module("wubaiji.infrastructure.ai.mcp_server")
    except ImportError:
        _LOG.error("FastMCP server module `wubaiji.infrastructure.ai.mcp_server` is not installed yet")
        return 2
    runner = getattr(mcp_mod, "run_mcp_server", None) or getattr(mcp_mod, "main", None)
    if not callable(runner):
        _LOG.error("FastMCP server module exports neither `run_mcp_server` nor `main`")
        return 2
    try:
        result = runner(ctx, check_boot=options.check_boot)
    except TypeError:
        result = runner(ctx)
    return int(result) if isinstance(result, int) else 0


def _run_fountain3d_standalone(options: CliOptions, ctx: Any) -> int:
    from wubaiji.ui.shell.dx12_viewport import Dx12ViewportWidget
    from wubaiji.ui.shell.win32_chrome import apply_win11_light_chrome

    app = _create_qt_application(options, settings=getattr(ctx, "settings", None))
    render_host = getattr(ctx, "render3d", None)
    viewport = Dx12ViewportWidget(
        render_host,
        initial_mode=Visual3DMode.FANTASY_AAA,
    )
    viewport.setWindowTitle("雾白纪 ULTRA · 3D 视口 (DX12)")
    viewport.resize(1280, 720)
    if options.check_boot:
        viewport.close_viewport()
        viewport.deleteLater()
        app.processEvents()
        return 0
    viewport.show()
    apply_win11_light_chrome(viewport)
    activate_fn = getattr(render_host, "activate_native_bridge", None)
    if callable(activate_fn) and getattr(render_host, "has_native_dll", False):
        phys_w, phys_h, dpr = viewport.surface.physical_metrics()
        try:
            activate_fn(
                hwnd=viewport.hwnd(),
                width=phys_w,
                height=phys_h,
                dpi_scale=dpr,
                headless=False,
            )
            viewport.attach_render_host(render_host)
        except (RuntimeError, OSError, ValueError):
            _LOG.warning("Falling back to standby 3D viewport after DX12 init failure", exc_info=True)
    try:
        return int(app.exec())
    finally:
        viewport.close_viewport()


def _should_show_splash(options: CliOptions, app: Any) -> bool:
    if options.check_boot:
        return False
    if os.environ.get("WUBAIJI_NO_SPLASH", "").strip().lower() in ("1", "true", "yes", "on"):
        return False
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    platform_name = str(app.platformName() if hasattr(app, "platformName") else "").lower()
    return platform_name != "offscreen"


def _run_desktop_gui(options: CliOptions, ctx: Any) -> int:
    from wubaiji.ui.shell.main_window import MainWindow
    from wubaiji.ui.shell.registry import CLASSIC_LAYOUT_IDS, WorkspaceRegistry
    from wubaiji.ui.shell.splash import WarmIvorySplash
    from wubaiji.ui.theme.motion import reset_shared_motion_clock

    app = _create_qt_application(options, settings=getattr(ctx, "settings", None))
    splash: WarmIvorySplash | None = None
    if _should_show_splash(options, app):
        splash = WarmIvorySplash()
        splash.show()
        splash.show_message("正在加载工作区模块…")
        app.processEvents()

    registry = WorkspaceRegistry()
    registered_pkgs = discover_and_register_panels(registry, ctx)
    _LOG.info("Discovered panel packages: %s", registered_pkgs)
    if splash is not None:
        splash.show_message("正在初始化主界面…")
        app.processEvents()

    window = MainWindow(
        ctx,
        registry=registry,
        initial_ui_mode=options.ui_mode,
        initial_workspace=options.workspace,
    )

    if options.project:
        open_fn = getattr(getattr(ctx, "session", None), "open_file", None)
        if callable(open_fn):
            open_fn(options.project)
        else:
            window.event_bridge.publish("ui.action.file.open_path", options.project)
        if options.stage_cues:
            from wubaiji.infrastructure.godot_cues import receive_cues

            try:
                receive_cues(ctx, options.stage_cues)
            except (ValueError, OSError) as exc:
                window.show_status_message(str(exc))
                _LOG.warning("Cue changes retained for recovery: %s", exc)

    if options.check_boot:
        missing = [spec.panel_id for spec in registry.list_specs() if not registry.has_plugin_widget(spec.panel_id)]
        if missing:
            _LOG.error("Check-boot detected unbound placeholder panel IDs: %s", missing)
            window.shutdown()
            window.close()
            reset_shared_motion_clock()
            app.processEvents()
            return 3
        app.processEvents()
        window.shutdown()
        window.close()
        reset_shared_motion_clock()
        app.processEvents()
        return 0

    window.world.music.enable()
    if options.ui_mode is None and options.workspace is None:
        window.world.enter(home=True, fresh=not options.project)
    else:
        window.world.enter()
        if window.world.active:
            window.world.set_engineering(options.ui_mode == UiMode.CLASSIC)
            if options.workspace in CLASSIC_LAYOUT_IDS:
                window.world.commands[f"workspace.{options.workspace}"]()
    if options.focus_panel:
        from wubaiji.ui.shell._godot_player import focus_editor

        focus_editor(window, options.focus_panel)
    window.show()
    if splash is not None:
        splash.begin_exit()
    try:
        return int(app.exec())
    finally:
        if splash is not None:
            splash.begin_exit(immediate=True)
        window.shutdown()
        reset_shared_motion_clock()


def main(argv: Sequence[str] | None = None) -> int:
    """Main entrypoint for `wubaiji` across Desktop GUI, `--fountain3d`, `--mcp`, and `--check-boot`."""
    options = parse_args(argv)
    if options.prepare_stage is not None or options.stage_id is not None:
        from wubaiji.infrastructure.godot_inbox import prepare_stage

        return prepare_stage(options.prepare_stage, options.stage_id)
    ctx = build_runtime_context()
    try:
        if options.mcp:
            return _run_mcp_server(options, ctx)
        if options.fountain3d:
            return _run_fountain3d_standalone(options, ctx)
        return _run_desktop_gui(options, ctx)
    finally:
        close_fn = getattr(ctx, "close", None)
        if callable(close_fn):
            close_fn()


__all__ = [
    "CliOptions",
    "ShellFallbackContext",
    "build_arg_parser",
    "build_runtime_context",
    "discover_and_register_panels",
    "is_stage_request",
    "main",
    "parse_args",
]
