"""Transport, add-track actions and positioning shared by the two timeline views."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable
from operator import attrgetter

from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QMenu, QPushButton, QScrollBar, QToolButton, QWidget

from wubaiji.domain.enums import TrackKind
from wubaiji.domain.timeline import Track
from wubaiji.ui.theme.icons import load_toolbar_icon
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .viewmodel import ALL_CANONICAL_TRACK_KINDS, TRACK_KIND_META, TrackLaneRow


def icon_button(
    icon_key: str, tooltip: str, parent: QWidget, *, object_name: str = "", checkable: bool = False
) -> QToolButton:
    button = QToolButton(parent)
    button.setObjectName(object_name)
    button.setCheckable(checkable)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    button.setIcon(load_toolbar_icon(icon_key, size=16))
    button.setIconSize(QSize(16, 16))
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon_key == "play":
        button.setMinimumWidth(72)
        button.setFixedHeight(26)
    else:
        button.setFixedSize(30, 26)
        set_widget_semantic_props(button, role="tool", repolish=False)
    return button


def sync_play_button(button: QToolButton, playing: bool) -> None:
    if button.property("active") == ("true" if playing else "false"):
        return
    title = "暂停" if playing else "播放"
    button.setText(title)
    button.setAccessibleName(title)
    button.setIcon(load_toolbar_icon("pause" if playing else "play", size=button.iconSize().width()))
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    set_widget_semantic_props(button, active=playing)


def sync_record_button(button: QToolButton, recording: bool) -> None:
    button.setChecked(recording)
    if button.property("active") != ("true" if recording else "false"):
        title = "结束录制" if recording else "开始录制"
        button.setAccessibleName(title)
        set_widget_semantic_props(button, active=recording, variant="danger" if recording else "")


def visible_track_rows(rows: tuple[TrackLaneRow, ...], top: float, height: float) -> tuple[TrackLaneRow, ...]:
    start = bisect_right(rows, top, key=attrgetter("y_bottom"))
    end = bisect_left(rows, top + height, lo=start, key=attrgetter("y_top"))
    return rows[start:end]


def add_track_button(parent: QWidget, add: Callable[[TrackKind], Track], *, menu_only: bool = False) -> QToolButton:
    button = QToolButton(parent)
    button.setObjectName("timelineAddTrackBtn")
    button.setText("+ 轨道")
    button.setToolTip("选择轨道类型" if menu_only else "添加 DMX 轨道，展开选择其他轨道类型")
    button.setAccessibleName("添加轨道")
    button.setMinimumWidth(84)
    button.setFixedHeight(26)
    mode = QToolButton.ToolButtonPopupMode
    button.setPopupMode(mode.InstantPopup if menu_only else mode.MenuButtonPopup)
    set_widget_semantic_props(button, variant="primary", repolish=False)
    if not menu_only:
        button.clicked.connect(lambda: add(TrackKind.DMX))
    menu = QMenu(button)
    for kind in ALL_CANONICAL_TRACK_KINDS:
        name = TRACK_KIND_META[kind][0]
        action = menu.addAction(f"{name} ({kind.value})" if menu_only else name)
        action.triggered.connect(lambda _checked=False, k=kind: add(k))
    button.setMenu(menu)
    return button


def zoom_controls(
    parent: QWidget,
    row: QHBoxLayout,
    zoom_out: Callable[[], float],
    zoom_in: Callable[[], float],
    fit: Callable[[], float],
    *,
    shortcuts: bool = True,
) -> None:
    row.addStretch(1)
    for key, title, hint, action in (
        ("zoom_out", "缩小时间线", " (-)", zoom_out),
        ("zoom_in", "放大时间线", " (=)", zoom_in),
    ):
        btn = icon_button(key, title + hint if shortcuts else title, parent)
        btn.clicked.connect(lambda _checked=False, run=action: run())
        row.addWidget(btn)
    fit_btn = QPushButton("适配", parent)
    fit_btn.setFixedHeight(26)
    fit_btn.setToolTip("适配全部 (F)" if shortcuts else "缩放至全部片段")
    fit_btn.clicked.connect(fit)
    row.addWidget(fit_btn)


class FirstTrackActions(QWidget):
    """Direct choices on the empty canvas. No full-size overlay blocking drops or scrubbing."""

    def __init__(self, canvas: QWidget, add: Callable[[TrackKind], Track]) -> None:
        super().__init__(canvas)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for kind, title in ((TrackKind.DMX, "DMX 轨"), (TrackKind.AUDIO, "音频轨"), (TrackKind.VIDEO, "视频轨")):
            button = QPushButton(title, self)
            button.setObjectName(f"firstTrack_{kind.value}")
            button.setToolTip(f"添加{TRACK_KIND_META[kind][0]}")
            button.setAccessibleName(button.toolTip())
            button.setIcon(load_toolbar_icon("track_add", size=16))
            button.setIconSize(QSize(16, 16))
            button.setMinimumHeight(30)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, k=kind: add(k))
            row.addWidget(button)
        self.hide()

    def sync(self, canvas: QWidget, empty: bool) -> None:
        if not empty:
            if not self.isHidden():
                self.hide()
            return
        size = self.sizeHint()
        if canvas.width() < size.width() + 16 or canvas.height() < size.height() + 12:
            self.hide()
            return
        self.resize(size)
        self.move((canvas.width() - size.width()) // 2, (canvas.height() - size.height()) // 2)
        self.show()


def sync_scrollbar(bar: QScrollBar, page: int, maximum: int, value: float) -> None:
    """Size the thumb to the visible span. Notifications must never seek the view."""
    with QSignalBlocker(bar):
        bar.setPageStep(max(1, page))
        bar.setRange(0, max(0, maximum))
        bar.setValue(int(value))
    bar.setEnabled(maximum > 0)
