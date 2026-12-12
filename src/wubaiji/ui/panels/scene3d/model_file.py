"""Shared non-blocking model picker and inline feedback for the stage panels."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import QFileDialog, QLabel, QWidget

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .viewmodel import Scene3DViewModel


class ModelFilePrompt(QLabel):
    def __init__(self, vm: Scene3DViewModel, parent: QWidget) -> None:
        super().__init__(parent)
        self._vm = vm
        self._dialog: QFileDialog | None = None
        self._replace_id: str | None = None
        self.setObjectName("sceneModelStatus")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.hide()

    def choose(self, *, replace_id: str | None = None) -> None:
        if self._dialog is not None:
            return
        self.hide()
        self._replace_id = replace_id
        title = "重新链接三维模型" if replace_id is not None else "导入三维模型"
        dialog = QFileDialog(self.parentWidget(), title)
        dialog.setObjectName("sceneModelPicker")
        dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
        dialog.setNameFilter("三维模型 (*.glb *.gltf *.fbx *.obj)")
        dialog.finished.connect(self._finished)
        self._dialog = dialog
        dialog.open()

    def reset(self) -> None:
        """Dismiss a pending choice when its owning view or project changes."""
        if self._dialog is not None:
            self._dialog.reject()
        self.hide()

    @Slot(int)
    def _finished(self, result: int) -> None:
        dialog = self._dialog
        if dialog is None or self.sender() is not dialog:
            return
        self._dialog = None
        dialog.deleteLater()
        if result != QFileDialog.DialogCode.Accepted.value:
            return
        files = dialog.selectedFiles()
        if not files or not files[0]:
            return
        try:
            self._vm.import_model_file(files[0], replace_id=self._replace_id)
        except (OSError, RuntimeError, ValueError) as exc:
            message = {
                "uneditable-model": "模型已锁定，请先解锁。",
                "no-project": "请先打开工程。",
                "unsupported-model": "请选择 GLB、glTF、FBX 或 OBJ 文件。",
                "missing-or-duplicate-id": "模型已移除或标识重复，请检查三维对象。",
            }.get(str(exc), "请检查模型文件是否存在，并选择可读取的本地文件。")
            self.setText(f"导入失败 · {message}")
            set_widget_semantic_props(self, role="status_indicator", variant="danger")
        else:
            action = "已重新链接" if self._replace_id is not None else "已添加模型引用"
            self.setText(f"{action} · {Path(files[0]).name}  ·  Ctrl+Z 可撤销")
            set_widget_semantic_props(self, role="status_indicator", variant="success")
        self.show()
