"""AboutLicensesDialog: MIT notice + LGPL dynamic-boundary notice + SBOM path + version."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

APP_VERSION = "3.0.0"

LGPL_NOTICE_TEXT = """雾白纪 ULTRA v3.0.0 (Route B Commercial Architecture)

主程序许可: MIT License
Copyright (c) Wubaiji Team

LGPL 动态链接合规边界声明:
本软件严格通过动态链接方式使用以下 LGPL 组件，零静态链接且零 PyQt6/GPL 组件：
1. PySide6 (Qt for Python) — LGPL-3.0 (动态加载 Qt6*.dll)
2. PySide6-QtAds (Qt Advanced Docking System) — LGPL-2.1 (动态加载)
3. PyAV / FFmpeg 共享库 — LGPL-2.1+ (动态加载 av*.dll，零静态 ffmpeg.exe)

用户可按 LGPL-3.0 / LGPL-2.1 条款替换对应共享库 DLL。
"""


class AboutLicensesDialog(QDialog):
    """Displays version, MIT license, LGPL dynamic-boundary compliance notice, and SBOM path."""

    def __init__(self, sbom_path: str | Path | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("about_licenses_dialog")
        self.setWindowTitle("关于 雾白纪 ULTRA 与开源许可")
        self.setMinimumSize(520, 360)

        resolved_sbom = str(sbom_path) if sbom_path is not None else "sbom/wubaiji-cyclonedx.json"

        root = QVBoxLayout(self)
        root.addWidget(QLabel(f"<b>雾白纪 ULTRA</b> · 版本 {APP_VERSION}", self))
        root.addWidget(QLabel(f"SBOM 物料清单路径: {resolved_sbom}", self))

        text = QPlainTextEdit(self)
        text.setReadOnly(True)
        text.setPlainText(LGPL_NOTICE_TEXT)
        root.addWidget(text, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
