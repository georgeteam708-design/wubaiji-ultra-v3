"""Navigate the native orrery with the shared viewport and motion clock."""

from __future__ import annotations

import logging
import math
import time
from typing import Any, Final

import msgspec
from PySide6.QtCore import QEvent, QObject, QPointF, Qt, Signal, Slot
from PySide6.QtGui import QCursor, QKeyEvent, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QWidget

from wubaiji.application.orbit_view import orbit_pose, pick_orbit
from wubaiji.infrastructure.world_environments import ORBIT_KEYS as _KEYS
from wubaiji.infrastructure.world_environments import set_stage_camera, world_camera_pose
from wubaiji.infrastructure.world_orbit import OrbitScene, orbit_progress
from wubaiji.infrastructure.world_pick import read_stage_view
from wubaiji.ui.theme.motion import shared_motion_clock, should_freeze_ui_motion

from ._dx12_viewport_helpers import compute_category_visibility_mask
from ._world_home import WorldHome

_LOG = logging.getLogger(__name__)
_INCLINATION: Final = 0.58
_STEP: Final = math.tau / len(_KEYS)
_LEFT = Qt.MouseButton.LeftButton
_RIGHT = Qt.MouseButton.RightButton
_PRESS = QEvent.Type.MouseButtonPress
_RELEASE = QEvent.Type.MouseButtonRelease
_MOVE = QEvent.Type.MouseMove
_DOUBLE = QEvent.Type.MouseButtonDblClick
type _Angles = tuple[float, float, float, float]


def _bearing(key: str) -> float:
    return _KEYS.index(key) * _STEP


