"""Program and asset credits, LGPL dynamic-linking notice, SBOM path and version."""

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

菜单音乐 · Scott Buckley · CC BY 4.0
https://creativecommons.org/licenses/by/4.0/

'Hymn To The Dawn' by Scott Buckley - released under CC-BY 4.0. www.scottbuckley.com.au
https://www.scottbuckley.com.au/library/hymn-to-the-dawn/
hymn.ogg · 原曲 00:04–02:15

'Sleep' by Scott Buckley - released under CC-BY 4.0. www.scottbuckley.com.au
https://www.scottbuckley.com.au/library/sleep/
sleep.ogg · 原曲 00:04–02:27

'Unraveling' by Scott Buckley - released under CC-BY 4.0. www.scottbuckley.com.au
https://www.scottbuckley.com.au/library/unraveling/
unraveling.ogg · 原曲 00:03–01:57

雾白纪团队从原版 MP3 截取上述片段，重采样至 48 kHz 立体声，
调整音量，添加 2 秒淡入和 6 秒淡出，转码为 Ogg Vorbis。
assets/ui_mode_audio/Ambient/NOTICE.md

舞台交互音效 · Wubaiji · MIT License
九个原创合成音效随项目按 MIT 许可发布。
hover、select、place、brush、cancel、map、enter、zoom、launch
assets/ui_mode_audio/Wubaiji/NOTICE.md

模式切换音与五个保留的旧版舞台音效 · Kenney Interface Sounds 1.0 · CC0 1.0
https://kenney.nl/assets/interface-sounds
assets/ui_mode_audio/Kenney-Interface-Sounds/License.txt

舞台地表贴图 · Poly Haven · CC0 1.0
五个 GLB 场景各内嵌三张 1K 岩石贴图。我们调整了漫反射贴图的白平衡和亮度，
保留原版 OpenGL 法线贴图，并按原尺寸重新压缩了 ARM 贴图（环境光遮蔽、粗糙度、金属度）。

Rock Face · Dario Barresi、Greg Zaal · aurora.glb
https://polyhaven.com/a/rock_face

Rock Face 03 · Dario Barresi、Rico Cilliers · tide.glb、ember.glb
https://polyhaven.com/a/rock_face_03

Cliff Side · Dario Barresi、James Ray Cock、Jenelle van Heerden · cloud.glb、forest.glb
https://polyhaven.com/a/cliff_side

Kenney 与 Poly Haven 资源适用的 CC0 1.0 公共领域贡献声明
https://creativecommons.org/publicdomain/zero/1.0/
"""


class AboutLicensesDialog(QDialog):
    """Displays version, program licenses, bundled asset credits and the SBOM path."""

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
