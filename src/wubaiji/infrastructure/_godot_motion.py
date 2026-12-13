"""Batch timeline-driven mounting angles, motor axes, lighting and lift for Godot.

WB3D decodes the commanded direction as Ry * Rx * Rz * joint1 * ... * +Y.
The exported directions are target poses, not network feedback or simulated slew.
All DMX references in this module are zero-based slots inside an admitted rig.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE

if TYPE_CHECKING:
    import numpy as np

type Row = dict[str, Any]
type Head = tuple[int, int, int, int, int]
_STRIDE: Final = DMX_CHANNELS_PER_UNIVERSE + 2


@dataclass(slots=True)
class _Axis:
    high: int
    low: int
    axis: tuple[float, float, float]
    minimum: float
    maximum: float


def _axes(spec: Row, base: int) -> list[tuple[str, _Axis]]:
    slots = {kind: (high, low) for high, low, kind in spec["channels"]}
    result = []
    for joint in spec.get("joints", ()):
        high, low = slots[joint["kind"]]
        lo, hi = sorted((joint["min"], joint["max"]))
        # Duplicating the coarse byte is exact in a 16-bit channel: 257 / 65535 == 1 / 255.
        result.append((joint["role"], _Axis(base + high, base + (low if low >= 0 else high), joint["axis"], lo, hi)))
    return result


@dataclass(slots=True)
class Motion:
    _universes: dict[int, int] = field(default_factory=dict)
    _motors: list[tuple[tuple[float, float, float], list[_Axis]]] = field(default_factory=list)
    _lamps: list[tuple[int, list[Head]]] = field(default_factory=list)
    _lifts: list[_Axis] = field(default_factory=list)

    def add(self, metadata: Row, universe: int, spec: Row, heads: tuple[Head, ...], *, nozzle: bool) -> None:
        if not heads and not spec.get("joints"):
            return
        base = self._universes.setdefault(universe, len(self._universes) * _STRIDE)
        rotate = []
        for role, axis in _axes(spec, base):
            if role == "lift" and not nozzle:
                metadata.update(
                    lift_index=len(self._lifts), lift_min_m=axis.minimum, lift_max_m=axis.maximum, lift_axis=axis.axis
                )
                self._lifts.append(axis)
            elif role == "rotate" and nozzle:
                rotate.append(axis)
        if rotate:
            metadata["direction_index"] = len(self._motors)
            self._motors.append((metadata["rotation_deg"], rotate))
        if not nozzle and heads:
            index = len(self._lamps)
            metadata["lamp_index"] = index
            self._lamps.append((base, list(heads)))

    @property
    def strides(self) -> tuple[int, int, int]:
        return (3 * len(self._motors), 3 * len(self._lamps), len(self._lifts))

    def prepare(self, count: int) -> tuple[Row, MotionWriter | None]:
        direction, lamp, lift = self.strides
        row = {
            "direction_count": len(self._motors),
            "lamp_count": len(self._lamps),
            "lift_count": lift,
            "directions": bytearray(count * direction),
            "lamps": bytearray(count * lamp),
            "lifts": bytearray(count * lift),
        }
        return row, MotionWriter(self, row) if any(self.strides) else None


class MotionWriter:
    """Limit scratch space by batching no more than 32 frames or 65,536 joint samples."""

    def __init__(self, motion: Motion, row: Row) -> None:
        import numpy as np

        self.universes = tuple(motion._universes)
        self._step = min(32, max(1, 65536 // max(motion.strides)), max(1, (4 << 20) // (_STRIDE * len(self.universes))))
        self._raw = bytearray()
        self._output = row
        self._mount = np.deg2rad(np.asarray([m for m, _ in motion._motors]))
        self._axes = []
        for i in reversed(range(max((len(a) for _, a in motion._motors), default=0))):
            missing = _Axis(0, 0, (0, 1, 0), 0, 0)
            rows = [a[i] if i < len(a) else missing for _, a in motion._motors]
            axis = np.array([a.axis for a in rows], dtype=float)
            axis /= np.maximum(1e-9, np.linalg.norm(axis, axis=1)[:, None])
            self._axes.append(
                (
                    np.array([a.high for a in rows]),
                    np.array([a.low for a in rows]),
                    axis,
                    np.deg2rad([a.minimum for a in rows]),
                    np.deg2rad([a.maximum - a.minimum for a in rows]),
                )
            )
        self._lights = []
        for i in range(max((len(h) for _, h in motion._lamps), default=0)):
            self._lights.append(
                np.asarray(
                    [
                        [base + n for n in heads[i]] if i < len(heads) else [DMX_CHANNELS_PER_UNIVERSE] * 5
                        for base, heads in motion._lamps
                    ]
                )
            )
        self._lift = np.array([(a.high, a.low) for a in motion._lifts])
        self._first = 0

    def append(self, index: int, packets: dict[int, bytes], dark: bytes, last: bool) -> None:
        self._raw.extend(b"".join(packets.get(u, dark) for u in self.universes))
        count = index - self._first + 1
        if count < self._step and not last:
            return
        self._flush(count)
        self._first = index + 1
        self._raw.clear()

    def _write(self, key: str, data: np.ndarray) -> None:
        start = self._first * data.shape[1]
        self._output[key][start : start + data.size] = data.astype("uint8").tobytes()

    def _flush(self, count: int) -> None:
        import numpy as np

        block = np.frombuffer(self._raw, dtype=np.uint8).reshape(count, -1)
        if self._axes:
            self._write("directions", self._directions(block))
        if self._lights:
            final = np.zeros((count, len(self._lights[0]), 3), dtype=np.uint32)
            for lookup in self._lights:
                data = block[:, lookup].astype(np.uint32)
                rgb = ((data[:, :, :3] + data[:, :, 3:4]) * data[:, :, 4:5] + 127) // 255
                np.maximum(final, rgb, out=final)
            self._write("lamps", np.minimum(255, final).reshape(count, -1))
        if self._lift.size:
            lift = block[:, self._lift].astype(np.uint32)
            self._write("lifts", (lift[:, :, 0] * 256 + lift[:, :, 1] + 128) // 257)

    def _directions(self, block: np.ndarray) -> np.ndarray:
        import numpy as np

        v = np.zeros((len(block), len(self._mount), 3))
        v[:, :, 1] = 1
        for high, low, axis, lo, span in self._axes:
            angle = lo + span * ((block[:, high] * 256.0 + block[:, low]) / 65535)
            c = np.cos(angle)[:, :, None]
            v = (
                v * c
                + np.cross(axis, v) * np.sin(angle)[:, :, None]
                + axis * np.sum(axis * v, axis=2, keepdims=True) * (1 - c)
            )
        for i in (2, 0, 1):
            x, y = (i + 1) % 3, (i + 2) % 3
            c, s = np.cos(self._mount[:, i]), np.sin(self._mount[:, i])
            v[:, :, x], v[:, :, y] = v[:, :, x] * c - v[:, :, y] * s, v[:, :, x] * s + v[:, :, y] * c
        return np.rint(v * 127 + 128).reshape(len(block), -1)
