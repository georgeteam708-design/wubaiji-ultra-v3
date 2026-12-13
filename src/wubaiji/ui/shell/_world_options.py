"""Embedded game options. The stage owns positioning, visibility and focus on return."""

from __future__ import annotations

import logging
from dataclasses import replace
from functools import partial
from typing import Any, Final

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QHideEvent, QKeyEvent, QKeySequence, QPainter, QPaintEvent, QPen, QResizeEvent
from PySide6.QtWidgets import QAbstractButton, QWidget

from wubaiji.infrastructure.world_quality import (
    QUALITY_PRESETS,
    RENDER_SCALES,
    QualitySnapshot,
    WorldQuality,
    apply_quality,
    restore_quality,
    snapshot_quality,
)
from wubaiji.ui.theme.icons import resolve_repo_root
from wubaiji.ui.theme.painting import chamfer_path, paint_canvas_bed, ui_font
from wubaiji.ui.theme.tokens import BRAND_ORANGE

from ._world_home import tone
from ._world_options_art import Preview
from ._world_options_controls import Option, OptionKey, OptionRow
from ._world_options_preferences import WorldPreferences, initialize_music_volume, load_preferences, save_preferences
from ._world_options_preferences import apply_preferences as preview_preferences

_LOG = logging.getLogger(__name__)
_TABS: Final = (("舞台画质", "device-desktop"), ("光影与水景", "ripple"), ("声音与动效", "headphones"))
_PAGES: Final = (
    (
        Option(
            "preset",
            "画质预设",
            "adjustments",
            "切换预设会重置画质和水景分项。",
            (("performance", "流畅"), ("balanced", "均衡"), ("quality", "高画质")),
        ),
        Option(
            "aa",
            "抗锯齿与缩放",
            "aperture",
            "原生使用 SMAA。FSR 1 固定为 77%，自动模式随负载调整。",
            (("native", "手动"), ("fsr1", "FSR 1"), ("auto", "自动")),
        ),
        Option(
            "scale",
            "渲染比例",
            "device-desktop",
            "选档切换至手动，低于 100% 启用 FSR 1。",
            tuple((value, f"{value}%") for value in RENDER_SCALES),
        ),
        Option("bloom", "辉光", "sun", "关闭可减轻强光周围的光晕。"),
        Option("shadows", "聚光灯阴影", "shadow", "灯具密集时开销较高。现场性能模式会跳过此效果。"),
    ),
    (
        Option("ssr", "屏幕空间反射", "contrast", "只能反射画面内的物体。现场性能模式会跳过此效果。"),
        Option("reflection", "水面倒影", "ripple", "关闭可减少水面镜像的渲染开销。"),
        Option("splash", "接触水花", "droplet", "水柱落入水面时溅起水花。"),
        Option("rain", "降水细节", "cloud-rain", "精简模式减少雨雪粒子数量。", ((False, "精简"), (True, "完整"))),
    ),
    (
        Option("sound", "操作音效", "headphones", "舞台操作和工作台模式切换提示音。"),
        Option("volume", "音效音量", "wave-sine", "拖动调整，方向键每次调整 5%。", ()),
        Option("music_volume", "菜单音乐", "music", "独立调节菜单音乐，设为 0% 关闭。", ()),
        Option(
            "reduced_motion",
            "减弱动效",
            "wind",
            "减少界面动画和进场镜头移动。",
            ((None, "跟随系统"), (True, "开启"), (False, "关闭")),
        ),
    ),
)
_SOUNDS: Final = (
    ("listen", "进入舞台", "enter"),
    ("listen_map", "选择星球", "map"),
    ("listen_place", "放置设备", "place"),
)
_KEY = Qt.Key
_SUBMIT = (_KEY.Key_Return, _KEY.Key_Enter)
_SWITCH = (_KEY.Key_Q, _KEY.Key_E, _KEY.Key_PageUp, _KEY.Key_PageDown)
_ADJUST = (_KEY.Key_Left, _KEY.Key_Right, _KEY.Key_Home, _KEY.Key_End)
_NAVIGATE = (_KEY.Key_Tab, _KEY.Key_Backtab, _KEY.Key_Up, _KEY.Key_Down)
_SHORTCUTS = (*_SWITCH, *_ADJUST, *_NAVIGATE, *_SUBMIT, _KEY.Key_Space, _KEY.Key_Escape, _KEY.Key_C)
_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def _is_option_key(event: QKeyEvent) -> bool:
    modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
    if modifiers == Qt.KeyboardModifier.ControlModifier:
        return event.key() in _SUBMIT
    if modifiers == Qt.KeyboardModifier.ShiftModifier:
        return event.key() in (_KEY.Key_Tab, _KEY.Key_Backtab)
    return modifiers == Qt.KeyboardModifier.NoModifier and event.key() in _SHORTCUTS


