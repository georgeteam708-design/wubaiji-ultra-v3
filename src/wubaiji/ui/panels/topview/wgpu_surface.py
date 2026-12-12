"""TopView & Boat Oarsmen persistent-buffer 120Hz pre-native PySide6 QWindow WGPU surface."""

from __future__ import annotations

import weakref
from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from struct import Struct
from time import monotonic
from typing import Any

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QRegion, QWindow
from PySide6.QtWidgets import QApplication, QWidget

from wubaiji.ui.theme.tokens import CANVAS_PAPER_TOKENS

from .viewmodel import TopViewViewModel, grid_step_for

_WGSL_PATH = Path(__file__).with_name("wgpu_shader.wgsl")
_POINT = Struct("<4f")
_UNIFORM = Struct("<60f")
_MIN_BUFFER_BYTES = 4096
_FRAME_DEVICE_LIMIT = 20_000
_HINT_BAND = 44
_ALPHA_BLEND = {"src_factor": "one", "dst_factor": "one-minus-src-alpha", "operation": "add"}

# Canonical v2.0.0 Warm Ivory paper bed & fixture palette
_DEFAULT_COLORS_HEX: tuple[str, ...] = (
    CANVAS_PAPER_TOKENS["bg_top"],
    CANVAS_PAPER_TOKENS["bg_bottom"],
    CANVAS_PAPER_TOKENS["grid_minor"],
    CANVAS_PAPER_TOKENS["grid_major"],
    CANVAS_PAPER_TOKENS["axis"],
    CANVAS_PAPER_TOKENS["card"],
    CANVAS_PAPER_TOKENS["border"],
    CANVAS_PAPER_TOKENS["selection_fill"],
    CANVAS_PAPER_TOKENS["selection"],
)

_SLOTS = {
    "points": ("points", "points_capacity", "marker_binding"),
    "ribbons": ("ribbon_buf", "ribbon_capacity", "ribbon_binding"),
    "ghosts": ("ghost_buf", "ghost_capacity", "ghost_binding"),
}


def load_topview_wgsl() -> str:
    """Load the standalone TopView WGSL shader file."""
    return _WGSL_PATH.read_text(encoding="utf-8")


def next_buffer_capacity(needed: int) -> int:
    """Return power-of-two persistent GPU storage buffer capacity."""
    cap = _MIN_BUFFER_BYTES
    while cap < needed:
        cap *= 2
    return cap


@dataclass(frozen=True, slots=True)
class FixtureBatch:
    """Packed instance buffer for visible fixtures."""

    data: bytes
    count: int


@dataclass(frozen=True, slots=True)
class StageOverlayBatch:
    """Packed persistent-buffer data for CAD lines, flow ribbons, and ghost targets."""

    ribbon_data: bytes = b""
    ribbon_count: int = 0
    ghost_data: bytes = b""
    ghost_count: int = 0


def build_batch_from_vm(
    vm: TopViewViewModel,
    *,
    overrides: dict[str, tuple[float, float]] | None = None,
) -> FixtureBatch:
    """Pack fixture instances (applying optional non-invasive pose overrides) for GPU instancing."""
    active = set(vm.selected_ids)
    rows: list[tuple[int, int, str, float, float, float]] = []
    for fx in vm.fixtures():
        ov = overrides.get(fx.id) if overrides is not None else None
        x = float(ov[0]) if ov is not None else float(fx.pos_x)
        y = float(ov[1]) if ov is not None else float(fx.pos_y)
        if not (isfinite(x) and isfinite(y) and abs(x) <= 1_000_000.0 and abs(y) <= 1_000_000.0):
            raise ValueError("Fixture coordinate exceeds WGPU overview bounds")
        rows.append((int(x / 100.0), int(y / 100.0), fx.id, x, y, 1.0 if fx.id in active else 0.0))
    rows.sort(key=lambda row: row[:2])
    data = bytearray(len(rows) * _POINT.size)
    for slot, (_cx, _cy, _fid, x, y, selected) in enumerate(rows):
        _POINT.pack_into(data, slot * _POINT.size, x, y, selected, 0.0)
    return FixtureBatch(bytes(data), len(rows))


