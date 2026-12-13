"""A model is chosen entirely within one game window, from a temporary local tree."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from itertools import combinations
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from wubaiji.ui.shell import _world_import as picker
from wubaiji.ui.shell._world_import import WorldImport
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


def _wait(predicate: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not predicate():
        if time.monotonic() > deadline:
            pytest.fail("model scan or selection did not finish")
        QTest.qWait(10)


@pytest.fixture
def panel(gui: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[WorldImport]:
    monkeypatch.setattr(picker, "_home", lambda: tmp_path)
    (tmp_path / "模型区").mkdir()
    for file in ("湖岸 A.GLB", "山体.obj", "船.FBX", "码头.gltf", "模型区/钟楼.glb", "备注.txt"):
        (tmp_path / file).write_bytes(b"local-file-placeholder")
    host = QWidget()
    host.resize(740, 460)
    window = WorldImport(host)
    window.setGeometry(10, 10, 700, 420)
    apply_master_stylesheet(host)
    host.show()
    window.begin()
    _wait(lambda: window._token is None)
    try:
        yield window
    finally:
        window.reset()
        host.close()
        host.deleteLater()
        gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _rows(panel: WorldImport) -> list[str]:
    model = panel._list.model()
    return [model.index(i, 0).data() for i in range(model.rowCount())]


def _choose(panel: WorldImport, name: str) -> None:
    index = panel._proxy.index(_rows(panel).index(name), 0)
    panel._list.setCurrentIndex(index)
    assert panel._confirm.isEnabled()
    panel._confirm.click()
    _wait(lambda: panel._token is None)


def test_navigation_filter_selection_and_absolute_path(panel: WorldImport, tmp_path: Path) -> None:
    assert panel.isVisible()
    assert not panel.isWindow()
    assert panel.window() is panel.parentWidget()
    assert _rows(panel)[0] == "模型区"
    assert set(_rows(panel)[1:]) == {"湖岸 A.GLB", "山体.obj", "船.FBX", "码头.gltf"}
    accepted: list[str] = []
    panel.chosen.connect(accepted.append)
    _choose(panel, "模型区")
    assert not accepted
    assert _rows(panel) == ["钟楼.glb"]
    panel._up.click()
    _wait(lambda: panel._token is None)
    panel._search.setText(".glb")
    assert _rows(panel) == ["湖岸 A.GLB"]
    _choose(panel, "湖岸 A.GLB")
    assert accepted == [str((tmp_path / "湖岸 A.GLB").resolve())]
    assert not panel.isVisible()


def test_manual_path_presets_model_then_rechecks_it_on_confirm(panel: WorldImport, tmp_path: Path) -> None:
    accepted: list[str] = []
    panel.chosen.connect(accepted.append)
    target = tmp_path / "模型区" / "钟楼.glb"
    panel._path.setText(f'"{target}"')
    panel._path.returnPressed.emit()
    _wait(lambda: panel._token is None)
    assert panel._confirm.isEnabled()
    assert not accepted
    target.unlink()
    panel._confirm.click()
    _wait(lambda: panel._token is None)
    assert panel.isVisible()
    assert not panel._confirm.isEnabled()
    assert not accepted
    assert "无法访问" in panel._status.toolTip()
    panel._home.click()
    _wait(lambda: panel._token is None)
    assert _rows(panel)[0] == "模型区"


def _drop(panel: WorldImport, urls: list[QUrl], action: Qt.DropAction = Qt.DropAction.CopyAction) -> bool:
    data = QMimeData()
    data.setUrls(urls)
    button, mods = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    enter = QDragEnterEvent(QPointF(20, 20), action, data, button, mods)
    panel.dragEnterEvent(enter)
    if not enter.isAccepted():
        return False
    drop = QDropEvent(QPointF(20, 20), action, data, button, mods)
    panel.dropEvent(drop)
    assert drop.dropAction() == Qt.DropAction.CopyAction
    return drop.isAccepted()


def test_drop_is_one_local_model_and_requires_confirmation(panel: WorldImport, tmp_path: Path) -> None:
    accepted: list[str] = []
    panel.chosen.connect(accepted.append)
    local = QUrl.fromLocalFile(str(tmp_path / "船.FBX"))
    assert not _drop(panel, [QUrl("https://example.invalid/scene.glb")])
    assert not _drop(panel, [QUrl("file://share.invalid/scene.glb")])
    assert not _drop(panel, [QUrl.fromLocalFile(str(tmp_path / "备注.txt"))])
    assert not _drop(panel, [local, local])
    assert not _drop(panel, [local], Qt.DropAction.MoveAction)
    assert _drop(panel, [local], Qt.DropAction.CopyAction | Qt.DropAction.MoveAction)
    _wait(lambda: panel._token is None)
    assert panel._confirm.isEnabled()
    assert not accepted
    panel._confirm.click()
    _wait(lambda: bool(accepted))
    assert accepted == [str((tmp_path / "船.FBX").resolve())]


def test_unc_and_urls_are_rejected_before_scanning(panel: WorldImport, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("a remote path reached the scan queue")

    monkeypatch.setattr(panel, "_open", forbidden)
    for path in (
        r"\\share.invalid\folder\model.obj",
        "//share.invalid/tree",
        "https://example.invalid/a.glb",
        "file://example.invalid/model.glb",
    ):
        panel._path.setText(path)
        panel._go.click()
        assert not panel._confirm.isEnabled()
        assert "本机" in panel._status.toolTip()


def test_nonlocal_volume_refused_before_directory_access(
    panel: WorldImport, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(picker, "_local_disk", lambda path: False)
    panel._path.setText(str(tmp_path / "模型区"))
    panel._go.click()
    _wait(lambda: panel._token is None)
    assert "本机" in panel._status.toolTip()
    assert _rows(panel)[0] == "模型区"
    assert not panel._confirm.isEnabled()


def test_background_scan_cannot_reopen_a_reset_picker(panel: WorldImport, monkeypatch: pytest.MonkeyPatch) -> None:
    started, release, done = threading.Event(), threading.Event(), threading.Event()
    cancelled: list[bool] = []
    panel.cancelled.connect(lambda: cancelled.append(True))
    scan = picker._read

    def delay(path: Path, stop: threading.Event, confirm: bool) -> picker._Result:
        started.set()
        release.wait(5)
        done.set()
        return scan(path, stop, confirm)

    with monkeypatch.context() as patch:
        patch.setattr(picker, "_read", delay)
        panel._home.click()
        try:
            _wait(started.is_set)
            assert not done.is_set()
            panel.reset()
            assert not cancelled
        finally:
            release.set()
    _wait(done.is_set)
    panel.begin()
    _wait(lambda: panel._token is None)
    assert _rows(panel)[0] == "模型区"
    QApplication.sendEvent(
        panel._path, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    )
    assert cancelled == [True]
    assert not panel.isVisible()
    panel.reset()
    assert cancelled == [True]


def test_controls_fit_and_never_open_a_second_window(panel: WorldImport) -> None:
    last = panel._proxy.index(panel._proxy.rowCount() - 1, 0)
    panel._list.setCurrentIndex(last)
    for w, h in ((700, 420), (500, 300), (420, 268), (320, 230), (700, 420)):
        panel.resize(w, h)
        QApplication.processEvents()
        children = [
            item
            for item in panel.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
            if item.isVisible()
        ]
        for item in children:
            assert not item.isWindow()
            assert panel.rect().contains(item.geometry()), item
        for a, b in combinations(children, 2):
            assert not a.geometry().intersects(b.geometry()), (a.objectName(), b.objectName(), w)
        assert panel._list.viewport().rect().contains(panel._list.visualRect(last))
        assert not panel.grab().isNull()
