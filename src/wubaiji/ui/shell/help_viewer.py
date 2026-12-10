"""Offline help & user manual launcher (ZERO `QtWebEngine`).

Resolves canonical offline documentation under:
- `assets/tutorial/用户手册.html`

Opens pages in the user's system browser via `QDesktopServices.openUrl` or displays them
inside a lightweight built-in `QTextBrowser` dialog (`OfflineDocDialog`).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Final

from wubaiji.ui.theme.icons import resolve_repo_root

_LOG = logging.getLogger(__name__)

USER_MANUAL_REL: Final[str] = "assets/tutorial/用户手册.html"


def resolve_user_manual_path(*, repo_root: Path | None = None) -> Path | None:
    """Return the path to `assets/tutorial/用户手册.html` if present."""
    root = repo_root if repo_root is not None else resolve_repo_root()
    candidate = root / USER_MANUAL_REL
    return candidate if candidate.is_file() else None


class HelpViewer:
    """Offline documentation launcher with zero `QtWebEngine` dependency."""

    def __init__(self, *, repo_root: Path | None = None, parent: Any = None) -> None:
        self._repo_root = repo_root if repo_root is not None else resolve_repo_root()
        self._parent = parent

    def manual_path(self) -> Path | None:
        return resolve_user_manual_path(repo_root=self._repo_root)

    def open_in_browser(self, target: Path | None) -> bool:
        """Open a local HTML document via `QDesktopServices.openUrl`."""
        if target is None or not target.is_file():
            return False
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve()))))

    def open_user_manual(self, *, embedded: bool = False) -> bool:
        """Open `assets/tutorial/用户手册.html` via browser or lightweight `QTextBrowser`."""
        path = self.manual_path()
        if path is None:
            _LOG.warning("User manual not found under %s", self._repo_root / USER_MANUAL_REL)
            return False
        if embedded:
            self.show_embedded_doc(path, title="雾白纪 ULTRA 用户手册")
            return True
        return self.open_in_browser(path)

    def show_embedded_doc(self, path: Path, *, title: str = "离线文档") -> Any:
        """Display a local HTML file inside a lightweight PySide6 `QTextBrowser` dialog."""
        from PySide6.QtCore import QUrl
        from PySide6.QtWidgets import QDialog, QPushButton, QTextBrowser, QVBoxLayout

        dlg = QDialog(self._parent)
        dlg.setObjectName("wubaiji_offline_doc_dialog")
        dlg.setWindowTitle(title)
        dlg.resize(860, 620)
        layout = QVBoxLayout(dlg)

        browser = QTextBrowser(dlg)
        browser.setOpenExternalLinks(True)
        browser.setSource(QUrl.fromLocalFile(str(path.resolve())))
        layout.addWidget(browser, 1)

        open_ext = QPushButton("在系统浏览器中打开", dlg)
        open_ext.clicked.connect(lambda: self.open_in_browser(path))
        layout.addWidget(open_ext)

        dlg.show()
        return dlg


__all__ = [
    "USER_MANUAL_REL",
    "HelpViewer",
    "resolve_user_manual_path",
]