@dataclass(frozen=True, slots=True)
class Camera:
    """TopView / Boat Oarsmen WGPU camera parameters."""

    scale: float
    offset: tuple[float, float]
    dip: tuple[int, int]
    dpr: float
    crosshair: tuple[float, float, bool] = (0.0, 0.0, False)
    time_s: float = 0.0

    @classmethod
    def from_canvas(cls, canvas: Any, vm: TopViewViewModel) -> Camera:
        cross_xy: Any = getattr(canvas, "cursor_screen_pos", (0.0, 0.0))
        cx = float(cross_xy.x()) if hasattr(cross_xy, "x") else float(cross_xy[0])
        cy = float(cross_xy.y()) if hasattr(cross_xy, "y") else float(cross_xy[1])
        return cls(
            float(vm.camera.scale),
            (float(vm.camera.offset_x), float(vm.camera.offset_y)),
            (int(canvas.width()), int(canvas.height())),
            float(canvas.devicePixelRatioF()),
            (cx, cy, bool(vm.crosshair_enabled)),
            monotonic() % 10000.0,
        )

    def valid(self) -> bool:
        return (
            min(self.dip) >= 120
            and 0.005 <= self.scale <= 12.0
            and 0.5 <= self.dpr <= 4.0
            and all(isfinite(v) and abs(v) <= 1_000_000.0 for v in self.offset)
        )

    def uniform(self, size: tuple[int, int], colors: tuple[float, ...], srgb: bool) -> bytes:
        scale = self.scale
        radius_factor = max(0.6, min(2.2, (max(0.005, scale) / 0.15) ** 0.35))
        values = (
            *size,
            self.dpr,
            scale,
            self.offset[0] * self.dpr,
            self.offset[1] * self.dpr,
            grid_step_for(scale) * scale * self.dpr,
            radius_factor,
        )
        cx, cy, enabled = self.crosshair
        cross_xy = (cx * self.dpr, cy * self.dpr, 1.0 if enabled else 0.0, 5.0 * self.dpr)
        c_core = QColor(CANVAS_PAPER_TOKENS["crosshair_core"])
        c_halo = QColor(CANVAS_PAPER_TOKENS["crosshair_halo"])
        core = (c_core.redF(), c_core.greenF(), c_core.blueF(), 225.0 / 255.0)
        halo = (c_halo.redF(), c_halo.greenF(), c_halo.blueF(), 185.0 / 255.0)
        return _UNIFORM.pack(*values, *colors, float(srgb), float(self.time_s), 0.0, 0.0, *cross_xy, *core, *halo)


def _select_adapter(wgpu_mod: Any) -> Any:
    return wgpu_mod.gpu.request_adapter_sync(power_preference="high-performance")


