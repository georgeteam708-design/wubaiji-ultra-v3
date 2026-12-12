"""Transient WB3D component outlines. Never submit asset or lighting replacements."""

from __future__ import annotations

import logging
import math
import time
import uuid
from collections.abc import Callable
from typing import Final

import msgspec

from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.ports.services import IRender3DHost

_LOG = logging.getLogger(__name__)
# The native fallback draws a generic box. Restrict previews to geometry matching
# the default projector and wall dimensions in video_projection_pass.hpp.
_SUPPORTED: Final = ("projector", "waterscreen_arc", "wall")
_PREPARE, _MOVE, _CLEAR = 1, 2, 3


class WorldGhost:
    """Coalesce pointer samples into at most 30 native projection updates per second."""

    def __init__(self, host: IRender3DHost | None, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._host = host
        self._clock = clock
        self._next = 0.0
        self._pending: tuple[str, float, float] | None = None
        self._component = ""
        self._payload = ""

    def queue(self, component: str, x: float, y: float) -> None:
        """Use Qt logical pixels. Native projection already divides the viewport by DPI."""
        if component not in _SUPPORTED or not (0 <= x < 1e6 and 0 <= y < 1e6):
            self.clear()
            return
        if self._component and self._component != component:
            self.clear()
        self._pending = component, x, y

    def flush(self) -> int:
        """Return the remaining delay in milliseconds, or zero if no work remains."""
        if self._pending is None:
            return 0
        now = self._clock()
        if now < self._next:
            return math.ceil((self._next - now) * 1000)
        self._next = now + 1 / 30
        component, x, y = self._pending
        self._pending = None
        if not self._component:
            # Native clear consumes the component but retains the token. Each new
            # preview therefore needs a fresh token, even for the same component.
            self._payload = msgspec.json.encode({"token": uuid.uuid4().hex, "component_kind": component}).decode()
            if not self._send(_PREPARE):
                return 0
            self._component = component
        if not self._send(_MOVE, (x, y)):
            self.clear()
        return 0

    def clear(self) -> None:
        self._pending = None
        if self._component:
            self._send(_CLEAR)
            self._component = self._payload = ""

    def _send(self, op: int, xy: tuple[float, float] | None = None) -> bool:
        if self._host is None:
            return False
        try:
            wire = Wb3dWireCodec.encode_cmd_set_scene_assets(
                token="main", library_ghost_op=op, library_ghost_payload_json=self._payload, library_ghost_xy=xy
            )
            self._host.submit_command_fb(wire)
        except (OSError, RuntimeError, ValueError):
            _LOG.debug("Stage outline unavailable", exc_info=True)
            return False
        return True
