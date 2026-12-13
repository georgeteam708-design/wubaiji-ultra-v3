"""Preview selected note onsets as editable light clips, without touching transport."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from wubaiji.application.commands import get_document_tracks
from wubaiji.application.music_guide import NoteIndex
from wubaiji.application.music_phrase_selection import PhraseSelection
from wubaiji.application.onset_lights import (
    LightPulse,
    LightSettings,
    append_lights,
    build_light_track,
    preview_lights,
    resolve_rig,
)
from wubaiji.domain.enums import PlaybackState, RecordState
from wubaiji.domain.transcription import NoteTranscript, pitch_name
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from ._note_roll import NoteRoll
from .viewmodel import TimelineViewModel


def _spin(row: QHBoxLayout, title: str, a: int, b: int, value: int, suffix: str = "") -> QSpinBox:
    label = QLabel(title)
    row.addWidget(label)
    box = QSpinBox()
    box.setAccessibleName(title)
    label.setBuddy(box)
    box.setRange(a, b)
    box.setValue(value)
    box.setSuffix(suffix)
    box.setKeyboardTracking(False)
    row.addWidget(box)
    return box


class OnsetLightsDialog(QDialog):
    def __init__(
        self,
        vm: TimelineViewModel,
        roll: NoteRoll,
        index: NoteIndex,
        parent: QWidget,
        *,
        selection: PhraseSelection | None = None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("起音布光")
        self.setObjectName("onsetLights")
        self.resize(690, 474)
        self._vm, self._roll, self._index = vm, roll, index
        self._doc, self._interval, self._offset = vm.document, roll.interval(), roll.offset
        # Keep the original index for stale-write checks. Both onset grouping and
        # strongest-note selection must operate on the same reviewed subset.
        self._preview_index: NoteIndex | None = index
        if selection is not None:
            self._preview_index = (
                NoteIndex(NoteTranscript(selection.notes, index.source))
                if selection.matches(index, self._interval)
                else None
            )
        self._selection: tuple[str, ...] = vm.ctx.selection.fixture_ids
        self._excluded: set[float] = set()
        self._problem = ""
        self._pulses: tuple[LightPulse, ...] = ()
        root = QVBoxLayout(self)
        root.setSpacing(9)
        root.setContentsMargins(16, 13, 16, 14)
        title = QHBoxLayout()
        root.addLayout(title)
        a, b = self._interval
        scope = QLabel(f"起音布光     {a + self._offset:.3f} – {b + self._offset:.3f} s")
        if selection is not None:
            scope.setText(f"{scope.text()} · {selection.mode.value}")
            scope.setToolTip(selection.summary)
        set_widget_semantic_props(scope, role="card_title", repolish=False)
        title.addWidget(scope)
        title.addStretch(1)
        title.addWidget(QLabel("目标"))
        self._target = QComboBox()
        self._target.setObjectName("lightTarget")
        self._target.setAccessibleName("目标设备组")
        self._target.setFixedWidth(245)
        self._target.addItem(f"当前选中 · {len(self._selection)} 台" if self._selection else "请选择设备组")
        self._target.addItems([group.name for group in self._doc.fixture_groups])
        self._target.currentIndexChanged.connect(self._resolve)
        title.addWidget(self._target)
        self._summary = QLabel()
        self._summary.setTextFormat(Qt.TextFormat.PlainText)
        set_widget_semantic_props(self._summary, role="muted", repolish=False)
        root.addWidget(self._summary)
        self._controls(root)
        self._table = QTableWidget(0, 6)
        self._table.setObjectName("lightPreview")
        self._table.setHorizontalHeaderLabels(["保留", "节目位置 / s", "音高", "力度", "片长 / ms", "峰值 RGB"])
        self._table.verticalHeader().hide()
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for i, width in ((0, 56), (1, 115), (5, 175)):
            header.setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
            self._table.setColumnWidth(i, width)
        self._table.itemChanged.connect(self._include)
        root.addWidget(self._table, 1)
        self._message = QLabel()
        self._message.setTextFormat(Qt.TextFormat.PlainText)
        self._message.setWordWrap(True)
        root.addWidget(self._message)
        footer = QHBoxLayout()
        root.addLayout(footer)
        footer.addWidget(QLabel("仅写 RGB · 新轨默认静音 · Ctrl+Z 整轨撤销"))
        footer.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        cancel.setAutoDefault(False)
        footer.addWidget(cancel)
        self._write = QPushButton()
        self._write.setObjectName("writeLights")
        self._write.setAutoDefault(False)
        set_widget_semantic_props(self._write, variant="primary", repolish=False)
        self._write.clicked.connect(self._commit)
        footer.addWidget(self._write)
        self._resolve()
        self._preview()

    def _controls(self, root: QVBoxLayout) -> None:
        defaults = LightSettings()
        colors = QHBoxLayout()
        root.addLayout(colors)
        self._rgb = tuple(_spin(colors, ch, 0, 255, v) for ch, v in zip("RGB", defaults.rgb, strict=True))
        colors.addStretch(1)
        self._level = _spin(colors, "亮度上限", 0, 100, defaults.level_pct, " %")
        self._level.setObjectName("lightLevel")
        self._velocity = QCheckBox("随力度")
        self._velocity.setChecked(defaults.follow_velocity)
        self._velocity.setToolTip("有力度时按 MIDI 力度 / 127 缩放，未知时沿用亮度上限")
        self._velocity.toggled.connect(self._preview)
        colors.addWidget(self._velocity)
        timing = QHBoxLayout()
        root.addLayout(timing)
        self._gap = _spin(timing, "最小间隔", 50, 2000, defaults.gap_ms, " ms")
        self._length = _spin(timing, "最长片段", 50, 5000, defaults.length_ms, " ms")
        timing.addStretch(1)
        timing.addWidget(QLabel("同一和弦取最强音"))
        for box in (*self._rgb, self._level, self._gap, self._length):
            box.valueChanged.connect(self._preview)

    def _resolve(self) -> None:
        i = self._target.currentIndex()
        ids = self._selection if i == 0 else self._doc.fixture_groups[i - 1].fixture_ids
        self._rig = resolve_rig(self._doc, ids)
        universes = sorted(self._rig.channels())
        text = (
            f"可用 {self._rig.count} / {len(set(ids))} 台   ·   {len(universes)} 个域"
            f"   ·   {len(self._rig.addresses)} 个 RGB 通道"
        )
        self._summary.setText(text)
        self._summary.setToolTip("域号  " + ", ".join(map(str, universes)))
        self._status()

    def _preview(self) -> None:
        r, g, b = (box.value() for box in self._rgb)
        settings = LightSettings(
            (r, g, b), self._level.value(), self._velocity.isChecked(), self._length.value(), self._gap.value()
        )
        self._problem = ""
        try:
            if self._preview_index is None:
                raise ValueError("已选乐句与当前音源或选区不符，请取消并重新选用。")
            self._pulses = preview_lights(self._preview_index, self._interval, self._offset, settings)
        except ValueError as exc:
            self._pulses = ()
            self._problem = str(exc)
        with QSignalBlocker(self._table):
            self._table.setRowCount(len(self._pulses))
            for row, pulse in enumerate(self._pulses):
                self._row(row, pulse)
        self._status()

    def _row(self, row: int, pulse: LightPulse) -> None:
        note = pulse.note
        keep = QTableWidgetItem()
        keep.setCheckState(Qt.CheckState.Unchecked if pulse.start in self._excluded else Qt.CheckState.Checked)
        keep.setToolTip(f"音源 {note.start_s:.3f} – {note.end_s:.3f} s")
        self._table.setItem(row, 0, keep)
        values = (
            f"{pulse.start:.3f}",
            pitch_name(note.pitch),
            str(note.velocity) if note.velocity else "未知",
            str(round(pulse.duration * 1000)),
            "  ".join(str(c) for c in pulse.rgb),
        )
        for col, text in enumerate(values, 1):
            item = QTableWidgetItem(text)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if col == 5:
                swatch = QPixmap(16, 16)
                swatch.fill(QColor(*pulse.rgb))
                item.setIcon(QIcon(swatch))
            self._table.setItem(row, col, item)

    def _include(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        start = self._pulses[item.row()].start
        if item.checkState() == Qt.CheckState.Checked:
            self._excluded.discard(start)
        else:
            self._excluded.add(start)
        self._status()

    def _chosen(self) -> tuple[LightPulse, ...]:
        return tuple(p for p in self._pulses if p.start not in self._excluded)

    def _status(self) -> None:
        count = len(self._chosen())
        self._write.setText(f"写入静音轨 · {count} 段")
        self._write.setEnabled(bool(self._rig.count and count))
        if not self._rig.count:
            message = "请选择有完整 RGB 且地址无冲突的设备组，或先在工作台选中灯具。"
        elif not self._pulses:
            message = self._problem or "此范围没有可用起音，请调整选区，至少预留 50 ms。"
        else:
            message = "请勾选要写入的片段。未提供力度的音符按亮度上限计算。"
        self._message.setText(message)

    def _commit(self) -> None:
        ctx = self._vm.ctx
        if ctx.playback.telemetry().state == PlaybackState.PLAYING or ctx.recorder.state != RecordState.IDLE:
            self._message.setText("请先暂停播放并结束录制，当前未写入。")
            return
        if ctx.music_guide.busy or self._vm.drag_session is not None:
            self._message.setText("请先完成音乐分析或片段拖动，当前未写入。")
            return
        if (
            ctx.music_guide.index is not self._index
            or self._doc is not self._vm.document
            or self._interval != self._roll.interval()
            or self._offset != self._roll.offset
            or (self._target.currentIndex() == 0 and self._selection != ctx.selection.fixture_ids)
        ):
            self._message.setText("工程、音源或选区已变化，请取消并重新预览。")
            self._write.setEnabled(False)
            return
        if not self._rig.count or not self._chosen():
            return
        track = build_light_track(self._rig, self._chosen(), name=self._target.currentText(), source=self._index.source)
        saved = ctx.commands.execute(append_lights(self._doc, track))
        if not any(t.id == track.id for t in get_document_tracks(saved)):
            self._message.setText("当前节目已变化，未写入。")
            return
        self._vm.select_track(track.id)
        ctx.selection.set_clips(tuple(clip.id for clip in track.clips), source="timeline.onset_lights")
        self._vm.set_scroll(
            scroll_y_px=max(0, self._vm.total_content_height_px() - self._vm.viewport.viewport_height_px)
        )
        self.accept()