class TopViewWgpuRenderer:
    """Direct 120Hz wgpu renderer with persistent COPY_DST buffers (zero per-frame alloc)."""

    def __init__(self, context: Any) -> None:
        import wgpu

        self.wgpu = wgpu
        self.context = context
        self.adapter = _select_adapter(wgpu)
        if self.adapter is None:
            raise RuntimeError("No WGPU adapter available")
        self.device: Any = None
        self.points: Any = None
        self.uniform: Any = None
        self.marker_binding: Any = None
        self.ribbon_buf: Any = None
        self.ribbon_binding: Any = None
        self.ghost_buf: Any = None
        self.ghost_binding: Any = None
        self.points_capacity = 0
        self.ribbon_capacity = 0
        self.ghost_capacity = 0
        self.ribbon_count = 0
        self.ghost_count = 0
        self.buffer_alloc_count = 0
        self._uploaded_overlays: StageOverlayBatch | None = None

        def _rgba_f(hex_c: str) -> tuple[float, float, float, float]:
            c = QColor(hex_c)
            return (c.redF(), c.greenF(), c.blueF(), c.alphaF())

        self.colors: tuple[float, ...] = tuple(v for hex_c in _DEFAULT_COLORS_HEX for v in _rgba_f(hex_c))
        try:
            self._init_pipelines(wgpu, context)
        except Exception:
            self.close()
            raise

    def _init_pipelines(self, wgpu: Any, context: Any) -> None:
        self.format = context.get_preferred_format(self.adapter)
        self.device = self.adapter.request_device_sync()
        context.configure(device=self.device, format=self.format, alpha_mode="opaque")
        source = self.device.create_shader_module(label="TopView unified stage", code=load_topview_wgsl())
        self.uniform = self.device.create_buffer(
            label="TopView camera",
            size=_UNIFORM.size,
            usage=wgpu.BufferUsage.UNIFORM | wgpu.BufferUsage.COPY_DST,
        )
        self.grid = self._pipeline(source, "grid_vertex", "grid_pixel")
        self.markers = self._pipeline(source, "marker_vertex", "marker_pixel", blend=True)
        self.ribbons = self._pipeline(source, "ribbon_vertex", "ribbon_pixel", blend=True)
        self.ghosts = self._pipeline(source, "ghost_vertex", "ghost_pixel", blend=True)
        self.crosshair = self._pipeline(source, "crosshair_vertex", "crosshair_pixel", blend=True)
        self.grid_binding = self._binding(self.grid)
        self.crosshair_binding = self._binding(self.crosshair)

    def _pipeline(self, source: Any, vertex: str, fragment: str, *, blend: bool = False) -> Any:
        target: dict[str, Any] = {"format": self.format}
        if blend:
            target["blend"] = {"color": _ALPHA_BLEND, "alpha": _ALPHA_BLEND}
        return self.device.create_render_pipeline(
            layout="auto",
            vertex={"module": source, "entry_point": vertex},
            fragment={"module": source, "entry_point": fragment, "targets": [target]},
        )

    def _binding(self, pipeline: Any, storage_buf: Any = None) -> Any:
        entries: list[dict[str, Any]] = [{"binding": 0, "resource": {"buffer": self.uniform}}]
        if storage_buf is not None:
            entries.append({"binding": 1, "resource": {"buffer": storage_buf}})
        return self.device.create_bind_group(layout=pipeline.get_bind_group_layout(0), entries=entries)

    def _write_slot(self, slot: str, pipeline: Any, data: bytes) -> None:
        buf_attr, cap_attr, bind_attr = _SLOTS[slot]
        needed = len(data)
        buf, cap = getattr(self, buf_attr), getattr(self, cap_attr)
        if buf is None or needed > cap:
            new_cap = next_buffer_capacity(needed)
            replacement = self.device.create_buffer(
                label=f"TopView_{buf_attr}",
                size=new_cap,
                usage=self.wgpu.BufferUsage.STORAGE | self.wgpu.BufferUsage.COPY_DST,
            )
            self.buffer_alloc_count += 1
            setattr(self, buf_attr, replacement)
            setattr(self, cap_attr, new_cap)
            setattr(self, bind_attr, self._binding(pipeline, replacement))
            if buf is not None:
                buf.destroy()
            buf = replacement
        self.device.queue.write_buffer(buf, 0, data)

    def upload(self, batch: FixtureBatch) -> None:
        if batch.count > 0:
            self._write_slot("points", self.markers, batch.data)

    def upload_overlays(self, overlays: StageOverlayBatch) -> None:
        if self._uploaded_overlays == overlays:
            return
        self.ribbon_count = overlays.ribbon_count
        self.ghost_count = overlays.ghost_count
        if overlays.ribbon_count > 0:
            self._write_slot("ribbons", self.ribbons, overlays.ribbon_data)
        if overlays.ghost_count > 0:
            self._write_slot("ghosts", self.ghosts, overlays.ghost_data)
        self._uploaded_overlays = overlays

    def _draw_stage_passes(self, drawing: Any, camera: Camera, count: int) -> None:
        drawing.set_pipeline(self.grid)
        drawing.set_bind_group(0, self.grid_binding)
        drawing.draw(3)
        if count > 0 and self.marker_binding is not None:
            drawing.set_pipeline(self.markers)
            drawing.set_bind_group(0, self.marker_binding)
            drawing.draw(6, count)
        if self.ribbon_count > 0 and self.ribbon_binding is not None:
            drawing.set_pipeline(self.ribbons)
            drawing.set_bind_group(0, self.ribbon_binding)
            drawing.draw(6, self.ribbon_count)
        if self.ghost_count > 0 and self.ghost_binding is not None:
            drawing.set_pipeline(self.ghosts)
            drawing.set_bind_group(0, self.ghost_binding)
            drawing.draw(6, self.ghost_count)
        if camera.crosshair[2]:
            drawing.set_pipeline(self.crosshair)
            drawing.set_bind_group(0, self.crosshair_binding)
            drawing.draw(3)

    def draw(self, camera: Camera, count: int) -> None:
        if self.device is None or (count and self.marker_binding is None):
            return
        px_size = (
            max(1, round(camera.dip[0] * camera.dpr)),
            max(1, round(camera.dip[1] * camera.dpr)),
        )
        if self.context.physical_size != px_size:
            self.context.set_physical_size(*px_size)
        texture = self.context.get_current_texture()
        size = texture.size[:2]
        if min(size) <= 0:
            raise RuntimeError("Empty WGPU swapchain texture")
        self.device.queue.write_buffer(
            self.uniform,
            0,
            camera.uniform(size, self.colors, str(self.format).endswith("-srgb")),
        )
        commands = self.device.create_command_encoder()
        drawing = commands.begin_render_pass(
            color_attachments=[
                {
                    "view": texture.create_view(),
                    "load_op": "clear",
                    "store_op": "store",
                    "clear_value": (0.898, 0.875, 0.831, 1.0),
                }
            ]
        )
        self._draw_stage_passes(drawing, camera, count)
        drawing.end()
        self.device.queue.submit([commands.finish()])
        self.context.present()

    def close(self) -> None:
        for attr in ("points", "ribbon_buf", "ghost_buf", "uniform"):
            buf = getattr(self, attr, None)
            if buf is not None:
                buf.destroy()
                setattr(self, attr, None)
        if self.device is not None:
            try:
                self.context.unconfigure()
            finally:
                self.device.destroy()
                self.device = None


