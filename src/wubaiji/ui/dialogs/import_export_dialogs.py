"""Thin codec-picker & summary dialogs delegating all parsing to headless ctx.codecs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.project import ProjectDocument
from wubaiji.ports.registries import CodecExportResult, CodecImportResult, IFormatCodec
from wubaiji.ui.dialogs.task_progress import TaskContext, TaskProgressDialog


class CodecSummaryDialog(QDialog):
    """Displays headless import/export summary & warnings without business logic."""

    def __init__(self, title: str, summary: str, warnings: tuple[str, ...] = (), parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("codec_summary_dialog")
        self.setWindowTitle(title)
        self.setMinimumSize(460, 280)
        root = QVBoxLayout(self)
        root.addWidget(QLabel(summary, self))

        box = QPlainTextEdit(self)
        box.setReadOnly(True)
        box.setPlainText("\n".join(warnings) if warnings else "无警告 (0 warnings)。")
        root.addWidget(box, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok, self)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)


_MERGE_ONLY_CODEC_IDS: frozenset[str] = frozenset({"dfix", "patch-csv", "ofl", "gdtf", "ddsf", "qfpyro"})


class CodecImportDialog(QDialog):
    """Thin codec-picker dialog delegating decoding to `ctx.codecs` in a background thread."""

    def __init__(
        self,
        ctx: Any = None,
        parent: QWidget | None = None,
        *,
        initial_codec_id: str = "",
    ) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._codecs = getattr(ctx, "codecs", None)
        self._session = getattr(ctx, "session", None)
        self._initial_codec_id = initial_codec_id.strip().lower()
        self._last_result: CodecImportResult | None = None
        self._last_codec_id: str = ""
        self._progress_dlg: TaskProgressDialog | None = None
        self.setObjectName("codec_import_dialog")
        self.setWindowTitle("导入工程 / 设备 / 时间线 (.dmxt/.depence/.dfix/CSV/OFL/MVR/OTIO/DDSF/QFPYRO)")
        self.setMinimumWidth(520)
        self._build_ui()
        if self._initial_codec_id:
            idx = self._codec_combo.findData(self._initial_codec_id)
            if idx >= 0:
                self._codec_combo.setCurrentIndex(idx)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        form = QFormLayout()

        self._codec_combo = QComboBox(self)
        self._codec_combo.addItem("自动探测 (Auto Sniff)", "")
        if self._codecs is not None and hasattr(self._codecs, "list_all"):
            for codec in self._codecs.list_all():
                desc = codec.descriptor
                if desc.can_import:
                    exts = ", ".join(desc.extensions)
                    self._codec_combo.addItem(f"{desc.display_name} ({exts})", desc.codec_id)
        form.addRow("格式编解码器:", self._codec_combo)

        row = QHBoxLayout()
        self._path_edit = QLineEdit(self)
        row.addWidget(self._path_edit, 1)
        browse = QPushButton("选择文件…", self)
        browse.clicked.connect(self._browse)
        row.addWidget(browse)
        form.addRow("文件路径:", row)
        root.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("后台导入")
        buttons.accepted.connect(self.start_import)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    @property
    def last_result(self) -> CodecImportResult | None:
        return self._last_result

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择要导入的文件",
            "",
            "Supported Files (*.dmxt *.depence *.dfix *.csv *.json *.mvr *.gdtf *.otio *.ddsf *.qfpyro);;All Files (*)",
        )
        if path:
            self._path_edit.setText(path)

    def _resolve_codec(self, file_path: Path, raw_bytes: bytes, *, explicit_id: str = "") -> IFormatCodec | None:
        if self._codecs is None:
            return None
        if explicit_id and hasattr(self._codecs, "get"):
            return self._codecs.get(explicit_id)
        if hasattr(self._codecs, "find_for_bytes"):
            matches = self._codecs.find_for_bytes(raw_bytes[:512], filename=file_path.name)
            if matches:
                return matches[0]
        if hasattr(self._codecs, "find_by_extension"):
            matches = self._codecs.find_by_extension(file_path.suffix, for_export=False)
            if matches:
                return matches[0]
        return None

    def start_import(self) -> None:
        path_str = self._path_edit.text().strip()
        if not path_str:
            return
        file_path = Path(path_str)
        # Snapshot Qt combo selection on GUI thread before spawning QThread worker.
        selected_codec_id = str(self._codec_combo.currentData() or "").strip().lower()

        def _worker(task_ctx: TaskContext) -> tuple[CodecImportResult, str]:
            task_ctx.report(0.15, f"正在读取 {file_path.name}…")
            raw = file_path.read_bytes()
            codec = self._resolve_codec(file_path, raw, explicit_id=selected_codec_id)
            if codec is None:
                raise ValueError(f"未找到匹配的解码器: {file_path.name}")
            resolved_id = codec.descriptor.codec_id.strip().lower()
            task_ctx.report(0.55, f"正在通过 {codec.descriptor.display_name} 解析…")
            res = codec.decode(raw, options={"filename": file_path.name})
            task_ctx.report(1.0, "解析完成")
            return (res, resolved_id)

        dlg = TaskProgressDialog("导入工程资源", f"准备导入 {file_path.name}…", parent=self)
        self._progress_dlg = dlg
        dlg.task_succeeded.connect(self._on_import_payload)
        dlg.start_task(_worker)

    def _on_import_payload(self, payload: object) -> None:
        if isinstance(payload, tuple) and len(payload) == 2 and isinstance(payload[0], CodecImportResult):
            self._on_imported(payload[0], codec_id=str(payload[1] or "").strip().lower())
        elif isinstance(payload, CodecImportResult):
            self._on_imported(payload)

    def _should_merge_import(self, result: CodecImportResult, codec_id: str) -> bool:
        cid = codec_id or str(result.metadata.get("codec_id", "")).strip().lower()
        if cid in _MERGE_ONLY_CODEC_IDS:
            return True
        if self._session is None or not hasattr(self._session, "document"):
            return False
        has_open_tracks = bool(self._session.document.tracks)
        return not cid and has_open_tracks and result.imported_tracks == 0 and result.imported_fixtures > 0

    def _on_imported(self, result: object, *, codec_id: str = "") -> None:
        if not isinstance(result, CodecImportResult):
            return
        self._last_result = result
        self._last_codec_id = codec_id
        if self._session is not None:
            if self._should_merge_import(result, codec_id) and hasattr(self._session, "merge_document"):
                self._session.merge_document(result.document, label="合并导入资源")
            elif hasattr(self._session, "replace_document"):
                self._session.replace_document(
                    result.document,
                    label="导入工程数据",
                    record_undo=True,
                    bump_patch_rev=True,
                )
        CodecSummaryDialog(
            "导入完成",
            f"已导入 {result.imported_fixtures} 台设备, {result.imported_tracks} 条轨道。",
            result.warnings,
            parent=self,
        ).exec()
        self.accept()


class CodecExportDialog(QDialog):
    """Thin codec-picker dialog delegating encoding to `ctx.codecs` in a background thread."""

    def __init__(
        self,
        ctx: Any = None,
        parent: QWidget | None = None,
        *,
        initial_codec_id: str = "",
    ) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._codecs = getattr(ctx, "codecs", None)
        self._session = getattr(ctx, "session", None)
        self._initial_codec_id = initial_codec_id.strip().lower()
        self._last_result: CodecExportResult | None = None
        self._progress_dlg: TaskProgressDialog | None = None
        self.setObjectName("codec_export_dialog")
        self.setWindowTitle("导出工程 / 格式 (.dmxt/CSV/MVR/OTIO/DDSF/QFPYRO)")
        self.setMinimumWidth(520)
        self._build_ui()
        if self._initial_codec_id:
            idx = self._codec_combo.findData(self._initial_codec_id)
            if idx >= 0:
                self._codec_combo.setCurrentIndex(idx)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        form = QFormLayout()

        self._codec_combo = QComboBox(self)
        if self._codecs is not None and hasattr(self._codecs, "list_all"):
            for codec in self._codecs.list_all():
                desc = codec.descriptor
                if desc.can_export:
                    exts = ", ".join(desc.extensions)
                    self._codec_combo.addItem(f"{desc.display_name} ({exts})", desc.codec_id)
        form.addRow("导出编解码器:", self._codec_combo)

        row = QHBoxLayout()
        self._path_edit = QLineEdit("export.dmxt", self)
        row.addWidget(self._path_edit, 1)
        browse = QPushButton("保存位置…", self)
        browse.clicked.connect(self._browse)
        row.addWidget(browse)
        form.addRow("输出路径:", row)
        root.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("后台导出")
        buttons.accepted.connect(self.start_export)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _browse(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "选择导出路径", self._path_edit.text(), "All Files (*)")
        if path:
            self._path_edit.setText(path)

    def start_export(self) -> None:
        out_path = Path(self._path_edit.text().strip() or "export.dmxt")
        codec_id = str(self._codec_combo.currentData() or "")
        doc = (
            self._session.document
            if self._session is not None and hasattr(self._session, "document")
            else ProjectDocument()
        )

        def _worker(task_ctx: TaskContext) -> CodecExportResult:
            if self._codecs is None or not hasattr(self._codecs, "get"):
                raise RuntimeError("未注册编解码器服务 (ctx.codecs)")
            codec = self._codecs.get(codec_id)
            if codec is None:
                raise ValueError(f"未找到导出解码器: {codec_id}")
            task_ctx.report(0.4, f"正在编码 {codec.descriptor.display_name}…")
            res: CodecExportResult = codec.encode(doc)
            out_path.write_bytes(res.payload)
            task_ctx.report(1.0, "写入完成")
            return res

        dlg = TaskProgressDialog("导出工程数据", f"正在导出至 {out_path.name}…", parent=self)
        self._progress_dlg = dlg
        dlg.task_succeeded.connect(self._on_exported)
        dlg.start_task(_worker)

    def _on_exported(self, result: object) -> None:
        if not isinstance(result, CodecExportResult):
            return
        self._last_result = result
        CodecSummaryDialog(
            "导出完成",
            f"已写入 {result.byte_count} 字节 (SHA-256: {result.sha256_hex[:16]}…)。",
            result.warnings,
            parent=self,
        ).exec()
        self.accept()
