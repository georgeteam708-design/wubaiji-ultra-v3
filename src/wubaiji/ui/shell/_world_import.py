"""Embedded, local-only world model selection. No document, renderer or shell launches."""

from __future__ import annotations

import ctypes
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from threading import Event
from typing import Any, Final

from PySide6.QtCore import (
    QEvent,
    QMimeData,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRectF,
    QRunnable,
    QSize,
    QSortFilterProxyModel,
    QStringListModel,
    Qt,
    QThreadPool,
    Signal,
    Slot,
)
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QKeyEvent, QPainter, QPaintEvent, QPen, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from wubaiji.infrastructure.scene_snapshot import local_model_path
from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.painting import chamfer_path, mono_font, qcolor, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import RHINE_PALETTE

from ._world_brush import PlacementLabel
from ._world_home import Key, Surface, raised

_TYPES: Final = (".glb", ".gltf", ".fbx", ".obj")
_FORMATS: Final = "GLB · glTF · FBX · OBJ"
_LOCAL_ONLY: Final = "请选择本机文件夹或本地模型"
_UNSUPPORTED: Final = "请选择 GLB、glTF、FBX 或 OBJ 模型"
_LEFT: Final = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter


def _home() -> Path:
    return Path.home()


class _LocationError(ValueError):
    """Short local messages safe to show in the game's status strip."""


def _path(raw: str, base: Path) -> Path:
    """Reject URI, device and share syntax before any filesystem calls."""
    text = raw.strip().strip('"')
    windows = PureWindowsPath(text)
    if not text or "\0" in text or text.startswith(("\\", "//")) or ":" in text[len(windows.drive) :]:
        raise ValueError(_LOCAL_ONLY)
    path = Path(text)
    if windows.drive and not path.is_absolute():
        raise ValueError(_LOCAL_ONLY)
    if sys.platform == "win32" and (os.path.isreserved(text) or (windows.root and not windows.drive)):
        raise ValueError(_LOCAL_ONLY)
    path = Path(os.path.normpath(base / path))
    if not path.is_absolute() or path.anchor.startswith(("\\", "//")):
        raise ValueError(_LOCAL_ONLY)
    return path


def _local_disk(path: Path) -> bool:
    if sys.platform != "win32":
        return path.is_absolute()
    # GetDriveTypeW distinguishes local removable, fixed, optical and RAM disks from mapped shares.
    return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(path.anchor)) in (2, 3, 5, 6)


