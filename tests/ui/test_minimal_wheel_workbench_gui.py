"""The compact timeline wheel must hit what it paints, including near dock edges."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtWidgets import QApplication, QWidget

from wubaiji.ui.panels.minimal import radial_menu
from wubaiji.ui.panels.minimal.radial_menu import RadialWheelWidget
from wubaiji.ui.panels.minimal.viewmodel import WHEEL_DIAMETER_PX, RadialMenuGeometry, RadialMenuStateMachine
from wubaiji.ui.theme.motion import shared_motion_clock

pytestmark = pytest.mark.gui


@pytest.fixture
def dock(gui: QApplication) -> Iterator[tuple[QWidget, QWidget, RadialMenuStateMachine, RadialWheelWidget]]:
    host = QWidget()
    host.resize(680, 470)
    canvas = QWidget(host)
    canvas.setGeometry(112, 286, 548, 160)
    state = RadialMenuStateMachine()
    wheel = RadialWheelWidget(state, canvas)
    host.show()
    gui.processEvents()
    try:
        yield host, canvas, state, wheel
    finally:
        wheel.close_overlay()
        host.close()


def _open(state: RadialMenuStateMachine, wheel: RadialWheelWidget, origin: QPointF) -> None:
    state.open_primary("clip", origin.x(), origin.y())
    wheel.sync_overlay(origin)


def _point(canvas: QWidget, wheel: RadialWheelWidget, angle: float | None = None) -> QPointF:
    center = QPointF(wheel.width() / 2, wheel.height() / 2)
    if angle is not None:
        center += QPointF(*RadialMenuGeometry.tile_center(angle)) * wheel.scale_factor
    return canvas.mapFrom(canvas.window(), wheel.mapTo(canvas.window(), center))


@pytest.mark.parametrize("width", [680, 320])
def test_edge_wheel_uses_visible_center_and_radius(dock, width: int, monkeypatch: pytest.MonkeyPatch) -> None:
    host, canvas, state, wheel = dock
    monkeypatch.setattr(radial_menu, "is_reduced_motion", lambda: True)
    host.resize(width, host.height())
    origin = QPointF(68, 24)
    _open(state, wheel, origin)
    assert wheel.width() == min(WHEEL_DIAMETER_PX, width - 2 * RadialMenuGeometry.cushion_px)
    assert host.rect().contains(wheel.geometry())
    assert wheel.isVisible()
    assert not wheel.isWindow()
    assert wheel.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    wheel.move_pointer(origin + QPointF(1, -1))
    assert state.active_hit.in_dead_zone
    wheel.move_pointer(_point(canvas, wheel, 0))
    assert state.active_hit.sector.action_id == "groups"
    assert state.active_hit.radius_px == pytest.approx(RadialMenuGeometry.tile_orbit_px)
    wheel.move_pointer(_point(canvas, wheel, -45))
    wheel.sync_overlay(origin)
    assert state.in_subring
    assert state.active_hit.sector.action_id == "rtl"
    wheel.move_pointer(_point(canvas, wheel))
    assert state.active_hit.in_dead_zone
    assert not state.in_subring
    assert not host.grab().isNull()
    wheel.close_overlay()
    assert wheel.isHidden()
    assert wheel.parentWidget() is canvas


def test_reveal_shares_clock_and_unregisters_when_closed(dock, monkeypatch: pytest.MonkeyPatch) -> None:
    _host, _canvas, state, wheel = dock
    clock = shared_motion_clock()
    initial = clock.subscriber_count()
    monkeypatch.setattr(radial_menu, "is_reduced_motion", lambda: False)
    origin = QPointF(20, 30)
    _open(state, wheel, origin)
    wheel.sync_overlay(origin)
    assert clock.subscriber_count() == initial + 1
    wheel.close_overlay()
    assert clock.subscriber_count() == initial
    monkeypatch.setattr(radial_menu, "is_reduced_motion", lambda: True)
    _open(state, wheel, origin)
    assert clock.subscriber_count() == initial


def test_removing_dock_mid_reveal_detaches_wheel(gui: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(radial_menu, "is_reduced_motion", lambda: False)
    host = QWidget()
    canvas = QWidget(host)
    state = RadialMenuStateMachine()
    wheel = RadialWheelWidget(state, canvas)
    host.show()
    gui.processEvents()
    try:
        initial = shared_motion_clock().subscriber_count()
        _open(state, wheel, QPointF(15, 22))
        canvas.deleteLater()
        QCoreApplication.sendPostedEvents(canvas, QEvent.Type.DeferredDelete)
        assert not state.is_open
        assert shared_motion_clock().subscriber_count() == initial
    finally:
        host.close()
