"""One event-driven Godot FileAccess pipe for a linked Windows stage."""

from __future__ import annotations

import ctypes
import sys
from typing import Final

from PySide6.QtCore import QProcess, Signal, Slot
from PySide6.QtNetwork import QLocalServer, QLocalSocket

_LIMIT: Final = 64


def _client_pid(socket: QLocalSocket) -> int:
    pid = ctypes.c_ulong()
    handle = ctypes.c_void_p(int(socket.socketDescriptor()))
    if ctypes.windll.kernel32.GetNamedPipeClientProcessId(handle, ctypes.byref(pid)):
        return pid.value
    return 0


class StageLink(QLocalServer):
    """First line identifies the child's own surface. Every later line is just an ID."""

    attached = Signal(object)
    requested = Signal(str)

    def __init__(self, child: QProcess, ids: tuple[str, ...]) -> None:
        super().__init__(child)
        self.child = child
        self.ids = {key.encode("ascii"): key for key in ids}
        self.peer: QLocalSocket | None = None
        self.ready = False
        self.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.setListenBacklogSize(1)
        self.newConnection.connect(self._accept)

    def arguments(self, ticket: str) -> list[str]:
        if sys.platform == "win32" and self.listen("LOCAL\\wbj-stage-" + ticket):
            return ["--live-routes", ",".join(self.ids.values())]
        return []

    @Slot()
    def _accept(self) -> None:
        socket = self.nextPendingConnection()
        if socket is None:
            return
        pid = self.child.processId()
        if not pid or self.peer is not None or _client_pid(socket) != pid:
            socket.abort()
            socket.deleteLater()
            return
        self.peer = socket
        self.close()
        socket.setReadBufferSize(_LIMIT + 1)
        socket.readyRead.connect(self._read)
        self._read()

    @Slot()
    def _read(self) -> None:
        socket = self.peer
        if socket is None:
            return
        while self.peer is socket and socket.canReadLine():
            frame = bytes(socket.readLine().data())
            if len(frame) > _LIMIT or not self._receive(frame[:-1]):
                socket.abort()
                return
        if self.peer is socket and socket.bytesAvailable() >= _LIMIT:
            socket.abort()

    def _receive(self, line: bytes) -> bool:
        if not self.ready:
            if not line.isdigit() or len(line) > 19:
                return False
            self.ready = True
            self.attached.emit(int(line))
            return True
        key = self.ids.get(line)
        if key is None:
            return False
        self.requested.emit(key)
        return True

    def dispose(self) -> None:
        self.close()
        if self.peer is not None:
            self.peer.abort()
            self.peer = None
        self.deleteLater()
