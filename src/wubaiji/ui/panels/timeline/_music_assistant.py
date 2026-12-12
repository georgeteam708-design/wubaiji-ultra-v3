"""Opt-in transcription, local music reading and reversible marker proposals."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.application.commands import SetMarkersCommand
from wubaiji.application.music_guide import MusicGuide, NoteIndex
from wubaiji.domain.timeline import TimelineMarker
from wubaiji.domain.transcription import TranscribedNote
from wubaiji.infrastructure.ai.music_reading import read_music_locally, summarize_music
from wubaiji.infrastructure.config.settings import default_config_dir
from wubaiji.infrastructure.music_transcription import transcribe_file
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from ._note_roll import NoteRoll
from ._onset_lights import OnsetLightsDialog
from ._phrase import PhrasePlan, plan_phrase
from .track_header import HEADER_WIDTH_PX
from .viewmodel import TimelineViewModel

_LOG = logging.getLogger(__name__)


def _local_root() -> Path | None:
    if os.environ.get("WUBAIJI_MUSCRIPTOR_HOME"):
        return None
    path = default_config_dir() / "local-ai" / "muscriptor-home.txt"
    if path.is_file():
        return Path(path.read_text(encoding="utf-8-sig").strip())
    return None


class _Events(QObject):
    done = Signal(object)


@dataclass(frozen=True, slots=True)
class _Result:
    ticket: Event
    text: str
    elapsed: float
    accepted: bool
    stage: str


class _MusicJob(QRunnable):
    def __init__(
        self,
        guide: MusicGuide,
        events: _Events,
        ticket: Event,
        path: Path | None,
        notes: tuple[TranscribedNote, ...],
        question: str,
    ) -> None:
        super().__init__()
        self.guide, self.events, self.ticket = guide, events, ticket
        self.path, self.notes, self.question = path, notes, question

    def run(self) -> None:
        started = time.monotonic()
        result = None
        text = "任务未完成"
        stage = "转录" if self.path else "本机解读"
        try:
            if self.path:
                transcript = transcribe_file(self.path, _local_root(), cancel=self.ticket)
                if transcript.notes:
                    result = NoteIndex(transcript)
                    text = f"{result.source} · 仅供参考，识别可能漏音或错音。" + summarize_music(result.notes)
                else:
                    text = "未检测到音符，已保留先前结果。"
            else:
                text = read_music_locally(self.notes, question=self.question, cancel=self.ticket)
        except (ValueError, RuntimeError, OSError, ArithmeticError) as exc:
            _LOG.info("Local music task failed: %s", exc)
            text = f"{stage}失败 · {exc}"
        finally:
            accepted = self.guide.finish(self.ticket, result)
            self.events.done.emit(_Result(self.ticket, text, time.monotonic() - started, accepted, stage))


class MusicAssistant(QWidget):
    preview_changed = Signal(object)

    def __init__(self, vm: TimelineViewModel, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("timelineMusicAssistant")
        self._vm = vm
        self._guide: MusicGuide = vm.ctx.music_guide
        self._events = _Events()
        self._events.done.connect(self._completed)
        self._ticket: Event | None = None
        self._previous: NoteIndex | None = None
        self._request_scope = ""
        self._plan: PhrasePlan | None = None
        self._proposal: tuple[float, ...] = ()
        self._selection_key: tuple[object, ...] = ()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(0)
        root.addLayout(top)
        side = QWidget(self)
        side.setFixedWidth(HEADER_WIDTH_PX)
        top.addWidget(side)
        tools = QVBoxLayout(side)
        tools.setContentsMargins(7, 3, 7, 3)
        tools.setSpacing(3)
        self._source = QLabel("辅助卷帘 · 未转录", side)
        self._source.setTextFormat(Qt.TextFormat.PlainText)
        set_widget_semantic_props(self._source, role="card_title", repolish=False)
        tools.addWidget(self._source)
        self._import = QToolButton(side)
        self._import.setObjectName("musicImport")
        self._import.setText("转录音频 / MIDI")
        self._import.setMinimumWidth(HEADER_WIDTH_PX - 14)
        self._import.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self._import.setToolTip("本机 MuScriptor Large · 仅辅助分析，不切换音源。模型许可限非商业用途。")
        menu = QMenu(self._import)
        menu.addAction("读取 MIDI 或其他音频…", self._pick)
        menu.addAction("清除辅助音符", self._clear)
        self._import.setMenu(menu)
        self._import.clicked.connect(self._current_audio)
        tools.addWidget(self._import)
        actions = QHBoxLayout()
        tools.addLayout(actions)
        self._preview = QPushButton("起音标记", side)
        self._preview.setObjectName("musicPreview")
        self._preview.setToolTip("预览选区中的起音标记")
        self._preview.clicked.connect(self._stage_markers)
        actions.addWidget(self._preview)
        self._arrange = QToolButton(side)
        self._arrange.setObjectName("musicArrange")
        self._arrange.setText("乐句编排")
        self._arrange.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._arrange.setToolTip("将所选动作按音乐节奏铺到原轨，或为选中灯具生成静音 RGB 轨")
        arrange_menu = QMenu(self._arrange)
        arrange_menu.addAction("起音布光  ·  新建静音轨…", self._stage_lights)
        arrange_menu.addSeparator()
        for name in ("全部起音", "打击声部", "低音区", "高音区"):
            action = arrange_menu.addAction(f"复用所选片段  ·  {name}")
            action.triggered.connect(lambda _checked=False, part=name: self.stage_phrase(part))
        self._arrange.setMenu(arrange_menu)
        actions.addWidget(self._arrange)
        self.roll = NoteRoll(vm, self)
        self.roll.selection_changed.connect(self._selection)
        top.addWidget(self.roll, 1)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(7, 1, 5, 3)
        root.addLayout(bottom)
        self._status = QLabel(self)
        self._status.setFixedWidth(HEADER_WIDTH_PX - 12)
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        set_widget_semantic_props(self._status, role="muted", repolish=False)
        bottom.addWidget(self._status)
        self._question = QLineEdit(self)
        self._question.setObjectName("musicQuestion")
        self._question.setMaxLength(400)
        self._question.setMinimumWidth(42)
        self._question.setPlaceholderText("拖选乐句，问编排…")
        self._question.returnPressed.connect(self._ask)
        bottom.addWidget(self._question, 1)
        self._ask_btn = QPushButton("Qwen4 解读", self)
        self._ask_btn.setObjectName("musicRead")
        self._ask_btn.setToolTip("只向已验证的本机模型提供选区音符与问题，模型离线时显示统计")
        self._ask_btn.clicked.connect(self._ask)
        bottom.addWidget(self._ask_btn)
        self._cancel = QPushButton("取消", self)
        self._cancel.clicked.connect(self.cancel)
        bottom.addWidget(self._cancel)
        self._apply = QPushButton("写入时间线", self)
        self._apply.setObjectName("musicApply")
        self._apply.clicked.connect(self._write)
        self._apply.hide()
        bottom.addWidget(self._apply)
        self._detail = QPlainTextEdit(self)
        self._detail.setObjectName("musicResult")
        self._detail.setReadOnly(True)
        self._detail.setFixedHeight(63)
        self._detail.setMaximumBlockCount(80)
        self._detail.hide()
        root.addWidget(self._detail)
        self._fold = QToolButton(self)
        self._fold.setText("收起")
        self._fold.clicked.connect(self._hide_details)
        self._fold.hide()
        bottom.addWidget(self._fold)
        self.sync()

    def _pick(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "读取辅助音符，不更换音源", "", "MIDI 或音乐 (*.mid *.midi *.wav *.flac *.mp3 *.ogg *.m4a)"
        )
        if path:
            self.load_path(Path(path))

    def _current_audio(self) -> None:
        path = self._guide.source_path
        if not path:
            self._pick()
            return
        source = Path(path)
        base = self._vm.ctx.session.file_path
        if base and not source.is_absolute():
            source = Path(base).parent / source
        self.load_path(source)

    def load_path(self, path: Path) -> None:
        self._start(path, ())

    def _ask(self) -> None:
        if self._ticket or not self._guide.index:
            return
        notes = self._guide.index.between(*self.roll.interval())
        if not notes:
            self._show("选区没有音符，请拖选有音符的片段。")
            return
        self._start(None, notes)

    def _start(self, path: Path | None, notes: tuple[TranscribedNote, ...]) -> None:
        ticket = self._guide.begin()
        if ticket is None:
            self._show("正在等待上一个本机任务释放资源。")
            return
        self._ticket = ticket
        self.destroyed.connect(ticket.set)
        start, end = self.roll.interval()
        self._request_scope = "" if path else f"{start:.2f} – {end:.2f} 秒（音频时间） · {len(notes)} 音符"
        self._hide_details()
        self._status.setText("本机读取中…" if path else "Qwen4 解读中…")
        if path is None:
            self._show(f"已选取 {self._request_scope}。正在核验并运行本机模型，首次响应可能超过一分钟。")
        self.sync()
        QThreadPool.globalInstance().start(
            _MusicJob(self._guide, self._events, ticket, path, notes, self._question.text())
        )

    @Slot(object)
    def _completed(self, result: _Result) -> None:
        if result.ticket is not self._ticket:
            return
        self.destroyed.disconnect(result.ticket.set)
        self._ticket = None
        self._vm.notify_layout_changed()
        self.sync()
        if result.accepted and not result.ticket.is_set():
            scope = f"{self._request_scope}\n" if self._request_scope else ""
            self._show(f"{result.stage}  ·  {result.elapsed:.2f} s     {scope}{result.text}")
        else:
            self._hide_details()

    def cancel(self) -> None:
        if self._ticket:
            self._ticket.set()
            self._status.setText("正在取消…")
            self._cancel.setEnabled(False)

    def _clear(self) -> None:
        self._guide.clear()
        self._vm.notify_layout_changed()
        self.sync()

    def discard_preview(self) -> None:
        if self._plan or self._proposal:
            self._hide_details()

    def _hide_details(self) -> None:
        if self._plan:
            self._plan = None
            self.preview_changed.emit({})
        self._proposal = ()
        self._apply.hide()
        self._detail.hide()
        self._fold.hide()

    def _show(self, text: str) -> None:
        self._detail.setPlainText(text)
        self._detail.show()
        self._fold.show()

    def _selection(self) -> None:
        self._hide_details()
        self.sync()

    def sync(self) -> None:
        index = self._guide.index
        self.roll.sync(index)
        if index is not self._previous:
            self._previous = index
            self._hide_details()
            self._detail.clear()
            self._question.clear()
        busy = self._ticket is not None
        playing = self._vm.is_playing or self._vm.is_recording
        start, end = self.roll.interval()
        key = (index, start, end, busy, playing, self.roll.offset)
        if self._plan is not None and not self._vm.can_place_phrase(self._plan):
            self._hide_details()
        if key == self._selection_key:
            return
        self._selection_key = key
        self.discard_preview()
        self._import.setEnabled(not busy)
        self._cancel.setVisible(busy)
        self._cancel.setEnabled(busy)
        self._ask_btn.setEnabled(not busy and index is not None)
        self._question.setEnabled(not busy and index is not None)
        self._preview.setEnabled(not busy and not playing and index is not None)
        self._arrange.setEnabled(self._preview.isEnabled())
        self._source.setText(f"{len(index.notes)} 音符 · 辅助" if index else "辅助卷帘 · 未转录")
        if not busy:
            offset = self.roll.offset
            self._status.setText(f"{start + offset:.2f} – {end + offset:.2f} 秒" if index else "本机处理 · 不改原音")

    def _stage_lights(self) -> None:
        index = self._guide.index
        if index is None or self._ticket or self._vm.is_playing or self._vm.is_recording:
            return
        self._hide_details()
        dialog = OnsetLightsDialog(self._vm, self.roll, index, self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def stage_phrase(self, part: str) -> None:
        self._hide_details()
        index = self._guide.index
        if not index or self._ticket or self._vm.is_playing or self._vm.is_recording:
            return

        def accepts(note: TranscribedNote) -> bool:
            if part == "打击声部":
                return note.channel == 9
            if part in {"低音区", "高音区"}:
                return note.channel != 9 and (note.pitch < 60) == (part == "低音区")
            return True

        try:
            plan = plan_phrase(
                self._vm.document,
                self._vm.selected_clip_ids,
                self._vm.is_track_locked,
                index,
                self.roll.interval(),
                self.roll.offset,
                accepts,
            )
        except ValueError as error:
            self._show(str(error))
            return
        if not plan.starts:
            self._show(f"{part}没有空位。请检查选区内的音符，并为整组动作留足时间。已跳过 {plan.skipped} 处。")
            return
        self._plan = plan
        self.preview_changed.emit(plan.additions)
        self._apply.show()
        limit = " · 已到预览上限" if plan.capped else ""
        times = "  ".join(f"{t:.3f}" for t in plan.starts)
        self._show(
            f"{part}  ·  原轨 {len(plan.additions)} 条  ·  复用 {len(plan.starts)} 组  ·  "
            f"跳过 {plan.skipped} 处重叠或越界{limit}\n"
            f"起点（秒）  {times}   ·   保留原轨输出设置，写入后可一次撤销"
        )

    def _stage_markers(self) -> None:
        self._hide_details()
        index = self._guide.index
        if not index or self._vm.is_playing:
            return
        existing = {round(m.t, 3) for m in self._vm.markers}
        candidates = index.accents(*self.roll.interval(), gap=0.5)
        self._proposal = tuple(
            t + self.roll.offset
            for t in candidates
            if t + self.roll.offset >= 0 and round(t + self.roll.offset, 3) not in existing
        )
        self._apply.setVisible(bool(self._proposal))
        if self._proposal:
            self._show("起音候选 · 最多 16 处 · 可一次撤销\n" + "    ".join(f"{s:.3f} s" for s in self._proposal))
        else:
            self._show("此范围没有新的起音候选。")

    def _write(self) -> None:
        if self._vm.is_playing or self._vm.is_recording or self._previous is not self._guide.index:
            self.discard_preview()
            return
        if self._plan is not None:
            plan = self._plan
            self._hide_details()
            count = 0
            if plan.interval == self.roll.interval() and plan.offset == self.roll.offset:
                count = self._vm.place_phrase(plan)
            self._show(f"已新增并选中 {count} 个片段 · Ctrl+Z 可撤销" if count else "选区或工程已变更，请重新预览。")
            return
        if not self._proposal:
            return
        old = self._vm.markers
        seen = {round(m.t, 3) for m in old}
        new = tuple(
            TimelineMarker(t, f"起音 {i:02d}") for i, t in enumerate(self._proposal, 1) if round(t, 3) not in seen
        )
        self._hide_details()
        if new:
            self._vm.ctx.commands.execute(SetMarkersCommand(old + new, label="写入选区起音标记"))
        self._show(f"已写入 {len(new)} 个标记 · Ctrl+Z 可撤销")