def _linked(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(
        attributes & (stat.FILE_ATTRIBUTE_OFFLINE | stat.FILE_ATTRIBUTE_REPARSE_POINT)
    )


def _checked(path: Path) -> Path:
    """Walk from the root, refusing a link before looking into its target."""
    if not path.is_absolute() or path.anchor.startswith(("\\", "//")) or not _local_disk(path):
        raise _LocationError(_LOCAL_ONLY)
    for part in (*reversed(path.parents), path):
        if _linked(part.lstat()):
            raise _LocationError("请选择本地原文件，无法浏览链接或云端占位文件")
    if path.is_dir():
        return path
    if path.suffix.lower() not in _TYPES:
        raise _LocationError(_UNSUPPORTED)
    return local_model_path(str(path), None)


@dataclass(frozen=True, slots=True)
class _Result:
    folder: Path
    folders: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    selection: str = ""
    accepted: Path | None = None
    error: str = ""
    drives: bool = False


def _read(path: Path, stop: Event, confirm: bool) -> _Result:
    target = _checked(path)
    directory = target.is_dir()
    if confirm:
        if directory:
            raise _LocationError(_UNSUPPORTED)
        return _Result(target.parent, accepted=target)
    folder = target if directory else target.parent
    folders: list[str] = []
    models: list[str] = []
    # One directory only. Do not request shell thumbnails or follow shortcuts.
    with os.scandir(folder) as entries:
        for entry in entries:
            if stop.is_set():
                return _Result(folder)
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                if not is_dir and not entry.name.lower().endswith(_TYPES):
                    continue
                info = entry.stat(follow_symlinks=False)
                if _linked(info) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_SYSTEM:
                    continue
                if is_dir:
                    folders.append(entry.name)
                elif stat.S_ISREG(info.st_mode):
                    models.append(entry.name)
            except OSError:
                continue
    folders.sort(key=str.casefold)
    models.sort(key=str.casefold)
    return _Result(folder, tuple(folders), tuple(models), "" if directory else target.name)


class _Delivery(QObject):
    ready = Signal(object, object)


class _Scan(QRunnable):
    def __init__(self, path: Path | None, confirm: bool, token: Event, delivery: _Delivery) -> None:
        super().__init__()
        self.path, self.confirm, self.token, self.delivery = path, confirm, token, delivery

    def run(self) -> None:
        if self.token.is_set():
            return
        try:
            if self.path is None:
                volumes = os.listdrives() if sys.platform == "win32" else ["/"]
                result = _Result(_home(), folders=tuple(p for p in volumes if _local_disk(Path(p))), drives=True)
            else:
                result = _read(self.path, self.token, self.confirm)
        except _LocationError as exc:
            result = _Result(self.path or _home(), error=str(exc))
        except (OSError, ValueError):
            result = _Result(self.path or _home(), error="文件已移动或无法访问，请检查路径")
        if not self.token.is_set():
            self.delivery.ready.emit(self.token, result)


class _Row(QStyledItemDelegate):
    def __init__(self, parent: QListView) -> None:
        super().__init__(parent)
        self.folders: frozenset[str] = frozenset()
        self.folder = load_tabler_icon("folder", size=18, color=RHINE_PALETTE["accent_pressed"])
        self.model = load_tabler_icon("cube", size=18, color=RHINE_PALETTE["accent"])

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> QSize:  # noqa: N802
        return QSize(80, 32)

    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        name = str(index.data())
        folder = name in self.folders
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect).adjusted(3, 1, -3, -1)
        shape = chamfer_path(rect, 5)
        painter.fillPath(shape, qcolor("selected_soft" if selected else "surface_hover" if hover else "surface"))
        if selected:
            painter.strokePath(shape, QPen(qcolor("brand_orange"), 1))
        glyph = self.folder if folder else self.model
        glyph.paint(painter, option.rect.x() + 12, option.rect.y() + 7, 18, 18)
        painter.setFont(ui_font(9.5, bold=selected))
        painter.setPen(qcolor("ink"))
        space = rect.adjusted(35, 0, -74, 0)
        label = painter.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, int(space.width()))
        painter.drawText(space, _LEFT, label)
        painter.setFont(mono_font(9, bold=True))
        painter.setPen(qcolor("muted_selected" if folder else "accent"))
        tag = "›" if folder else Path(name).suffix[1:].upper()
        painter.drawText(rect.adjusted(0, 0, -10, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, tag)
        painter.restore()


class _ImportKey(Key):
    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        super().paintEvent(event)
        if not self.isEnabled():
            with QPainter(self) as painter:
                painter.setOpacity(0.55)
                painter.fillRect(self.rect(), qcolor("panel"))


class _Models(QListView):
    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.selectionModel() and self.selectionModel().hasSelection():
            self.scrollTo(self.currentIndex())


class WorldImport(Surface):
    """A native sibling above the game's existing DX12 surface. Only confirmation emits a path."""

    chosen = Signal(str)
    cancelled = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("worldImport")
        self.setAcceptDrops(True)
        self.hide()
        self._folder = _home()
        self._active = False
        self._token: Event | None = None
        self._delivery = _Delivery()
        self._delivery.ready.connect(self._receive, Qt.ConnectionType.QueuedConnection)
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(14, 12, 14, 12)
        self._root.setSpacing(8)
        header = QHBoxLayout()
        self._root.addLayout(header)
        title = QLabel("导入本地模型", self)
        set_widget_semantic_props(title, role="card_title", repolish=False)
        header.addWidget(title)
        self._formats = QLabel(_FORMATS, self)
        set_widget_semantic_props(self._formats, role="muted", repolish=False)
        header.addWidget(self._formats)
        header.addStretch()
        self._search = self._edit("Search", "筛选文件名或格式")
        self._search.setMaximumWidth(220)
        header.addWidget(self._search, 1)
        nav = QHBoxLayout()
        nav.setSpacing(4)
        self._root.addLayout(nav)
        self._home = self._button("Home", "主目录", "home", lambda: self._open(_home()))
        self._drives = self._button("Drives", "本机", "device-desktop", lambda: self._open(None))
        self._up = self._button("Up", "上级", "folder-up", self._parent)
        self._path = self._edit("Path", "输入本地文件夹或模型完整路径")
        self._go = self._button("Go", "前往", "arrow-right", self._navigate)
        for item in (self._drives, self._home, self._up, self._path, self._go):
            nav.addWidget(item, int(item is self._path))
        self._path.returnPressed.connect(self._navigate)
        self._path.textEdited.connect(self._editing)
        self._list = _Models(self)
        self._list.setObjectName("worldImportList")
        self._list.setAccessibleName("文件夹和三维模型")
        self._list.setAcceptDrops(False)
        self._list.viewport().setAcceptDrops(False)
        self._list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._list.setLayoutMode(QListView.LayoutMode.Batched)
        self._list.setUniformItemSizes(True)
        self._list.setMouseTracking(True)
        self._list.setMinimumHeight(30)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._delegate = _Row(self._list)
        self._list.setItemDelegate(self._delegate)
        self._names = QStringListModel(self)
        self._proxy = QSortFilterProxyModel(self)
        self._proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._proxy.setSourceModel(self._names)
        self._list.setModel(self._proxy)
        self._list.activated.connect(self._activate)
        self._list.selectionModel().selectionChanged.connect(self._selection)
        self._search.textChanged.connect(self._filter)
        self._root.addWidget(self._list, 1)
        self._status = PlacementLabel(self)
        self._status.setObjectName("worldImportStatus")
        set_widget_semantic_props(self._status, role="muted", repolish=False)
        footer = QHBoxLayout()
        self._root.addLayout(footer)
        self._cancel = self._button("Cancel", "取消", "x", self._dismiss)
        self._confirm = self._button("Confirm", "导入模型", "file-import", self._accept, primary=True)
        footer.addWidget(self._status, 1)
        footer.addWidget(self._cancel)
        footer.addWidget(self._confirm)
        self._confirm.setEnabled(False)
        for child in (
            self._drives,
            self._home,
            self._up,
            self._path,
            self._go,
            self._list,
            self._search,
            self._cancel,
            self._confirm,
        ):
            child.installEventFilter(self)

    def _edit(self, name: str, hint: str) -> QLineEdit:
        edit = QLineEdit(self)
        edit.setObjectName("worldImport" + name)
        edit.setAccessibleName(hint)
        edit.setPlaceholderText(hint)
        edit.setClearButtonEnabled(True)
        edit.setAcceptDrops(False)
        edit.setMinimumWidth(40)
        edit.setFixedHeight(32)
        return edit

    def _button(self, name: str, title: str, icon: str, action: Any, *, primary: bool = False) -> Key:
        button = _ImportKey(title, icon, self, action, primary=primary)
        button.setObjectName("worldImport" + name)
        button.setFixedHeight(32)
        button.setToolTip(title)
        return button

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        small = self.width() < 500
        self._formats.setVisible(not small)
        self._root.setContentsMargins(*(8, 6, 8, 6) if small else (14, 12, 14, 12))
        self._root.setSpacing(5 if small else 8)
        for button in (self._drives, self._home, self._up, self._go):
            button.setFixedWidth(34 if small else 74)
            button.setText("" if small else button.accessibleName())
        self._cancel.setFixedWidth(58 if small else 88)
        self._confirm.setFixedWidth(90 if small else 118)

    def begin(self) -> None:
        self._active = True
        raised(self)
        self.show()
        self._open(self._folder)
        self._path.setFocus()
        self._path.selectAll()

    def _stop(self) -> None:
        if self._token is not None:
            self._token.set()
            self._token = None

    def reset(self) -> None:
        self._active = False
        self._stop()
        self.hide()
        self._names.setStringList([])
        self._delegate.folders = frozenset()
        self._search.clear()
        self._confirm.setEnabled(False)

    def _dismiss(self) -> None:
        if self._active:
            self.reset()
            self.cancelled.emit()

    @Slot()
    def _editing(self) -> None:
        self._stop()
        self._list.setEnabled(True)
        self._search.setEnabled(True)
        self._list.clearSelection()
        self._confirm.setEnabled(False)
        self._status.describe("回车前往本地路径")

    def _navigate(self) -> None:
        try:
            self._open(_path(self._path.text(), self._folder))
        except ValueError as exc:
            self._editing()
            self._status.describe(str(exc))

    def _parent(self) -> None:
        self._open(None if self._folder == self._folder.parent else self._folder.parent)

    def _open(self, path: Path | None, *, confirm: bool = False) -> None:
        if not self._active:
            return
        self._stop()
        self._token = Event()
        self._list.clearSelection()
        self._list.setEnabled(False)
        self._search.setEnabled(False)
        self._confirm.setEnabled(False)
        self._path.setText(str(path) if path else "")
        self._status.describe("正在检查模型…" if confirm else "正在读取目录…")
        QThreadPool.globalInstance().start(_Scan(path, confirm, self._token, self._delivery))

    @Slot(object, object)
    def _receive(self, token: Event, result: _Result) -> None:
        if not self._active or self._token is not token:
            return
        self._token = None
        self._list.setEnabled(True)
        self._search.setEnabled(True)
        if result.error:
            self._path.setText(str(self._folder))
            self._status.describe(result.error)
        elif result.accepted:
            self.reset()
            self.chosen.emit(str(result.accepted))
        else:
            self._folder = result.folder
            self._path.setPlaceholderText("本机 · 选择本地磁盘" if result.drives else self._path.accessibleName())
            directory = "" if result.drives else str(result.folder)
            if directory != self._path.text():
                self._path.setText(directory)
            self._up.setEnabled(not result.drives)
            self._search.clear()
            self._delegate.folders = frozenset(result.folders)
            self._names.setStringList([*result.folders, *result.models])
            self._list.scrollToTop()
            if result.selection in result.models:
                self._list.setCurrentIndex(
                    self._proxy.index(len(result.folders) + result.models.index(result.selection), 0)
                )
            self._selection()

    @Slot(str)
    def _filter(self, text: str) -> None:
        self._list.clearSelection()
        self._proxy.setFilterFixedString(text.strip())
        self._selection()

    @Slot()
    def _selection(self) -> None:
        selected = self._list.selectedIndexes()
        self._confirm.setEnabled(bool(selected) and self._token is None)
        if not selected:
            self._confirm.setText("导入模型")
            self._status.describe("没有匹配的模型或文件夹" if not self._proxy.rowCount() else "双击打开 · 也可拖入模型")
            return
        name = str(selected[0].data())
        self._confirm.setText("进入目录" if name in self._delegate.folders else "导入模型")
        self._status.describe(name)

    def _accept(self) -> None:
        selected = self._list.selectedIndexes()
        if selected:
            self._activate(selected[0])

    def _activate(self, index: QModelIndex) -> None:
        if index.isValid() and self._token is None:
            name = str(index.data())
            self._open(self._folder / name, confirm=name not in self._delegate.folders)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if self._active and isinstance(event, QKeyEvent):
            key = event.key()
            if event.type() == QEvent.Type.ShortcutOverride:
                event.accept()
                return True
            if event.type() == QEvent.Type.KeyPress:
                if key == Qt.Key.Key_Escape:
                    self._dismiss()
                    return True
                if key == Qt.Key.Key_Backspace and watched is self._list:
                    self._up.click()
                    return True
                if key in (Qt.Key.Key_L, Qt.Key.Key_F) and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
                    edit = self._path if key == Qt.Key.Key_L else self._search
                    edit.setFocus()
                    edit.selectAll()
                    return True
        return super().eventFilter(watched, event)

    def _dropped(self, data: QMimeData) -> Path | None:
        urls = data.urls()
        if not self._active or len(urls) != 1:
            return None
        url = urls[0]
        if not url.isLocalFile() or url.host() or url.hasQuery() or url.hasFragment():
            return None
        try:
            path = _path(url.toLocalFile(), self._folder)
        except ValueError:
            return None
        return path if path.suffix.lower() in _TYPES else None

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.possibleActions() & Qt.DropAction.CopyAction and self._dropped(event.mimeData()):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        if event.possibleActions() & Qt.DropAction.CopyAction and (path := self._dropped(event.mimeData())):
            self._open(path)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
