"""Canonical 41-shortcut specification catalog and PySide6 `ShortcutManager`.

Design invariants:
- `SHORTCUT_SPECS` is pure Python (ZERO Qt imports at module load time) containing all
  **41 keyboard shortcuts** verbatim from `golden_baselines/feature_ui_parity_manifest.json`.
- `ShortcutManager` binds Qt `QShortcut`s cleanly against user-customizable overrides from
  `ISettingsStore` with zero global singletons.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from wubaiji.ports.services import ISettingsStore


@dataclass(frozen=True, slots=True)
class ShortcutSpec:
    """Single canonical keyboard shortcut entry."""

    action_id: str
    category: str
    action: str
    shortcut: str
    settings_key: str = ""

    @property
    def sequences(self) -> tuple[str, ...]:
        """Split compound documentation entries like `'Ctrl+C / Ctrl+X / Ctrl+V'` into key sequences."""
        return tuple(part.strip() for part in self.shortcut.split("/") if part.strip())


SHORTCUT_SPECS: Final[tuple[ShortcutSpec, ...]] = (
    # 文件 (5)
    ShortcutSpec("file.new", "文件", "新建项目", "Ctrl+N"),
    ShortcutSpec("file.open", "文件", "打开项目", "Ctrl+O"),
    ShortcutSpec("file.save", "文件", "保存", "Ctrl+S"),
    ShortcutSpec("file.save_as", "文件", "另存为", "Ctrl+Shift+S"),
    ShortcutSpec("file.quit", "文件", "退出", "Ctrl+Q"),
    # 编辑 (6)
    ShortcutSpec("edit.undo", "编辑", "撤销", "Ctrl+Z"),
    ShortcutSpec("edit.redo", "编辑", "重做", "Ctrl+Y"),
    ShortcutSpec("edit.select_all", "编辑", "选择全部", "Ctrl+A"),
    ShortcutSpec("edit.delete", "编辑", "删除选中", "Delete"),
    ShortcutSpec("edit.duplicate_clip", "编辑", "复制选中 Clip", "Ctrl+D"),
    ShortcutSpec("edit.find_program", "编辑", "搜索节目", "Ctrl+F"),
    # 视图 (8)
    ShortcutSpec("view.zoom_in", "视图", "放大时间线", "="),
    ShortcutSpec("view.zoom_out", "视图", "缩小时间线", "-"),
    ShortcutSpec("view.zoom_fit", "视图", "适配全部", "F"),
    ShortcutSpec("view.command_palette", "视图", "命令面板", "Ctrl+K"),
    ShortcutSpec("workspace.construction", "视图", "编程视图", "Ctrl+Shift+1", "workspace_construction"),
    ShortcutSpec("workspace.arrangement", "视图", "监控视图", "Ctrl+Shift+2", "workspace_arrangement"),
    ShortcutSpec("workspace.control", "视图", "全功能视图", "Ctrl+Shift+3", "workspace_control"),
    ShortcutSpec("workspace.hide_optional", "视图", "最小视图", "Ctrl+Shift+0"),
    # 面板 (11)
    ShortcutSpec("panel.programmer", "面板", "跳转 Programmer", "Ctrl+1", "panel_programmer"),
    ShortcutSpec("panel.topview", "面板", "跳转 TopView", "Ctrl+2", "panel_topview"),
    ShortcutSpec("panel.effects", "面板", "跳转 效果预设库", "Ctrl+3", "panel_effects"),
    ShortcutSpec("panel.dispatch", "面板", "跳转 调度台", "Ctrl+4", "panel_dispatch"),
    ShortcutSpec("panel.fixture_groups", "面板", "跳转 设备组", "Ctrl+5", "panel_fixture_groups"),
    ShortcutSpec("panel.patch", "面板", "跳转 Patch", "Ctrl+6", "panel_patch"),
    ShortcutSpec("panel.matrix", "面板", "跳转 矩阵幻灯片", "Ctrl+7", "panel_matrix"),
    ShortcutSpec("panel.clip_studio", "面板", "跳转 Clip 附加处理", "Ctrl+8", "panel_clip_studio"),
    ShortcutSpec("panel.network", "面板", "跳转 网络配置", "Ctrl+9", "panel_network"),
    ShortcutSpec("panel.cycle", "面板", "循环切换面板", "Ctrl+Tab"),
    ShortcutSpec("panel.close_active", "面板", "关闭当前面板", "Ctrl+W"),
    # 传输 (5)
    ShortcutSpec("transport.play_pause", "传输", "播放/暂停", "Space"),
    ShortcutSpec("transport.stop", "传输", "停止", "Esc"),
    ShortcutSpec("transport.rewind", "传输", "回到开头", "Home"),
    ShortcutSpec("transport.record", "传输", "录制开关", "R"),
    ShortcutSpec("transport.split_clip", "传输", "分割 Clip", "S"),
    # 时间线 (2)
    ShortcutSpec("timeline.clipboard_ops", "时间线", "复制/剪切/粘贴 Clip", "Ctrl+C / Ctrl+X / Ctrl+V"),
    ShortcutSpec("timeline.place_mode", "时间线", "放置模式", "V"),
    # 帮助 (1)
    ShortcutSpec("help.shortcuts", "帮助", "键盘快捷键", "F1"),
    # 工作区 (3)
    ShortcutSpec("workspace.toggle_ui_mode", "工作区", "切换传统模式 ⇄ 极简模式", "Ctrl+Shift+M", "toggle_ui_mode"),
    ShortcutSpec("workspace.quad", "工作区", "四分屏全能工作区", "Ctrl+Shift+4", "workspace_quad"),
    ShortcutSpec("workspace.maximize_pane", "工作区", "最大化/还原当前面板", "Alt+`", "pane_maximize"),
)

SHORTCUT_SPECS_BY_ID: Final[dict[str, ShortcutSpec]] = {spec.action_id: spec for spec in SHORTCUT_SPECS}


def shortcuts_by_category() -> dict[str, tuple[ShortcutSpec, ...]]:
    """Group all 41 shortcuts preserving their canonical category order."""
    grouped: dict[str, list[ShortcutSpec]] = {}
    for spec in SHORTCUT_SPECS:
        grouped.setdefault(spec.category, []).append(spec)
    return {cat: tuple(items) for cat, items in grouped.items()}


def resolve_shortcut_sequence(
    spec: ShortcutSpec,
    overrides: Mapping[str, str] | None = None,
) -> str:
    """Resolve effective shortcut string applying optional user overrides."""
    if overrides:
        if spec.action_id in overrides and overrides[spec.action_id].strip():
            return overrides[spec.action_id].strip()
        if spec.settings_key and spec.settings_key in overrides and overrides[spec.settings_key].strip():
            return overrides[spec.settings_key].strip()
    return spec.shortcut


CLIPBOARD_SPLIT_ACTION_IDS: Final[tuple[str, ...]] = (
    "timeline.copy",
    "timeline.cut",
    "timeline.paste",
)


def _is_editable_focus_widget(widget: Any) -> bool:
    from PySide6.QtWidgets import (
        QAbstractSpinBox,
        QComboBox,
        QKeySequenceEdit,
        QLineEdit,
        QPlainTextEdit,
        QTextEdit,
    )

    cur = widget
    while cur is not None:
        if isinstance(cur, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QKeySequenceEdit)):
            is_ro = getattr(cur, "isReadOnly", None)
            return not (callable(is_ro) and bool(is_ro()))
        if isinstance(cur, QComboBox) and cur.isEditable():
            return True
        cur = cur.parentWidget() if hasattr(cur, "parentWidget") else None
    return False


def _should_override_shortcut_for_editable(event: Any) -> bool:
    from PySide6.QtCore import Qt

    mods = event.modifiers()
    if mods & Qt.KeyboardModifier.AltModifier:
        return False
    key = event.key()
    ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
    shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
    if ctrl and not shift:
        return key in {
            Qt.Key.Key_A,
            Qt.Key.Key_C,
            Qt.Key.Key_V,
            Qt.Key.Key_X,
            Qt.Key.Key_Z,
            Qt.Key.Key_Y,
        }
    return not ctrl


class ShortcutManager:
    """PySide6 shortcut binder managing all 41 workbench shortcuts cleanly."""

    def __init__(
        self,
        owner: Any,
        *,
        settings: ISettingsStore | None = None,
    ) -> None:
        self._owner = owner
        self._settings = settings
        self._shortcuts: dict[str, list[Any]] = {}
        self._sub_shortcuts: dict[str, list[Any]] = {}
        self._handlers: dict[str, Callable[[], Any]] = {}
        self._override_filter: Any = None
        self._world_escape: Any = None

    def _load_overrides(self) -> Mapping[str, str]:
        if self._settings is None:
            return {}
        raw = self._settings.get("shortcuts", {})
        return raw if isinstance(raw, Mapping) else {}

    def _install_override_filter(self) -> None:
        from PySide6.QtCore import QEvent, QObject
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            return
        owner = self._owner

        class _Filter(QObject):
            def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
                if event.type() == QEvent.Type.ShortcutOverride and isinstance(event, QKeyEvent):
                    focus = QApplication.focusWidget()
                    if (
                        focus is not None
                        and (focus is owner or owner.isAncestorOf(focus))
                        and _is_editable_focus_widget(focus)
                        and _should_override_shortcut_for_editable(event)
                    ):
                        event.accept()
                        return False
                return False

        filt = _Filter(owner)
        app.installEventFilter(filt)
        self._override_filter = filt

    def _make_guarded_slot(self, action_id: str, handler: Callable[[], Any] | None) -> Callable[[], None] | None:
        if handler is None:
            return None

        def _invoke() -> None:
            from PySide6.QtWidgets import QApplication

            focus = QApplication.focusWidget()
            if (
                focus is not None
                and _is_editable_focus_widget(focus)
                and action_id not in ("file.save", "file.open", "file.new", "file.quit", "help.shortcuts")
            ):
                return
            handler()

        return _invoke

    def _create_shortcut(
        self,
        action_id: str,
        single_seq: str,
        fallback_action_id: str,
        *,
        object_name: str,
    ) -> Any:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeySequence, QShortcut

        sc = QShortcut(QKeySequence(single_seq), self._owner)
        sc.setContext(Qt.ShortcutContext.WindowShortcut)
        sc.setObjectName(object_name)
        handler = self._handlers.get(action_id) or self._handlers.get(fallback_action_id)
        if action_id == "transport.stop" and sc.key() == QKeySequence(Qt.Key.Key_Escape):
            # Keep a single Esc binding. A competing child shortcut makes both ambiguous.
            handler = self._handlers.get("shortcut.escape", handler)
            sc.setAutoRepeat(False)
        slot = self._make_guarded_slot(action_id, handler)
        if slot is not None:
            sc.activated.connect(slot)
        return sc

    def bind_all(self, handlers: Mapping[str, Callable[[], Any]]) -> int:
        """Bind all 41 canonical shortcuts to `handlers[action_id]`; return created `QShortcut` count."""
        self.clear()
        self._handlers = dict(handlers)
        overrides = self._load_overrides()
        self._install_override_filter()
        created = 0

        for spec in SHORTCUT_SPECS:
            seq_text = resolve_shortcut_sequence(spec, overrides)
            sequences = tuple(part.strip() for part in seq_text.split("/") if part.strip())
            bucket: list[Any] = []
            if spec.action_id == "timeline.clipboard_ops":
                for idx, sub_id in enumerate(CLIPBOARD_SPLIT_ACTION_IDS):
                    custom = overrides.get(sub_id, "").strip()
                    seq = custom or (sequences[idx] if idx < len(sequences) else "")
                    if not seq:
                        continue
                    sc = self._create_shortcut(
                        sub_id,
                        seq,
                        spec.action_id,
                        object_name=f"shortcut_{sub_id.replace('.', '_')}_{idx}",
                    )
                    bucket.append(sc)
                    self._sub_shortcuts[sub_id] = [sc]
                    created += 1
            else:
                for idx, single_seq in enumerate(sequences):
                    sc = self._create_shortcut(
                        spec.action_id,
                        single_seq,
                        spec.action_id,
                        object_name=f"shortcut_{spec.action_id.replace('.', '_')}_{idx}",
                    )
                    bucket.append(sc)
                    created += 1
            self._shortcuts[spec.action_id] = bucket
        self._bind_unassigned_escape()
        return created

    def _bind_unassigned_escape(self) -> None:
        """Retain stage cancellation if the user moves Stop off Esc."""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeySequence, QShortcut

        world = getattr(self._owner, "world", None)
        if world is None:
            return
        esc = QKeySequence(Qt.Key.Key_Escape)
        if any(sc.key() == esc for bucket in self._shortcuts.values() for sc in bucket):
            return
        self._world_escape = QShortcut(esc, world)
        self._world_escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._world_escape.setAutoRepeat(False)
        self._world_escape.activated.connect(world.escape)

    def set_handler(self, action_id: str, handler: Callable[[], Any]) -> None:
        """Attach or replace the handler for an existing bound shortcut."""
        self._handlers[action_id] = handler
        targets = self._sub_shortcuts.get(action_id) or self._shortcuts.get(action_id, ())
        slot = self._make_guarded_slot(action_id, handler)
        if slot is not None:
            for sc in targets:
                sc.activated.connect(slot)

    def bound_action_ids(self) -> tuple[str, ...]:
        return tuple(self._shortcuts.keys())

    def shortcut_sequences(self, action_id: str) -> tuple[str, ...]:
        """Return currently bound key sequences for `action_id` or split sub-action."""
        targets = self._sub_shortcuts.get(action_id) or self._shortcuts.get(action_id, ())
        return tuple(sc.key().toString() for sc in targets)

    def clear(self) -> None:
        import shiboken6
        from PySide6.QtWidgets import QApplication

        if self._override_filter is not None:
            app = QApplication.instance()
            if app is not None and shiboken6.isValid(self._override_filter):
                app.removeEventFilter(self._override_filter)
            if shiboken6.isValid(self._override_filter):
                self._override_filter.deleteLater()
            self._override_filter = None

        for bucket in self._shortcuts.values():
            for sc in bucket:
                if shiboken6.isValid(sc):
                    sc.setEnabled(False)
                    sc.deleteLater()
        self._shortcuts.clear()
        self._sub_shortcuts.clear()
        if self._world_escape is not None and shiboken6.isValid(self._world_escape):
            self._world_escape.setEnabled(False)
            self._world_escape.deleteLater()
        self._world_escape = None


__all__ = [
    "CLIPBOARD_SPLIT_ACTION_IDS",
    "SHORTCUT_SPECS",
    "SHORTCUT_SPECS_BY_ID",
    "ShortcutManager",
    "ShortcutSpec",
    "resolve_shortcut_sequence",
    "shortcuts_by_category",
]