class OrbitNavigator(QObject):
    """The viewport receives native input again immediately on returning to the stage."""

    landed = Signal(str)

    def __init__(self, window: Any, home: WorldHome) -> None:
        super().__init__(home)
        self._home = home
        self._window = window
        self._view = window.dx12_viewport
        self._surface: QWidget = self._view.surface
        self._driver = window.runtime_driver
        self._host = window.ctx.render3d
        self._scene: OrbitScene | None = None
        self._previous: dict[str, Any] | None = None
        self._loading: int | None = None
        self._deadline = 0.0
        self._cursor: QCursor | None = None
        self._token: int | None = None
        self._origin: QPointF | None = None
        self._drag = False
        self._hover: int | None = None
        self._down_index: int | None = None
        self._pose: dict[str, Any] = {}
        self._angles: _Angles = (0.0, 0.53, 0.0, 0.0)
        self._from = self._to = self._pressed = self._angles
        self._started = self._duration = 0.0
        self._landing = ""
        self._approach = False
        self._driver.stage_drained.connect(self._mount)
        self._surface.installEventFilter(self)

    @property
    def active(self) -> bool:
        return self._scene is not None and self._scene.active

    def interrupt(self) -> None:
        self._stop()
        self._origin = None
        self._down_index = None
        self._to = self._angles

    def begin(self, key: str) -> None:
        self._stop()
        self._origin = None
        self._hover = self._down_index = None
        self._angles = self._to = (_bearing(key), _INCLINATION, 0.0, 0.0)
        self._home.show_progress("正在载入星系…")
        if self._scene is None:
            if self._surface.testAttribute(Qt.WidgetAttribute.WA_SetCursor):
                self._cursor = self._surface.cursor()
            self._surface.setCursor(Qt.CursorShape.OpenHandCursor)
            mask = compute_category_visibility_mask(self._view.category_visibility_state)
            self._scene = OrbitScene(self._host, category_mask=mask)
            self._driver.suspend_stage()
        self._mount()

    @Slot()
    def _mount(self) -> None:
        if self._scene is None or self._driver.scene_pending or not self._driver.is_running:
            return
        if not self.active:
            view = read_stage_view(self._host)
            if view is not None:
                self._previous = {**msgspec.to_builtins(view.camera), "ortho": view.viewport.ortho}
            if not self._scene.enter():
                self._home.show_progress("星系预览不可用，仍可选择场地")
                return
            if self._view.is_live_dx12:
                self._deadline = time.monotonic() + 25
                self._loading = self._window.tick_scheduler.register(5, self._progress)
            else:
                self._home.show_progress("")
        self._draw()

    def _progress(self, _dt: float) -> None:
        status = orbit_progress(self._host)
        if status is not None and self.active and time.monotonic() < self._deadline:
            pending, failed, loaded = status
            if pending:
                self._home.show_progress(f"正在载入星系 · {loaded}/{len(_KEYS) + 1}")
                return
            self._home.show_progress("部分星体载入失败" if failed else "")
        else:
            self._home.show_progress("")
        self._stop_loading()

    def _stop_loading(self) -> None:
        if self._loading is not None:
            self._window.tick_scheduler.unregister(self._loading)
            self._loading = None

    def end(self, *, entering: bool = False) -> None:
        self._stop()
        self._stop_loading()
        scene, self._scene = self._scene, None
        if scene is None:
            return
        self._origin = None
        if self._cursor is not None:
            self._surface.setCursor(self._cursor)
            self._cursor = None
        else:
            self._surface.unsetCursor()
        was_active = scene.active
        scene.leave()
        self._pose = {}
        self._driver.resume_stage()
        if was_active:
            dest = world_camera_pose() if entering or self._previous is None else self._previous
            self._stage_pose(dest)
            if entering and self._view.is_live_dx12 and not should_freeze_ui_motion():
                self._approach = True
                self._start(0.78)
                self._fly_in(0.0)
        self._previous = None

    def _stage_pose(self, pose: dict[str, Any]) -> None:
        try:
            set_stage_camera(self._host, pose)
        except (RuntimeError, ValueError, OSError):
            _LOG.warning("Unable to restore stage camera", exc_info=True)
            self._stop()

    def _fly_in(self, t: float) -> None:
        pose = world_camera_pose()
        left = (1 - t) ** 3
        pose["distance"] += 32 * left
        pose["pitch"] += 0.39 * left
        pose["yaw"] -= 0.15 * left
        self._stage_pose(pose)

    def _stop(self) -> None:
        if self._token is not None:
            shared_motion_clock().unregister(self._token)
            self._token = None
        self._landing = ""
        self._approach = False

    def _start(self, duration: float) -> None:
        self._started = time.monotonic()
        self._duration = duration
        if self._token is None:
            self._token = shared_motion_clock().register(self._frame)

    def _glide(self, angles: _Angles, duration: float, *, land: str = "") -> None:
        self._stop()
        self._from = self._angles
        yaw, pitch, zoom, turn = angles
        current = self._angles[0]
        self._to = (current + math.remainder(yaw - current, math.tau), pitch, zoom, turn)
        self._landing = land
        if not self.active or should_freeze_ui_motion():
            self._angles = self._to
            self._draw()
            self._landing = ""
            if land:
                self.landed.emit(land)
        else:
            self._start(duration)

    def _frame(self, _dt: float) -> None:
        if self._token is None:
            return
        t = min(1.0, (time.monotonic() - self._started) / self._duration)
        if self._approach:
            self._fly_in(t)
        else:
            f = t * t * (3 - 2 * t)
            a, b = self._from, self._to
            self._angles = (
                a[0] + (b[0] - a[0]) * f,
                a[1] + (b[1] - a[1]) * f,
                a[2] + (b[2] - a[2]) * f,
                a[3] + (b[3] - a[3]) * f,
            )
            self._draw()
        if t >= 1.0:
            target = self._landing
            self._stop()
            if target:
                self.landed.emit(target)

    def _draw(self) -> None:
        if self._scene is None or not self._scene.active:
            return
        width, height = max(1, self._surface.width()), max(1, self._surface.height())
        yaw, pitch, zoom, turn = self._angles
        pose = orbit_pose(yaw, width / height, zoom, pitch, hud_fraction=(self._home.height() + 21) / height)
        pose["yaw"] += turn
        try:
            self._scene.set_camera(pose)
            self._pose = pose
        except (OSError, ValueError, RuntimeError):
            self._stop()
            _LOG.warning("Orbit camera unavailable", exc_info=True)

    def select(self, key: str) -> None:
        yaw = _bearing(key)
        arc = abs(math.remainder(yaw - self._angles[0], math.tau))
        self._glide((yaw, _INCLINATION, 0.0, 0.0), 0.32 + 0.16 * arc)

    @Slot(str)
    def approach(self, key: str) -> None:
        if not key or not self._view.is_live_dx12 or not self.active:
            self.landed.emit(key)
        elif not self._landing:
            self._window.sound_player.play_world("launch")
            arc = abs(math.remainder(_bearing(key) - self._angles[0], math.tau))
            self._glide((_bearing(key), 0.34, 0.85, 0.0), 0.43 + arc * 0.17, land=key)

    def _hit(self, pos: QPointF) -> int | None:
        if not self._pose:
            return None
        return pick_orbit(self._pose, pos.x(), pos.y(), self._surface.width(), self._surface.height())

    def _zoom(self, delta: float) -> None:
        zoom = max(0.0, min(1.0, self._to[2] + delta))
        if zoom > self._to[2]:
            self._window.sound_player.play_world("zoom")
        self._glide(
            (
                _bearing(self._home.key),
                max(_INCLINATION - 0.31 * zoom, min(self._angles[1], 0.85)),
                zoom,
                self._angles[3] if zoom > 0.65 else 0.0,
            ),
            0.2,
        )

    def _move(self, pos: QPointF) -> None:
        if self._origin is None:
            hit = self._hit(pos)
            if hit is not None and self._hover != hit:
                self._window.sound_player.play_world("hover")
            self._hover = hit
            cursor = Qt.CursorShape.PointingHandCursor if hit is not None else Qt.CursorShape.OpenHandCursor
            if self._surface.cursor().shape() != cursor:
                self._surface.setCursor(cursor)
            return
        delta = pos - self._origin
        if not self._drag and delta.manhattanLength() < QApplication.startDragDistance():
            return
        if not self._drag:
            self._drag = True
            self._stop()
            self._surface.setCursor(Qt.CursorShape.ClosedHandCursor)
        yaw, pitch, zoom, turn = self._pressed
        pitch = max(0.50 - 0.35 * zoom, min(1.38, pitch + delta.y() * 2 / max(1, self._surface.height())))
        angle = delta.x() * 4 / max(1, self._surface.width())
        if zoom > 0.65:
            turn = math.remainder(turn + angle, math.tau)
        else:
            yaw += angle
        self._angles = self._to = (yaw, pitch, zoom, turn)
        self._draw()

    def _release(self, pos: QPointF) -> None:
        if self._origin is None:
            return
        self._origin = None
        self._surface.setCursor(Qt.CursorShape.OpenHandCursor)
        if self._drag:
            yaw, pitch, zoom, turn = self._angles
            if zoom <= 0.65:
                i = round(yaw / _STEP) % len(_KEYS)
                self._home.select(_KEYS[i], notify=False)
                self._glide((i * _STEP, pitch, zoom, turn), 0.22)
        elif self._down_index is not None and self._hit(pos) == self._down_index:
            key = _KEYS[self._down_index]
            if self._home.key != key:
                self._home.select(key)

    def _mouse(self, event: QMouseEvent) -> None:
        kind, pos = event.type(), event.position()
        if kind == _MOVE:
            self._move(pos)
        elif event.button() == _RIGHT and kind == _PRESS:
            self._zoom(-1)
        elif event.button() == _LEFT:
            if kind == _PRESS:
                self._surface.setFocus(Qt.FocusReason.MouseFocusReason)
                self._origin, self._drag = pos, False
                self._pressed = self._angles
                self._down_index = self._hit(pos)
            elif kind == _DOUBLE:
                self._origin = None
                if self._down_index is not None and self._home.key == _KEYS[self._down_index]:
                    if self._home.key:
                        self.approach(self._home.key)
                    else:
                        self._home.import_requested.emit()
            elif kind == _RELEASE:
                self._release(pos)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is not self._surface:
            return False
        kind = event.type()
        if self._scene is None:
            if self._approach and kind in (_PRESS, QEvent.Type.Wheel, QEvent.Type.KeyPress, QEvent.Type.Hide):
                self._stop()
            return False
        if kind in (QEvent.Type.WindowDeactivate, QEvent.Type.Hide):
            self._origin = None
        if kind == QEvent.Type.Resize:
            self._draw()
        if not self._home.isEnabled():
            return isinstance(event, (QMouseEvent, QWheelEvent, QKeyEvent))
        if isinstance(event, QKeyEvent) and kind == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                return False
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.isAutoRepeat():
                self.approach(self._home.key)
            elif event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End):
                QApplication.sendEvent(self._home, event)
            return True
        if isinstance(event, QMouseEvent):
            if not self._landing:
                self._mouse(event)
            return True
        if isinstance(event, QWheelEvent):
            if not self._landing:
                self._zoom(event.angleDelta().y() / 480)
            return True
        return kind == QEvent.Type.KeyRelease
