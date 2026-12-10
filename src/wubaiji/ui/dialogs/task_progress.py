"""Non-blocking cancellable TaskProgressDialog for codecs, bake, MIR, and video export.

STRICTLY ZERO GUI-thread `QCoreApplication.processEvents()` busy-wait loops!
Executes arbitrary callables on a dedicated `QThread` and bridges progress/completion
exclusively via Qt signals.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class TaskContext:
    """Thread-safe progress & cancellation token passed into background tasks."""

    def __init__(self, reporter: Callable[[float, str], None]) -> None:
        self._reporter = reporter
        self._cancelled = threading.Event()

    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    def cancel(self) -> None:
        self._cancelled.set()

    def report(self, fraction: float, message: str = "") -> None:
        clamped = max(0.0, min(1.0, float(fraction)))
        self._reporter(clamped, message)


class _Worker(QObject):
    progress = Signal(float, str)
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, fn: Callable[[TaskContext], Any]) -> None:
        super().__init__()
        self._fn = fn
        self.context = TaskContext(self.progress.emit)

    def run(self) -> None:
        try:
            result = self._fn(self.context)
            if self.context.is_cancelled():
                self.cancelled.emit()
            else:
                self.succeeded.emit(result)
        except Exception as exc:  # noqa: BLE001
            if self.context.is_cancelled():
                self.cancelled.emit()
            else:
                self.failed.emit(str(exc))


class TaskProgressDialog(QDialog):
    """Non-blocking cancellable progress dialog backed by QThread + Qt signals."""

    task_succeeded = Signal(object)
    task_failed = Signal(str)
    task_cancelled = Signal()

    def __init__(
        self,
        title: str = "后台任务处理中",
        status_text: str = "正在准备…",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("task_progress_dialog")
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        self._thread: QThread | None = None
        self._worker: _Worker | None = None
        self._result: Any = None
        self._error: str | None = None
        self._was_cancelled: bool = False

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        self._status = QLabel(status_text, self)
        self._status.setWordWrap(True)
        root.addWidget(self._status)

        self._bar = QProgressBar(self)
        self._bar.setRange(0, 1000)
        self._bar.setValue(0)
        root.addWidget(self._bar)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self._cancel_btn = QPushButton("取消", self)
        self._cancel_btn.clicked.connect(self.request_cancel)
        btns.addWidget(self._cancel_btn)
        root.addLayout(btns)

    @property
    def result_value(self) -> Any:
        return self._result

    @property
    def error_message(self) -> str | None:
        return self._error

    @property
    def was_cancelled(self) -> bool:
        return self._was_cancelled

    def start_task(self, fn: Callable[[TaskContext], Any]) -> None:
        """Launch `fn(task_ctx)` on a worker QThread without blocking the GUI event loop."""
        if self._thread is not None:
            return
        self._result = None
        self._error = None
        self._was_cancelled = False
        self._bar.setValue(0)
        self._cancel_btn.setEnabled(True)

        thread = QThread(self)
        worker = _Worker(fn)
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.progress.connect(self._on_progress)
        worker.succeeded.connect(self._on_succeeded)
        worker.failed.connect(self._on_failed)
        worker.cancelled.connect(self._on_cancelled)

        worker.succeeded.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.cancelled.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._clear_thread)

        self._thread = thread
        self._worker = worker
        thread.start()
        self.show()

    def request_cancel(self) -> None:
        if self._worker is not None:
            self._worker.context.cancel()
        self._cancel_btn.setEnabled(False)
        self._status.setText("正在取消任务…")

    def _on_progress(self, fraction: float, message: str) -> None:
        self._bar.setValue(round(max(0.0, min(1.0, fraction)) * 1000.0))
        if message:
            self._status.setText(message)

    def _on_succeeded(self, result: Any) -> None:
        self._result = result
        self._bar.setValue(1000)
        self.task_succeeded.emit(result)
        self.accept()

    def _on_failed(self, err: str) -> None:
        self._error = err
        self._status.setText(f"失败: {err}")
        self.task_failed.emit(err)
        self.reject()

    def _on_cancelled(self) -> None:
        self._was_cancelled = True
        self.task_cancelled.emit()
        self.reject()

    def _clear_thread(self) -> None:
        self._thread = None
        self._worker = None