def create_prenative_container(canvas: QWidget) -> tuple[QWindow, QWidget, int]:
    """Create a frameless native PySide6 QWindow wrapped in a transparent container."""
    qwin = QWindow()
    qwin.setFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowTransparentForInput)
    qwin.create()
    hwnd = int(qwin.winId())
    if not hwnd:
        qwin.destroy()
        raise RuntimeError("Pre-native TopView QWindow failed to acquire HWND")
    container = QWidget.createWindowContainer(qwin, canvas)
    container.setObjectName("TopView_WGPU_Container")
    container.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    container.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    container.lower()
    return qwin, container, hwnd


def _qt_alive(obj: Any) -> bool:
    if obj is None:
        return False
    try:
        import shiboken6

        return bool(shiboken6.isValid(obj))
    except ImportError:
        return True


class TopViewWgpuOwner(QObject):
    """Manage a pre-native persistent-buffer WGPU surface with graceful QPainter fallback."""

    def __init__(
        self,
        canvas: QWidget,
        vm: TopViewViewModel,
        *,
        renderer_factory: Callable[[int], TopViewWgpuRenderer] | None = None,
    ) -> None:
        super().__init__(canvas)
        self.canvas = canvas
        self.vm = vm
        self._renderer_factory = renderer_factory or self._default_renderer_factory
        self.qwin: QWindow | None = None
        self.container: QWidget | None = None
        self.renderer: TopViewWgpuRenderer | None = None
        self.batch: FixtureBatch | None = None
        self.scene_key: Any = None
        self.hwnd = 0
        self.serial = 0
        self.visible = False
        self.ready = False
        self.closed = False
        self.sync_pending = False
        self.failure: str | None = None
        self._qt_holes = QRegion()
        canvas.installEventFilter(self)
        self._unsub_vm = vm.add_listener(self.invalidate_scene)

    @staticmethod
    def _default_renderer_factory(hwnd: int) -> TopViewWgpuRenderer:
        import wgpu

        ctx = wgpu.gpu.get_canvas_context({"method": "screen", "window": int(hwnd)})
        return TopViewWgpuRenderer(ctx)

    def invalidate_scene(self) -> None:
        self.serial += 1

    def eligibility(self) -> str | None:
        if QGuiApplication.platformName() in ("offscreen", "minimal"):
            return "offscreen_cpu"
        if self.closed or self.failure:
            return "disabled"
        if not self.canvas.isVisible() or (self.canvas.window() and self.canvas.window().isMinimized()):
            return "hidden"
        if QApplication.activePopupWidget() is not None:
            return "popup_active"
        fxs = self.vm.fixtures()
        if not 0 < len(fxs) <= _FRAME_DEVICE_LIMIT:
            return "fixture_bounds"
        return None

    def before_canvas_paint(self) -> bool:
        """Render WGPU stage if active, or schedule async setup and return False for QPainter fallback."""
        if self.eligibility() is not None:
            if self.visible:
                self.decline("ineligible")
            return False
        camera = Camera.from_canvas(self.canvas, self.vm)
        if not camera.valid():
            if self.visible:
                self.decline("canvas_geometry")
            return False
        if self.ready and self.visible and self.renderer is not None and self.batch is not None:
            try:
                self._sync_batch()
                self.apply_geometry()
                self.renderer.draw(camera, self.batch.count)
                return True
            except Exception as exc:  # noqa: BLE001
                self.fail(exc)
                return False
        self.request_surface_sync()
        return False

    def request_surface_sync(self) -> None:
        if not self.closed and not self.sync_pending:
            self.sync_pending = True
            QTimer.singleShot(0, self, self.sync_surface)

    def sync_surface(self) -> None:
        self.sync_pending = False
        if self.closed:
            return
        if self.eligibility() is not None:
            self.decline("ineligible")
            return
        camera = Camera.from_canvas(self.canvas, self.vm)
        if not camera.valid():
            self.decline("canvas_geometry")
            return
        try:
            self._sync_batch()
            if self.container is None:
                self.qwin, self.container, self.hwnd = create_prenative_container(self.canvas)
                self.renderer = self._renderer_factory(self.hwnd)
                assert self.batch is not None
                self.renderer.upload(self.batch)
            self.apply_geometry()
            self.visible = True
            assert self.container is not None
            self.container.show()
            self.container.lower()
            assert self.renderer is not None
            assert self.batch is not None
            self.renderer.draw(camera, self.batch.count)
            self.ready = True
            self.canvas.update()
        except Exception as exc:  # noqa: BLE001
            self.fail(exc)

    def _sync_batch(self) -> None:
        key = (self.serial, tuple(self.vm.selected_ids), len(self.vm.fixtures()))
        if key == self.scene_key and self.batch is not None:
            return
        batch = build_batch_from_vm(self.vm)
        self.scene_key = key
        self.batch = batch
        if self.renderer is not None:
            self.renderer.upload(batch)

    def apply_geometry(self) -> None:
        if self.container is None:
            return
        rect = self.canvas.rect()
        holes = QRegion(QRect(0, max(0, rect.height() - _HINT_BAND), rect.width(), _HINT_BAND))
        if self.container.geometry() != rect:
            self.container.setGeometry(rect)
        if holes != self._qt_holes:
            self.container.setMask(QRegion(rect).subtracted(holes))
            self._qt_holes = holes

    def decline(self, _reason: str) -> None:
        if self.visible:
            self.visible = False
            self.ready = False
            if self.container is not None and _qt_alive(self.container):
                self.container.hide()
            if _qt_alive(self.canvas):
                self.canvas.update()

    def fail(self, error: Exception) -> None:
        if self.failure is None:
            self.failure = f"{type(error).__name__}: {error}"
            self.decline("failed_surface")

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if obj is self.canvas:
            etype = event.type()
            if etype == QEvent.Type.Resize:
                self.apply_geometry()
            elif etype in (QEvent.Type.Hide, QEvent.Type.Show):
                self.request_surface_sync()
        return False

    @staticmethod
    def close_weak(owner_ref: weakref.ref[TopViewWgpuOwner]) -> None:
        owner = owner_ref()
        if owner is not None:
            owner.close()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._unsub_vm()
        if _qt_alive(self.canvas):
            self.canvas.removeEventFilter(self)
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None
        if self.container is not None and _qt_alive(self.container):
            self.container.hide()
            self.container.deleteLater()
        self.container = None
        if self.qwin is not None and _qt_alive(self.qwin):
            self.qwin.destroy()
        self.qwin = None


__all__ = [
    "Camera",
    "FixtureBatch",
    "StageOverlayBatch",
    "TopViewWgpuOwner",
    "TopViewWgpuRenderer",
    "build_batch_from_vm",
    "create_prenative_container",
    "load_topview_wgsl",
    "next_buffer_capacity",
]
