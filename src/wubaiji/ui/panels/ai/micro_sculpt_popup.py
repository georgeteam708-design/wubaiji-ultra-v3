"""<1.5s inline floating MicroSculptPopup overlay (Enter commit Undo / Esc instant revert)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.ai import AIPlanProposal
from wubaiji.ui.panels.ai.viewmodel import AIViewModel
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class _MicroSculptSignals(QObject):
    preview_ready = Signal(int, str, object)
    preview_failed = Signal(int, str)


class _MicroSculptPreviewTask(QRunnable):
    """Non-blocking background AI micro-sculpt preview runner on QThreadPool."""

    def __init__(
        self,
        *,
        generation: int,
        prompt: str,
        compute_fn: Callable[[], AIPlanProposal | None],
        signals: _MicroSculptSignals,
    ) -> None:
        super().__init__()
        self._generation = generation
        self._prompt = prompt
        self._compute_fn = compute_fn
        self._signals = signals

    def run(self) -> None:
        try:
            proposal = self._compute_fn()
            self._signals.preview_ready.emit(self._generation, self._prompt, proposal)
        except (LookupError, RuntimeError, PermissionError, ValueError, OSError) as exc:
            self._signals.preview_failed.emit(self._generation, str(exc))


class MicroSculptPopup(QFrame):
    """Floating inline overlay for selected fixtures/clips (Enter commits Undo, Esc reverts)."""

    committed = Signal(str)
    reverted = Signal()
    preview_applied = Signal(int)

    def __init__(
        self,
        vm: AIViewModel | None = None,
        parent: QWidget | None = None,
        *,
        debounce_ms: int = 250,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self._vm = vm if vm is not None else AIViewModel()
        self._request_gen: int = 0
        self._pending_prompt: str = ""
        self._disposed: bool = False

        self._signals = _MicroSculptSignals(self)
        self._signals.preview_ready.connect(self._on_preview_ready)
        self._signals.preview_failed.connect(self._on_preview_failed)

        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(max(10, int(debounce_ms)))
        self._debounce_timer.timeout.connect(self._dispatch_preview)

        self.setObjectName("micro_sculpt_popup")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        set_widget_semantic_props(self, role="card", repolish=False)
        self.setFixedWidth(420)
        self._build_ui()

    @property
    def view_model(self) -> AIViewModel:
        return self._vm

    @property
    def request_generation(self) -> int:
        return self._request_gen

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._disposed = True
        self._request_gen += 1
        self._debounce_timer.stop()
        super().closeEvent(event)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        self._header = QLabel("AI 选区微调 · Enter 提交 Undo / Esc 秒级还原", self)
        set_widget_semantic_props(self._header, role="card-title", repolish=False)
        root.addWidget(self._header)

        row = QHBoxLayout()
        self._input = QLineEdit(self)
        self._input.setPlaceholderText("例如: 压低峰值 20% 并加强蓝色淡出…")
        self._input.textChanged.connect(self._on_text_changed)
        row.addWidget(self._input, 1)

        commit_btn = QPushButton("应用 (Enter)", self)
        set_widget_semantic_props(commit_btn, role="pill", variant="primary", repolish=False)
        commit_btn.clicked.connect(self.commit_and_close)
        row.addWidget(commit_btn)

        cancel_btn = QPushButton("还原 (Esc)", self)
        set_widget_semantic_props(cancel_btn, role="pill", repolish=False)
        cancel_btn.clicked.connect(self.cancel_and_close)
        row.addWidget(cancel_btn)
        root.addLayout(row)

        self._status = QLabel("输入指令后将自动异步预览，Enter 提交 / Esc 还原", self)
        set_widget_semantic_props(self._status, role="status_label", repolish=False)
        root.addWidget(self._status)

    def open_for_selection(self, fixture_ids: Sequence[str] = (), clip_id: str = "", track_id: str = "") -> None:
        self._disposed = False
        self._request_gen += 1
        self._debounce_timer.stop()
        self._pending_prompt = ""
        sess = self._vm.begin_micro_sculpt(fixture_ids, clip_id, track_id)
        self._header.setText(f"AI 选区微调 ({len(sess.target_fixture_ids)} 台设备) · Enter 提交 / Esc 还原")
        self._status.setText("输入指令后将自动异步预览，Enter 提交 / Esc 还原")
        self._input.blockSignals(True)
        self._input.clear()
        self._input.blockSignals(False)
        self.show()
        self._input.setFocus()

    def _on_text_changed(self, text: str) -> None:
        self._request_gen += 1
        self._pending_prompt = text.strip()
        if not self._pending_prompt:
            self._debounce_timer.stop()
            self._status.setText("输入指令后将自动异步预览，Enter 提交 / Esc 还原")
            return
        self._status.setText("等待输入停止后异步预览…")
        self._debounce_timer.start()

    def _dispatch_preview(self) -> None:
        if self._disposed or not self._pending_prompt or not self._vm.sculpt_session.active:
            return
        gen = self._request_gen
        prompt = self._pending_prompt
        sess = self._vm.sculpt_session
        base_doc = sess.baseline_document
        target_fids = sess.target_fixture_ids
        target_cid = sess.target_clip_id
        target_tid = sess.target_track_id
        provider_id = self._vm.selected_provider_id
        self._status.setText("正在后台生成微调预览…")

        def _compute() -> AIPlanProposal | None:
            return self._vm.compute_micro_sculpt_proposal(
                prompt,
                baseline_document=base_doc,
                target_fixture_ids=target_fids,
                target_clip_id=target_cid,
                target_track_id=target_tid,
                provider_id=provider_id,
            )

        task = _MicroSculptPreviewTask(
            generation=gen,
            prompt=prompt,
            compute_fn=_compute,
            signals=self._signals,
        )
        QThreadPool.globalInstance().start(task)

    def _on_preview_ready(self, generation: int, prompt: str, proposal: object) -> None:
        if self._disposed or generation != self._request_gen or not self._vm.sculpt_session.active:
            return
        typed_proposal = proposal if isinstance(proposal, AIPlanProposal) else None
        preview_doc = self._vm.apply_micro_sculpt_proposal(prompt, typed_proposal)
        if preview_doc is not None and typed_proposal is not None:
            self._status.setText(f"预览就绪: {typed_proposal.summary or prompt}")
            self.preview_applied.emit(generation)
        else:
            self._status.setText("未生成可应用的微调变更")

    def _on_preview_failed(self, generation: int, message: str) -> None:
        if self._disposed or generation != self._request_gen:
            return
        self._status.setText(f"微调预览失败: {message}")

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.commit_and_close()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_and_close()
            return
        super().keyPressEvent(event)

    def commit_and_close(self) -> None:
        self._request_gen += 1
        self._debounce_timer.stop()
        prompt = self._input.text().strip()
        if prompt and self._vm.sculpt_session.preview_document is None:
            try:
                self._vm.preview_micro_sculpt(prompt)
            except (LookupError, RuntimeError, PermissionError, ValueError, OSError) as exc:
                self._status.setText(f"微调预览失败: {exc}")
        self._vm.commit_micro_sculpt()
        self.hide()
        self.committed.emit(prompt)

    def cancel_and_close(self) -> None:
        self._request_gen += 1
        self._debounce_timer.stop()
        self._vm.cancel_micro_sculpt()
        self.hide()
        self.reverted.emit()


def create_micro_sculpt_popup(ctx: Any = None, parent: QWidget | None = None) -> MicroSculptPopup:
    vm = AIViewModel(
        ai_registry=getattr(ctx, "ai_registry", None),
        ai_service=getattr(ctx, "ai", None),
        session=getattr(ctx, "session", None),
        undo=getattr(ctx, "undo", None),
        settings=getattr(ctx, "settings", None),
        selection=getattr(ctx, "selection", None),
        mixer=getattr(ctx, "mixer", None),
    )
    return MicroSculptPopup(vm, parent)