class WorldOptions(QWidget):
    """Keep live feedback reversible until all local preferences have been saved."""

    dismissed = Signal()

    def __init__(self, window: Any, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("worldOptions")
        self.setAccessibleName("游戏选项")
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self._owner = window
        self._close_keys: tuple[QKeySequence, ...] = ()
        self._open = self._previewed = self._save_failed = self._preview_failed = False
        self._saved = self._draft = WorldPreferences()
        self._snapshot: QualitySnapshot | None = None
        self._sample: QualitySnapshot | None = None
        self._refresh = QTimer(self)
        self._refresh.setSingleShot(True)
        self._refresh.timeout.connect(self._read_resolution)
        self._card = QRectF()
        self._preview = Preview(self)
        self._preview.installEventFilter(self)
        self._preview.changed.connect(self.update)
        self._captures: frozenset[str] = frozenset()
        self._audio_status = ""
        self._auditions = tuple(
            OptionKey(key, title, "player-play", self, partial(self._listen, cue)) for key, title, cue in _SOUNDS
        )
        self._page = 0
        self._tabs = tuple(
            OptionKey(f"tab_{i}", title, icon, self, partial(self._select_page, i))
            for i, (title, icon) in enumerate(_TABS)
        )
        self._rows = tuple(tuple(OptionRow(item, self) for item in page) for page in _PAGES)
        self._detail = self._rows[0][0]
        self._actions = (
            OptionKey("defaults", "恢复默认", "restore", self, self._defaults),
            OptionKey("cancel", "取消", "", self, self._cancel),
            OptionKey("apply", "应用并返回", "check", self, self._commit),
        )
        for page in self._rows:
            for row in page:
                row.inspected.connect(partial(self._inspect, row))
                row.selected.connect(partial(self._change, row))
                row.installEventFilter(self)
        for widget in (self, *self._tabs, *self._auditions, *self._actions):
            widget.installEventFilter(self)
        self._select_page(0)
        self._sync()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(900, 620)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(620, 430)

    def _on_stage(self) -> bool:
        world = getattr(self._owner, "world", None)
        orbit = getattr(world, "orbit", getattr(self.parentWidget(), "orbit", None))
        driver = getattr(self._owner, "runtime_driver", None)
        return not getattr(orbit, "active", False) and not getattr(driver, "scene_pending", False)

    def apply_preferences(self) -> None:
        """Restore sound and motion at startup without touching the native scene."""
        prefs = load_preferences(self._owner)
        initialize_music_volume(self._owner, prefs)
        preview_preferences(self._owner, prefs)

    def apply_stage(self) -> None:
        """Reapply saved overrides after a new map has installed its own environment."""
        if not self._on_stage():
            return
        saved = load_preferences(self._owner).quality
        host = self._owner.ctx.render3d
        if saved is not None and not apply_quality(host, saved):
            _LOG.warning("Could not apply saved stage graphics")
        if self._open:
            self._sample = self._snapshot = snapshot_quality(host, saved)
            self._previewed = False
            if self._draft.quality != self._saved.quality:
                self._preview_quality()
            self._sync()

    def begin(self) -> None:
        self.reset()
        manager = getattr(self._owner, "shortcut_manager", None)
        bindings = manager.shortcut_sequences("panel.close_active") if manager is not None else ()
        self._close_keys = tuple(QKeySequence(binding) for binding in bindings)
        self._saved = self._draft = load_preferences(self._owner)
        self._snapshot = snapshot_quality(self._owner.ctx.render3d, self._saved.quality) if self._on_stage() else None
        self._sample = self._snapshot
        directory = resolve_repo_root() / "assets" / "worlds" / "previews"
        self._captures = frozenset(file.name for file in directory.glob("*.png"))
        self._audio_status = ""
        self._open = True
        self._save_failed = self._preview_failed = False
        self._select_page(0)
        self._sync()

    def reset(self) -> None:
        """Cancel an unfinished session. No signal on host-driven dismissal."""
        if not self._open:
            return
        self._open = False
        self._refresh.stop()
        self._preview.set_images("")
        if replace(self._draft, quality=self._saved.quality) != self._saved:
            preview_preferences(self._owner, self._saved)
        if (
            self._previewed
            and self._snapshot is not None
            and self._on_stage()
            and not restore_quality(self._owner.ctx.render3d, self._snapshot)
        ):
            _LOG.warning("Could not restore pre-preview stage graphics")
        self._draft = self._saved
        self._snapshot = None
        self._previewed = False

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        if self.isHidden():
            self.reset()
        super().hideEvent(event)

    def _cancel(self) -> None:
        if self._open:
            self.reset()
            self.dismissed.emit()

    def _commit(self) -> None:
        if not self._open:
            return
        # An explicit Apply also records the initial music level separately from legacy cue muting.
        has_store = getattr(self._owner.ctx, "settings", None) is not None
        if (has_store or self._draft != self._saved) and not save_preferences(self._owner, self._draft):
            self._save_failed = True
            self.update()
            return
        preview_preferences(self._owner, self._draft)
        self._saved = self._draft
        self._previewed = False
        self.reset()
        self.dismissed.emit()

    def _defaults(self) -> None:
        self._set_draft(WorldPreferences(quality=WorldQuality()))

    def _preview_quality(self) -> None:
        quality = self._draft.quality
        if not self._on_stage() or self._snapshot is None or quality is None:
            return
        self._previewed = True
        self._preview_failed = not apply_quality(self._owner.ctx.render3d, quality, self._snapshot)
        self._refresh.start(180)

    def _read_resolution(self) -> None:
        if self._open and self._on_stage():
            self._sample = snapshot_quality(self._owner.ctx.render3d, self._draft.quality)
            self.update()

    def _listen(self, cue: str) -> None:
        if not self._draft.sound:
            self._audio_status = "音效已关闭"
        elif not self._draft.volume:
            self._audio_status = "音量为零"
        else:
            played = self._owner.sound_player.play_world(cue)
            self._audio_status = "" if played else "暂时无法试听"
        self.update()

    def _set_draft(self, prefs: WorldPreferences) -> None:
        if not self._open or prefs == self._draft:
            return
        previous, self._draft = self._draft, prefs
        self._save_failed = False
        if previous.quality != prefs.quality:
            self._preview_quality()
        if replace(previous, quality=prefs.quality) != prefs:
            preview_preferences(self._owner, prefs)
            self._audio_status = ""
        self._sync()

    def _quality(self, prefs: WorldPreferences) -> WorldQuality:
        return prefs.quality or (self._snapshot.quality if self._snapshot else WorldQuality())

    def _change(self, row: OptionRow, value: Any) -> None:
        self._inspect(row)
        key = row.spec.key
        if key == "preset":
            prefs = replace(self._draft, quality=QUALITY_PRESETS[value])
        elif key == "scale":
            prefs = replace(self._draft, quality=replace(self._quality(self._draft), aa="native", scale=value))
        elif row in self._rows[2]:
            prefs = replace(self._draft, **{key: value})
        else:
            quality = replace(self._quality(self._draft), **{key: value})
            prefs = replace(self._draft, quality=quality)
        self._set_draft(prefs)

    def _sync(self) -> None:
        for index, page in enumerate(self._rows):
            current = self._draft if index == 2 else self._quality(self._draft)
            saved = self._saved if index == 2 else self._quality(self._saved)
            for row in page:
                value = getattr(current, row.spec.key)
                if row.spec.key == "scale":
                    quality = self._quality(self._draft)
                    if quality.aa != "native":
                        value = "77%" if quality.aa == "fsr1" else "动态"
                    row.sync(
                        value,
                        (quality.scale, quality.aa)
                        != (self._quality(self._saved).scale, self._quality(self._saved).aa),
                    )
                else:
                    row.sync(value, value != getattr(saved, row.spec.key))
        self._show_example()
        self.update()

    def _inspect(self, row: OptionRow) -> None:
        if self._detail != row:
            self._detail = row
            self._show_example()
            self.update()

    def _show_example(self) -> None:
        if not self._open or self._page == 2:
            return
        key = self._detail.spec.key
        quality = self._quality(self._draft)
        pair: tuple[str, str] = ("", "")
        captions = ("", "")
        if key == "preset":
            mid = quality.preset == "balanced"
            pair = ("balanced.png" if mid else "performance.png", "quality.png")
            captions = ("均衡" if mid else "流畅", "高画质")
        elif key == "aa":
            pair = ("fsr1.png", "native.png")
            captions = ("FSR 1", "原生")
        elif key == "scale":
            scale = quality.scale if quality.aa == "native" and quality.scale != 100 else 50
            pair = (f"scale_{scale}.png", "scale_100.png")
            captions = (f"{scale}%", "100%")
        elif key in ("bloom", "reflection"):
            pair = (f"{key}_off.png", f"{key}_on.png")
            captions = ("关闭", "开启")
        if all(name in self._captures for name in pair):
            self._preview.set_images(*pair, crop=key in ("aa", "scale"), labels=captions)
        else:
            candidates = (*pair, "quality.png", "balanced.png", "performance.png", "native.png")
            single = next((name for name in candidates if name in self._captures), "")
            self._preview.set_images(single, crop=single.startswith(("scale_", "native", "fsr1")), labels=("", ""))

    def _select_page(self, index: int) -> None:
        self._page = index % len(self._tabs)
        for i, tab in enumerate(self._tabs):
            tab.setChecked(i == self._page)
            for row in self._rows[i]:
                row.setVisible(i == self._page)
        self._detail = self._rows[self._page][0]
        for audition in self._auditions:
            audition.setVisible(self._page == 2)
        self._preview.setVisible(self._page != 2)
        self._show_example()
        if self._open:
            self._detail.setFocus(Qt.FocusReason.TabFocusReason)
        self.update()

    def _navigate(self, target: QWidget, key: int) -> None:
        reverse = key in (_KEY.Key_Up, _KEY.Key_Backtab)
        rows = self._rows[self._page]
        extras: tuple[QWidget, ...] = self._auditions if self._page == 2 else ()
        if self._page != 2 and self._preview.comparing:
            extras = (self._preview,)
        items = (*self._tabs, *rows, *extras, *self._actions) if key in (_KEY.Key_Tab, _KEY.Key_Backtab) else rows
        index = -1 if reverse else 0
        if target in items:
            index = (items.index(target) + (-1 if reverse else 1)) % len(items)
        items[index].setFocus(Qt.FocusReason.TabFocusReason)

    def _handle_key(self, target: QWidget, event: QKeyEvent) -> None:
        key = event.key()
        if event.isAutoRepeat() and key not in (*_NAVIGATE, *_ADJUST):
            return
        if key == _KEY.Key_Escape:
            self._cancel()
        elif key == _KEY.Key_C:
            destination = self._detail if target is self._preview else self._preview
            destination.setFocus(Qt.FocusReason.TabFocusReason)
        elif key in _SUBMIT and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._commit()
        elif key in (*_SUBMIT, _KEY.Key_Space):
            if isinstance(target, QAbstractButton):
                target.click()
        elif key in _SWITCH:
            self._select_page(self._page + (-1 if key in (_KEY.Key_Q, _KEY.Key_PageUp) else 1))
        elif key in _NAVIGATE:
            backwards = key == _KEY.Key_Tab and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            self._navigate(target, _KEY.Key_Backtab if backwards else key)
        elif key in _ADJUST:
            delta = -1 if key in (_KEY.Key_Left, _KEY.Key_Home) else 1
            edge = key in (_KEY.Key_Home, _KEY.Key_End)
            if isinstance(target, OptionRow):
                target.step(delta, edge=edge)
            else:
                group = (
                    self._tabs
                    if target in self._tabs
                    else self._auditions
                    if target in self._auditions
                    else self._actions
                )
                index = (0 if delta < 0 else -1) if edge else (group.index(target) + delta) % len(group)
                group[index].setFocus(Qt.FocusReason.TabFocusReason)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if not self._open or not isinstance(watched, QWidget):
            return False
        if event.type() == QEvent.Type.FocusIn and isinstance(watched, OptionRow):
            self._inspect(watched)
        if not isinstance(event, QKeyEvent):
            return False
        # Claim ShortcutOverride before checking local keys, including remapped editor shortcuts.
        event.accept()
        if event.type() != QEvent.Type.KeyPress:
            return True
        if not _is_option_key(event):
            if (
                self._close_keys
                and not event.isAutoRepeat()
                and QKeySequence(event.keyCombination()) in self._close_keys
            ):
                self._cancel()
            return True
        if event.key() == _KEY.Key_C and (self._page == 2 or not self._preview.comparing):
            return True
        if watched is self._preview and event.key() in (*_ADJUST, _KEY.Key_Space):
            return False
        self._handle_key(self._detail if watched is self else watched, event)
        return True

    @property
    def _compact(self) -> bool:
        return self.width() < 780 or self.height() < 540

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        w, h = self.width(), self.height()
        compact = self._compact
        margin, gap, head, top, bottom = (14, 6, 60, 92, 83) if compact else (26, 10, 78, 124, 112)
        tab_w = min(158, (w - 2 * margin - 149) // 3)
        for i, button in enumerate(self._tabs):
            button.setGeometry(w - margin - tab_w * (3 - i), margin // 2 + 3, tab_w - 3, head - margin - 6)
        card_w = round(w * (0.36 if w < 780 else 0.39))
        height = h - top - bottom
        self._card = QRectF(w - margin - card_w, top, card_w, height)
        image_h = min(round(card_w * 9 / 16), height - 108)
        self._preview.setGeometry(int(self._card.x()), top, card_w, image_h)
        side = 14 if compact else 24
        button_h = 40 if compact else 50
        for i, button in enumerate(self._auditions):
            y = int(self._card.center().y()) - button_h // 2 + (i - 1) * (button_h + gap)
            button.setGeometry(int(self._card.x()) + side, y, card_w - 2 * side, button_h)
        width = int(self._card.x()) - margin - gap * 2
        for page in self._rows:
            for i, row in enumerate(page):
                start = round((height + gap) * i / len(page))
                end = round((height + gap) * (i + 1) / len(page))
                row.setGeometry(margin, top + start, width, end - start - gap)
        action_h = 36 if compact else 44
        y = h - margin - action_h
        primary = 131 if compact else 164
        cancel = 79 if compact else 100
        self._actions[0].setGeometry(margin, y, 122 if compact else 140, action_h)
        self._actions[1].setGeometry(w - margin - primary - gap - cancel, y, cancel, action_h)
        self._actions[2].setGeometry(w - margin - primary, y, primary, action_h)

    def _status(self) -> str:
        if self._save_failed:
            return "保存失败，请重试"
        if self._preview_failed:
            return "画质预览失败"
        if self._draft != self._saved:
            return "未应用"
        return ""

    def _resolution(self) -> str:
        if self._page == 2:
            return ""
        if self._snapshot is None:
            return "载入舞台时应用"
        if self._snapshot.cad:
            return "CAD 视图固定为 100%"
        sample = self._sample
        if sample and sample.render_size and sample.output_size and not self._refresh.isActive():
            rw, rh = sample.render_size
            ow, oh = sample.output_size
            return f"渲染  {rw} × {rh}     输出  {ow} × {oh}"
        return ""

    def _paint_header(self, p: QPainter) -> None:
        compact = self._compact
        margin = self._actions[0].x()
        head = 60 if compact else 78
        p.fillRect(1, 1, self.width() - 2, head, tone("surface"))
        p.fillRect(1, head, self.width() - 2, 1, tone("hairline"))
        p.fillRect(margin, head // 2 - 13, 5, 26, QColor(BRAND_ORANGE))
        p.setFont(ui_font(15 if compact else 18, bold=True))
        p.setPen(tone("ink"))
        p.drawText(QRectF(margin + 16, 0, 130, head), _LEFT, "游戏选项")
        band = QRectF(margin, head, self.width() - margin * 2, self._card.y() - head)
        p.setFont(ui_font(9 if compact else 10, bold=True))
        p.setPen(tone("muted_selected"))
        p.drawText(band, _LEFT, self._resolution())
        p.setPen(tone("status_err" if self._save_failed else "accent" if self._draft != self._saved else "muted"))
        p.setFont(ui_font(9, bold=self._draft != self._saved))
        p.drawText(band, _RIGHT, self._status())

    def _paint_help(self, p: QPainter) -> None:
        card = self._card
        compact = self._compact
        pad = 12 if compact else 19
        frame = chamfer_path(card.adjusted(0.5, 0.5, -0.5, -0.5), 7)
        p.fillPath(frame, tone("surface"))
        p.strokePath(frame, QPen(tone("hairline"), 1))
        if self._page == 2:
            cap = self._auditions[0].y() - card.y()
            p.setPen(tone("ink"))
            p.setFont(ui_font(10 if compact else 12, bold=True))
            p.drawText(QRectF(card.left(), card.top(), card.width(), cap), Qt.AlignmentFlag.AlignCenter, "音效试听")
            p.setPen(tone("accent"))
            p.setFont(ui_font(9))
            p.drawText(
                QRectF(card.left(), card.bottom() - cap, card.width(), cap),
                Qt.AlignmentFlag.AlignCenter,
                self._audio_status,
            )
            return
        area = card.adjusted(pad, self._preview.height() + 2, -pad, -pad)
        if not self._preview.size_text:
            p.setFont(ui_font(9 if compact else 10))
            p.setPen(tone("muted_selected"))
            p.drawText(card.adjusted(pad, pad, -pad, -pad), _LEFT | Qt.TextFlag.TextWordWrap, self._detail.spec.help)
            return
        line_h = 29 if compact else 39
        p.setFont(ui_font(8.5 if compact else 9.5, bold=True))
        p.setPen(tone("muted"))
        label = "固定示例"
        line = QRectF(area.x(), area.y(), area.width(), line_h)
        p.drawText(line, _LEFT, label)
        sizes = self._preview.size_text
        if self._preview.pixel_zoom > 1:
            sizes += f"  ·  {self._preview.pixel_zoom}×"
        if p.fontMetrics().horizontalAdvance(label + sizes) > line.width() - 6:
            sizes = sizes.replace(" ", "")
        p.drawText(line, _RIGHT, sizes)
        p.fillRect(QRectF(area.x(), line.bottom(), area.width(), 1), tone("hairline"))
        p.setPen(tone("muted_selected"))
        p.setFont(ui_font(9 if compact else 10))
        body = area.adjusted(0, line_h + (8 if compact else 14), 0, 0)
        p.drawText(body, Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, self._detail.spec.help)

    def _paint_hints(self, p: QPainter) -> None:
        x = self._actions[0].x()
        box = QRectF(x, self._card.bottom(), self.width() - 2 * x, self._actions[0].y() - self._card.bottom())
        p.setPen(tone("muted"))
        p.setFont(ui_font(8.5 if self._compact else 9))
        compare = "      C  对比" if self._page < 2 and self._preview.comparing else ""
        p.drawText(box, _LEFT, "Q / E  切页      ↑ ↓  选择      ← →  调整" + compare)
        p.drawText(box, _RIGHT, "Esc  取消      Ctrl + Enter  应用")

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            box = QRectF(self.rect())
            paint_canvas_bed(p, box, style="cream")
            p.fillRect(box, tone("panel"))
            self._paint_header(p)
            self._paint_help(p)
            self._paint_hints(p)
            p.setPen(QPen(tone("border"), 1))
            p.drawRect(box.adjusted(0.5, 0.5, -0.5, -0.5))
