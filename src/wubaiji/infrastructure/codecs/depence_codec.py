"""Headless DEPENCE R4 (`.depence`) archive codec implementing `IFormatCodec`.

Zero Qt imports, zero UI dialogs. Supports:
  - Plain ZIP and PKWARE ZipCrypto-encrypted entries (STORED and raw deflate `-15`)
  - Safe XML parsing (blocks DTD/ENTITY expansion and path traversal)
  - Per-object `<Mode>` resolution (prevents shared-ModeGUID channel bleed)
  - 1-based `Slot1` offset alignment (`start_channel = dmxChan + min(Slot1) - 1`),
    gap/leading placeholder preservation, 16-bit `_fine` pairing, and `motor_z=0` invariance
  - Selection groups (`TGroupFolder` / `TSelectionGroup`) -> `FixtureGroup`
  - `TSpline3D` / `TStarSpline` / `TCircleSpline` -> `SplineSpec`
  - `Showfiles/*.show` -> `TimelineProgram` / `Track` / `Clip`
  - `Content/Geometry.dat` (`SN3DGEOMETRY`) + `resource.depack` texture lookup -> GLB v2 bytes
"""

from __future__ import annotations

import io
import json
import math
import os
import re
import struct
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import numpy as np
from scipy.spatial.transform import Rotation

from wubaiji.domain.enums import ABSOLUTE_HOME_MOTOR_CHANNELS, TrackKind
from wubaiji.domain.fixtures import (
    ChannelModeRange,
    FixtureGroup,
    FixtureInstance,
    FixtureProfile,
)
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.substores import SplineSpec
from wubaiji.domain.timeline import Clip, ClipFadeConfig, ClipMetadata, ClipTiming, TimelineProgram, Track
from wubaiji.ports.registries import CodecDescriptor, CodecExportResult, CodecImportResult

ENV_DEPENCE_ZIPCRYPTO_KEYS: Final[str] = "WUBAIJI_DEPENCE_ZIPCRYPTO_KEYS"
ENV_DFIX_ZIPCRYPTO_KEYS: Final[str] = "WUBAIJI_DFIX_ZIPCRYPTO_KEYS"
ZERO_GUID: Final[str] = "00000000-0000-0000-0000-000000000000"
MAX_DEPENCE_XML_BYTES: Final[int] = 512 * 1024 * 1024
MAX_ZIP_MEMBER_BYTES: Final[int] = 1024 * 1024 * 1024
_MAX_ZIP_RATIO: Final[float] = 100.0
_XML_UNSAFE_RE: Final[re.Pattern[bytes]] = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_CM_TO_M: Final[float] = 0.01

_FEATURE_TO_CHANNEL: Final[dict[str, str]] = {
    "TFeature_Red": "R",
    "TFeature_Green": "G",
    "TFeature_Blue": "B",
    "TFeature_White": "W",
    "TFeature_Dimmer": "dimmer",
    "TFeature_Intensity": "dimmer",
    "TFeature_MotorPan": "motor_x",
    "TFeature_MotorTilt": "motor_y",
    "TFeature_MotorYaw": "motor_x",
    "TFeature_MoveMotor": "motor_z",
    "TFeature_MotorPan_Fine": "motor_x_fine",
    "TFeature_MotorTilt_Fine": "motor_y_fine",
    "TFeature_PumpPower": "pump",
    "TFeature_Pump": "pump",
    "TFeature_PumpOn": "pump",
    "TFeature_PumpOff": "pump",
    "TFeature_Valve": "valve",
    "TFeature_ValveClose": "valve",
    "TFeature_ValveOpen": "valve",
}

_FINE_CHANNEL_OF: Final[dict[str, str]] = {
    "motor_x": "motor_x_fine",
    "motor_y": "motor_y_fine",
    "motor_z": "motor_z_fine",
}

_FUNCTION_NAMES: Final[tuple[str, ...]] = (
    "中心",
    "仪动",
    "center",
    "centre",
    "速度",
    "speed",
    "控制方式",
    "control mode",
    "control pan",
    "control tilt",
)
_OPEN_CLOSE_NAMES: Final[tuple[str, ...]] = ("zoom", "开合", "变径", "花洒", "aperture", "iris", "spread")
_AXIS_TYPES: Final[frozenset[str]] = frozenset({"motor_x", "motor_y", "motor_z"})
_MOTOR_TYPES: Final[tuple[str, ...]] = ("TMotorObject", "TMoveMotor")
_SPLINE_TYPES: Final[tuple[str, ...]] = ("TSpline3D", "TStarSpline", "TCircleSpline")


def _make_crc_table() -> tuple[int, ...]:
    table: list[int] = []
    for n in range(256):
        c = n
        for _ in range(8):
            c = ((c >> 1) ^ 0xEDB88320) if (c & 1) else (c >> 1)
        table.append(c)
    return tuple(table)


_CRC_TABLE: Final[tuple[int, ...]] = _make_crc_table()


class ZipCryptoStream:
    """Pure-Python Info-ZIP PKWARE ZipCrypto keystream engine."""

    __slots__ = ("k0", "k1", "k2")

    def __init__(self, k0: int, k1: int, k2: int) -> None:
        self.k0 = k0 & 0xFFFFFFFF
        self.k1 = k1 & 0xFFFFFFFF
        self.k2 = k2 & 0xFFFFFFFF

    @classmethod
    def from_keys(cls, x: int, y: int, z: int) -> ZipCryptoStream:
        return cls(x, y, z)

    @classmethod
    def from_password(cls, password: bytes) -> ZipCryptoStream:
        st = cls(305419896, 591751049, 878082192)
        for byte_val in password:
            st.k0 = (st.k0 >> 8) ^ _CRC_TABLE[(st.k0 ^ byte_val) & 0xFF]
            st.k1 = ((st.k1 + (st.k0 & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
            st.k2 = (st.k2 >> 8) ^ _CRC_TABLE[(st.k2 ^ (st.k1 >> 24)) & 0xFF]
        return st

    def decrypt(self, data: bytes) -> bytes:
        out = bytearray(len(data))
        k0, k1, k2 = self.k0, self.k1, self.k2
        tab = _CRC_TABLE
        for idx, c in enumerate(data):
            tmp = (k2 | 2) & 0xFFFF
            p = c ^ (((tmp * (tmp ^ 1)) >> 8) & 0xFF)
            out[idx] = p
            k0 = (k0 >> 8) ^ tab[(k0 ^ p) & 0xFF]
            k1 = ((k1 + (k0 & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
            k2 = (k2 >> 8) ^ tab[(k2 ^ (k1 >> 24)) & 0xFF]
        self.k0, self.k1, self.k2 = k0, k1, k2
        return bytes(out)

    def encrypt(self, data: bytes) -> bytes:
        out = bytearray(len(data))
        k0, k1, k2 = self.k0, self.k1, self.k2
        tab = _CRC_TABLE
        for idx, p in enumerate(data):
            tmp = (k2 | 2) & 0xFFFF
            c = p ^ (((tmp * (tmp ^ 1)) >> 8) & 0xFF)
            out[idx] = c
            k0 = (k0 >> 8) ^ tab[(k0 ^ p) & 0xFF]
            k1 = ((k1 + (k0 & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
            k2 = (k2 >> 8) ^ tab[(k2 ^ (k1 >> 24)) & 0xFF]
        self.k0, self.k1, self.k2 = k0, k1, k2
        return bytes(out)


def resolve_env_zipcrypto_keys(env_var: str) -> tuple[int, int, int] | None:
    """Read optional user-supplied PKWARE ZipCrypto keys (`k0,k1,k2` hex) from `env_var`."""
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        return None
    parts = [tok for tok in re.split(r"[\s,;]+", raw) if tok]
    if len(parts) != 3:
        raise ValueError(f"{env_var} must contain 3 hex keys formatted as k0,k1,k2 (got {len(parts)})")
    try:
        k0, k1, k2 = (int(part, 16) & 0xFFFFFFFF for part in parts)
    except ValueError as exc:
        raise ValueError(f"{env_var} contains invalid hex ZipCrypto key: {raw!r}") from exc
    return (k0, k1, k2)


def resolve_zipcrypto_keys(
    *,
    keys: Sequence[int] | None = None,
    password: bytes | str | None = None,
    env_var: str | None = None,
) -> tuple[int, int, int] | None:
    """Resolve PKWARE ZipCrypto keys from explicit keys, password, or optional env var."""
    if keys is not None:
        if len(keys) != 3:
            raise ValueError(f"ZipCrypto keys must contain exactly 3 integers (got {len(keys)})")
        return (int(keys[0]) & 0xFFFFFFFF, int(keys[1]) & 0xFFFFFFFF, int(keys[2]) & 0xFFFFFFFF)
    if password is not None:
        pw_bytes = password.encode("utf-8") if isinstance(password, str) else bytes(password)
        st = ZipCryptoStream.from_password(pw_bytes)
        return (st.k0, st.k1, st.k2)
    if env_var:
        return resolve_env_zipcrypto_keys(env_var)
    return None


def safe_zip_entry(entry: str) -> bool:
    if not entry or entry.startswith(("/", "\\")) or ":" in entry:
        return False
    return ".." not in entry.replace("\\", "/").split("/")


def validate_zip_member_info(
    info: zipfile.ZipInfo,
    *,
    max_bytes: int = MAX_ZIP_MEMBER_BYTES,
    max_ratio: float = _MAX_ZIP_RATIO,
) -> None:
    if not safe_zip_entry(info.filename):
        raise ValueError(f"Unsafe ZIP member path: {info.filename!r}")
    if info.file_size < 0 or info.compress_size < 0 or info.file_size > max_bytes:
        raise ValueError(f"ZIP member size out of bounds ({info.file_size} > {max_bytes}): {info.filename}")
    if info.file_size > 1024 * 1024 and (info.compress_size == 0 or (info.file_size / info.compress_size) > max_ratio):
        raise ValueError(f"ZIP member compression ratio exceeds {max_ratio:.0f}x: {info.filename}")


def read_zip_entry_bytes(
    source_bytes: bytes,
    entry: str,
    *,
    keys: tuple[int, int, int] | None = None,
    password: bytes | str | None = None,
    env_var: str = ENV_DEPENCE_ZIPCRYPTO_KEYS,
    max_bytes: int = MAX_ZIP_MEMBER_BYTES,
) -> bytes:
    """Read a plain or ZipCrypto-encrypted (STORED or raw deflate -15) member from ZIP bytes."""
    buf = io.BytesIO(source_bytes)
    with zipfile.ZipFile(buf) as archive:
        info = archive.getinfo(entry)
        validate_zip_member_info(info, max_bytes=max_bytes)
        if not (info.flag_bits & 0x1):
            return archive.read(entry)

    resolved_keys = resolve_zipcrypto_keys(keys=keys, password=password, env_var=env_var)
    if resolved_keys is None:
        raise ValueError(
            f"ZIP entry {entry!r} is ZipCrypto-encrypted; encrypted third-party archives require "
            f"user-supplied credentials via `keys`/`password` or {env_var}."
        )
    if info.compress_type not in (0, 8):
        raise ValueError(f"Unsupported compression method {info.compress_type} for encrypted entry {entry}")

    buf.seek(info.header_offset)
    hdr = buf.read(30)
    if len(hdr) != 30:
        raise ValueError("Truncated ZIP local file header")
    sig, _v, _flag, _m, _mt, _md, _crc, _cs, _us, nlen, elen = struct.unpack("<IHHHHHIIIHH", hdr)
    if sig != 0x04034B50:
        raise ValueError(f"Invalid ZIP local file header signature: 0x{sig:x}")
    buf.seek(nlen + elen, io.SEEK_CUR)
    encrypted_payload = buf.read(info.compress_size)
    decrypted = ZipCryptoStream.from_keys(*resolved_keys).decrypt(encrypted_payload)
    body = decrypted[12:]
    if info.compress_type == 8:
        return zlib.decompress(body, -15)
    return body


def parse_xml_bytes_safe(raw: bytes, *, max_bytes: int = MAX_DEPENCE_XML_BYTES) -> ET.Element:
    if len(raw) > max_bytes:
        raise ValueError(f"XML payload exceeds limit ({len(raw)} > {max_bytes})")
    if _XML_UNSAFE_RE.search(raw):
        raise ValueError("XML DTD/ENTITY declarations are forbidden")
    text = raw.decode("utf-8-sig", errors="replace")
    return ET.fromstring(text)


def _ln(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _at(el: ET.Element, key: str) -> str | None:
    val = el.attrib.get(key)
    if val is not None:
        return val
    for k, v in el.attrib.items():
        if _ln(k) == key:
            return v
    return None


def _f(v: Any, default: float = 0.0) -> float:
    try:
        res = float(str(v).strip())
    except (ValueError, TypeError, AttributeError):
        return default
    return res if math.isfinite(res) else default


def _i(v: Any, default: int = 0) -> int:
    try:
        res = float(str(v).strip())
    except (ValueError, TypeError, AttributeError):
        return default
    if not math.isfinite(res):
        return default
    return int(res)


def _b(v: Any) -> bool:
    return str(v or "").strip().lower() in ("true", "1", "yes")


@dataclass
class DepenceChannelDef:
    channel_type: str
    source_name: str
    feature: str
    default_value: int
    is_virtual: bool
    slot1: int = 0
    sub_fixture_id: int = 0
    modes: list[dict[str, Any]] = field(default_factory=list)
    kind: str = "analog"
    is_fine: bool = False
    parameter: int = 0


def _classify_kind(features: list[ET.Element]) -> str:
    spans = sorted((_f(_at(f, "Minimum_Value")), _f(_at(f, "Maximum_Value"))) for f in features)
    if len(spans) <= 1:
        return "analog"
    disjoint = all(spans[i][1] < spans[i + 1][0] for i in range(len(spans) - 1))
    if not disjoint:
        if spans[0][0] <= 0.02 and spans[-1][1] >= 0.98:
            return "onoff"
        return "analog"
    lo, hi = spans[0][0], spans[-1][1]
    if len(spans) == 2 and lo <= 0.02 and hi >= 0.98:
        return "onoff"
    return "mode"


def _has_continuous_binding(source: ET.Element, feature: str) -> bool:
    linked = any(_ln(item.tag) == "Object" and _at(item, "LinkedGUID") for item in source.iter())
    continuous = any(
        _ln(item.tag) == "Feature" and _at(item, "TypeName") == feature and _at(item, "Value_Type") == "3"
        for item in source.iter()
    )
    return bool(linked and continuous)


def _source_channel_type(source: ET.Element, candidate: str, kind: str, feature: str) -> str:
    name = str(_at(source, "Name") or "").strip().lower()
    if (candidate in _AXIS_TYPES or feature == "TFeature_MotorAngle") and (
        kind == "mode" or any(w in name for w in _FUNCTION_NAMES)
    ):
        return ""
    if feature == "TFeature_MotorAngle" and any(w in name for w in _OPEN_CLOSE_NAMES):
        return ""
    if feature == "TFeature_MotorAngle" and kind == "analog":
        return "motor_x" if _has_continuous_binding(source, feature) else candidate
    return candidate


def _physical_slot_layout(channels: list[DepenceChannelDef]) -> list[DepenceChannelDef]:
    """Keep gaps between explicit 1-based physical slots and retain leading offsets."""
    if not channels or any(ch.slot1 <= 0 for ch in channels):
        return channels
    by_slot = {ch.slot1: ch for ch in channels}
    if len(by_slot) != len(channels):
        return channels
    return [
        by_slot.get(slot)
        or DepenceChannelDef(
            channel_type="placeholder",
            source_name="",
            feature="",
            default_value=0,
            is_virtual=False,
            slot1=slot,
        )
        for slot in range(min(by_slot), max(by_slot) + 1)
    ]


def _channel_from_source(src: ET.Element) -> tuple[DepenceChannelDef, DepenceChannelDef | None]:
    features: list[ET.Element] = []
    for f in src.iter():
        if _ln(f.tag) == "Feature":
            tn = _at(f, "TypeName") or ""
            if tn and tn != "TFeature_RAW":
                features.append(f)
    feature = (_at(features[0], "TypeName") or "") if features else ""
    default_value = 0
    priority = 0
    for cd in src.iter():
        if _ln(cd.tag) == "ControlData":
            default_value = _i(_at(cd, "DMXHomeValue"), 0)
            priority = _i(_at(cd, "Priority"), 0)
            break
    slot1 = _i(_at(src, "Slot1"), 0)
    is_virtual = priority < 0 or _at(src, "IsVirtualSource") in ("True", "true", "1")
    kind = _classify_kind(features)

    modes: list[dict[str, Any]] = []
    if kind != "analog":
        for f in features:
            text = (_at(f, "Text") or "").strip()
            if not text:
                continue
            mn = max(0.0, min(1.0, _f(_at(f, "Minimum_Value"))))
            mx = max(0.0, min(1.0, _f(_at(f, "Maximum_Value"))))
            modes.append(
                {
                    "name": text,
                    "dmx_min": round(mn * 255.0),
                    "dmx_max": round(mx * 255.0),
                }
            )

    ch_type = _source_channel_type(src, _FEATURE_TO_CHANNEL.get(feature, ""), kind, feature)
    if not ch_type and kind == "onoff":
        sem_text = " ".join((_at(f, "Text") or "") for f in features).lower()
        src_name = (_at(src, "Name") or "").lower()
        if ("valve" in sem_text or "阀" in sem_text) and ("ignition" not in src_name and "gas" not in src_name):
            ch_type = "valve"
        elif "pump" in sem_text or "泵" in sem_text:
            ch_type = "pump"

    if ch_type in ("pump", "valve") and len(modes) > 2:
        ch_type = ""

    ch = DepenceChannelDef(
        channel_type=ch_type,
        source_name=_at(src, "Name") or "",
        feature=feature,
        default_value=default_value,
        is_virtual=is_virtual,
        slot1=slot1,
        sub_fixture_id=_i(_at(src, "SubFixtureID"), 0),
        modes=modes,
        kind=kind,
        parameter=_i(_at(src, "Parameter"), 0),
    )

    slot2 = _i(_at(src, "Slot2"), 0)
    fine: DepenceChannelDef | None = None
    if _at(src, "SlotType") == "1" and slot2 == slot1 + 1 and slot1 > 0 and not is_virtual:
        fine_ct = _FINE_CHANNEL_OF.get(ch_type, "")
        fine = DepenceChannelDef(
            channel_type=fine_ct,
            source_name=(_at(src, "Name") or "") + " Fine",
            feature=feature,
            default_value=0,
            is_virtual=False,
            slot1=slot2,
            sub_fixture_id=_i(_at(src, "SubFixtureID"), 0),
            is_fine=True,
        )
    return ch, fine


def parse_depence_mode(mode_el: ET.Element) -> list[DepenceChannelDef]:
    """Parse a `<Mode>` element into slot-ordered physical channels plus trailing virtual channels."""
    parsed: list[DepenceChannelDef] = []
    for src in mode_el.iter():
        if _ln(src.tag) == "Source":
            ch, fine = _channel_from_source(src)
            parsed.append(ch)
            if fine is not None:
                parsed.append(fine)
    phys = [c for c in parsed if not c.is_virtual]
    virt = [c for c in parsed if c.is_virtual]
    phys.sort(key=lambda c: c.slot1)
    fn = 0
    for ch in phys:
        if not ch.channel_type:
            fn += 1
            ch.channel_type = f"function_{fn}"

    seen_ct: dict[str, int] = {}
    for ch in phys:
        if ch.is_fine or not ch.channel_type:
            continue
        ct = ch.channel_type
        n = seen_ct.get(ct, 0) + 1
        seen_ct[ct] = n
        if n > 1:
            if ct == "motor_x" and ("yaw" in ch.source_name.lower() or "yaw" in ch.feature.lower()):
                zn = seen_ct.get("motor_z", 0) + 1
                seen_ct["motor_z"] = zn
                ch.channel_type = "motor_z" if zn == 1 else f"motor_z#{zn}"
                continue
            ch.channel_type = f"{ct}#{n}"

    for ch in phys:
        if not ch.is_fine:
            continue
        partner = next((p for p in phys if p.slot1 == ch.slot1 - 1), None)
        if partner is not None and partner.channel_type:
            ch.channel_type = f"{partner.channel_type}_fine"

    return _physical_slot_layout(phys) + virt


def _mode_content_fingerprint(m: ET.Element) -> tuple[Any, ...]:
    rows: list[Any] = []
    cur_src: ET.Element | None = None
    cur_feats: list[tuple[str, str, str, str]] = []
    cur_cds: list[tuple[str, str]] = []
    for el in m.iter():
        tag = _ln(el.tag)
        if tag == "Source":
            if cur_src is not None:
                rows.append(
                    (
                        str(_at(cur_src, "Slot1") or ""),
                        str(_at(cur_src, "Name") or ""),
                        str(_at(cur_src, "IsVirtualSource") or ""),
                        str(_at(cur_src, "Slot2") or ""),
                        str(_at(cur_src, "SlotType") or ""),
                        str(_at(cur_src, "Parameter") or ""),
                        str(_at(cur_src, "SubFixtureID") or ""),
                        tuple(sorted(cur_feats)),
                        tuple(cur_cds),
                    )
                )
            cur_src = el
            cur_feats = []
            cur_cds = []
        elif tag == "Feature" and cur_src is not None:
            cur_feats.append(
                (
                    str(_at(el, "TypeName") or ""),
                    str(_at(el, "Text") or ""),
                    str(_at(el, "Minimum_Value") or ""),
                    str(_at(el, "Maximum_Value") or ""),
                )
            )
        elif tag == "ControlData" and cur_src is not None:
            cur_cds.append((str(_at(el, "DMXHomeValue") or ""), str(_at(el, "Priority") or "")))
    if cur_src is not None:
        rows.append(
            (
                str(_at(cur_src, "Slot1") or ""),
                str(_at(cur_src, "Name") or ""),
                str(_at(cur_src, "IsVirtualSource") or ""),
                str(_at(cur_src, "Slot2") or ""),
                str(_at(cur_src, "SlotType") or ""),
                str(_at(cur_src, "Parameter") or ""),
                str(_at(cur_src, "SubFixtureID") or ""),
                tuple(sorted(cur_feats)),
                tuple(cur_cds),
            )
        )
    return tuple(sorted(rows))


def _normalized_quat(values: list[Any]) -> tuple[float, float, float, float] | None:
    try:
        if len(values) != 4:
            return None
        parts = tuple(float(v) for v in values)
        norm = math.hypot(*parts)
        if not all(math.isfinite(v) for v in parts) or norm < 1e-12:
            return None
        return (parts[0] / norm, parts[1] / norm, parts[2] / norm, parts[3] / norm)
    except (TypeError, ValueError, OverflowError):
        return None


def _euler_quat(rx: float, ry: float, rz: float) -> tuple[float, float, float, float]:
    rot = Rotation.from_euler("ZYX", [rz, ry, rx], degrees=True)
    q = rot.as_quat()
    return (float(q[0]), float(q[1]), float(q[2]), float(q[3]))


@dataclass
class _ObjNode:
    guid: str
    name: str
    type_name: str
    parent_guid: str
    pos_x: float
    pos_y: float
    pos_z: float
    rot_x: float
    rot_y: float
    rot_z: float
    scale: tuple[float, float, float]
    quat: tuple[float, float, float, float] | None


def _world_pos(guid: str, nodes: dict[str, _ObjNode]) -> tuple[float, float, float]:
    node = nodes.get(guid)
    if node is None:
        return (0.0, 0.0, 0.0)
    pt = (node.pos_x, node.pos_y, node.pos_z)
    parent, seen = node.parent_guid, {guid}
    while parent and parent != ZERO_GUID and parent in nodes and parent not in seen:
        seen.add(parent)
        pnode = nodes[parent]
        scaled = (pt[0] * pnode.scale[0], pt[1] * pnode.scale[1], pt[2] * pnode.scale[2])
        q = pnode.quat or _euler_quat(pnode.rot_x, pnode.rot_y, pnode.rot_z)
        rotated = Rotation.from_quat(q).apply(scaled)
        pt = (float(rotated[0] + pnode.pos_x), float(rotated[1] + pnode.pos_y), float(rotated[2] + pnode.pos_z))
        parent = pnode.parent_guid
    return pt


def _world_quat(guid: str, nodes: dict[str, _ObjNode]) -> tuple[float, float, float, float] | None:
    node = nodes.get(guid)
    if node is None:
        return None
    rot = Rotation.from_quat(node.quat or _euler_quat(node.rot_x, node.rot_y, node.rot_z))
    parent, seen = node.parent_guid, {guid}
    while parent and parent != ZERO_GUID:
        if parent in seen or parent not in nodes:
            return None
        seen.add(parent)
        pnode = nodes[parent]
        prot = Rotation.from_quat(pnode.quat or _euler_quat(pnode.rot_x, pnode.rot_y, pnode.rot_z))
        rot = prot * rot
        parent = pnode.parent_guid
    q = rot.as_quat()
    return (float(q[0]), float(q[1]), float(q[2]), float(q[3]))


def _parse_splines(spline_els: list[ET.Element]) -> tuple[SplineSpec, ...]:
    out: list[SplineSpec] = []
    for idx, el in enumerate(spline_els):
        tn = _at(el, "TypeName") or ""
        name = _at(el, "Name") or "Spline"
        guid = _at(el, "GUID") or f"depence_spline_{idx}"
        if tn == "TSpline3D":
            ox, oy, oz = _f(_at(el, "PosX")), _f(_at(el, "PosY")), _f(_at(el, "PosZ"))
            ry = math.radians(_f(_at(el, "RotY"), 0.0))
            cos_r, sin_r = math.cos(ry), math.sin(ry)
            pts: list[tuple[float, float, float]] = []
            for child in el:
                if _ln(child.tag) != "Points":
                    continue
                for pt_el in child:
                    lx, ly, lz = _f(_at(pt_el, "X")), _f(_at(pt_el, "Y")), _f(_at(pt_el, "Z"))
                    wx = ox + lx * cos_r + lz * sin_r
                    wz = oz - lx * sin_r + lz * cos_r
                    pts.append((wx, oy + ly, wz))
            if len(pts) >= 2:
                mode = "linear" if (_at(el, "SplineMode") or "1") == "0" else "cubic"
                if (_at(el, "InvertDirection") or "").lower() == "true":
                    pts.reverse()
                flip_z = (
                    abs((_f(_at(el, "RotX"), 0.0) % 360.0) - 180.0) < 1e-6
                    and abs(_f(_at(el, "RotY"), 0.0)) < 1e-6
                    and abs(_f(_at(el, "RotZ"), 0.0)) < 1e-6
                )
                extra: dict[str, Any] = {"mode": mode}
                if flip_z:
                    extra["flip_z"] = True
                out.append(SplineSpec(id=guid, name=name, points=tuple(pts), closed=False, extra=extra))
        elif tn == "TStarSpline":
            cnt = max(2, _i(_at(el, "PointCount"), 5))
            ri = max(0.0, _f(_at(el, "InnerRadius"), 0.0))
            ro = max(ri, _f(_at(el, "OuterRadius"), 0.0))
            twist = _f(_at(el, "Twist"), 0.0) / 100.0
            axis = _i(_at(el, "Axis"), 1)
            ox, oy, oz = _f(_at(el, "PosX")), _f(_at(el, "PosY")), _f(_at(el, "PosZ"))
            star_pts: list[tuple[float, float, float]] = []
            for k in range(2 * cnt):
                ang = math.pi * k / cnt
                if k % 2 == 0:
                    x, z = math.sin(ang) * ro, math.cos(ang) * ro
                else:
                    x, z = math.sin(ang + twist) * ri, math.cos(ang + twist) * ri
                if axis == 0:
                    x, z = 0.0, x
                elif axis == 2:
                    z = 0.0
                star_pts.append((ox + x, oy, oz + z))
            star_pts.append(star_pts[0])
            out.append(SplineSpec(id=guid, name=name, points=tuple(star_pts), closed=True, extra={"star": True}))
        elif tn == "TCircleSpline":
            rad = max(0.0, _f(_at(el, "Radius"), 0.0))
            rad_y = max(0.0, _f(_at(el, "RadiusY"), rad))
            min_a = _f(_at(el, "MinAngle"), 0.0)
            max_a = _f(_at(el, "MaxAngle"), 360.0)
            npts = max(2, _i(_at(el, "NumPoints"), 60))
            axis = _i(_at(el, "Axis"), 1)
            ox, oy, oz = _f(_at(el, "PosX")), _f(_at(el, "PosY")), _f(_at(el, "PosZ"))
            n_arc = npts - 1
            circ_pts: list[tuple[float, float, float]] = []
            for k in range(n_arc):
                ang = math.radians(min_a + k * (max_a - min_a) / max(1, n_arc - 1))
                x, z = math.sin(ang) * rad, math.cos(ang) * rad_y
                if axis == 0:
                    x, z = 0.0, x
                elif axis == 2:
                    z = 0.0
                circ_pts.append((ox + x, oy, oz + z))
            closed = (max_a - min_a) >= 359.999
            if closed and circ_pts:
                circ_pts.append(circ_pts[0])
            if len(circ_pts) >= 2:
                mode = "linear" if (_at(el, "SplineMode") or "0") == "0" else "cubic"
                out.append(
                    SplineSpec(
                        id=guid,
                        name=name,
                        points=tuple(circ_pts),
                        closed=closed,
                        extra={"star": True, "mode": mode},
                    )
                )
    return tuple(out)


def _argb_to_hex(argb: int) -> str:
    v = argb & 0xFFFFFFFF
    return f"#{(v >> 16) & 0xFF:02X}{(v >> 8) & 0xFF:02X}{v & 0xFF:02X}"


def _parse_sequence_program(xml_bytes: bytes) -> TimelineProgram | None:
    try:
        root = parse_xml_bytes_safe(xml_bytes)
    except (ET.ParseError, ValueError):
        return None
    if _ln(root.tag) != "Depence2_Sequence":
        return None
    prog_id = root.get("GUID") or str(uuid.uuid4())
    prog_name = (root.get("Name") or "Sequence").strip() or "Sequence"

    tracks_by_guid: dict[str, Track] = {}
    clips_by_track: dict[str, list[Clip]] = defaultdict(list)

    tracks_el = next((c for c in root if _ln(c.tag) == "Tracks"), None)
    if tracks_el is not None:
        for t in tracks_el:
            g = t.get("GUID") or str(uuid.uuid4())
            color_int = _i(t.get("TrackColor"), 0)
            trk = Track(
                id=g,
                name=(t.get("Name") or t.get("Text") or "Track").strip() or "Track",
                kind=TrackKind.DMX,
                color=_argb_to_hex(color_int) if color_int else "#4A90D9",
                height=max(24, _i(t.get("Height"), 60)),
                muted=_b(t.get("Muted")),
                solo=_b(t.get("Solo")),
            )
            tracks_by_guid[g] = trk

    blocks_el = next((c for c in root if _ln(c.tag) == "Blocks"), None)
    if blocks_el is not None:
        for b in blocks_el:
            parent = b.get("ParentTrack", "")
            if parent not in tracks_by_guid:
                continue
            label = str(b.get("Name") or b.get("Text") or b.get("TypeName") or "").replace("V3D.TBlock_", "").strip()
            clips_by_track[parent].append(
                Clip(
                    id=b.get("GUID") or str(uuid.uuid4()),
                    track_id=parent,
                    timing=ClipTiming(
                        start_time=max(0.0, _f(b.get("StartTime"), 0.0)),
                        duration=max(0.0, _f(b.get("LengthTime"), 0.0)),
                    ),
                    fade=ClipFadeConfig(
                        fade_in=max(0.0, _f(b.get("FadeTime_In"), 0.0)),
                        fade_out=max(0.0, _f(b.get("FadeTime_Out"), 0.0)),
                    ),
                    metadata=ClipMetadata(label=label),
                )
            )

    final_tracks = tuple(
        Track(
            id=trk.id,
            name=trk.name,
            kind=trk.kind,
            color=trk.color,
            height=trk.height,
            muted=trk.muted,
            solo=trk.solo,
            clips=tuple(sorted(clips_by_track.get(trk.id, ()), key=lambda c: c.start_time)),
        )
        for trk in tracks_by_guid.values()
    )
    if not final_tracks:
        return None
    return TimelineProgram(id=prog_id, name=prog_name, tracks=final_tracks)


# =============================================================================
# SN3DGEOMETRY / resource.depack -> GLB v2 Extraction
# =============================================================================


def read_sn3dgeometry_meshes(
    stream: io.BufferedReader | io.BytesIO | Any,
    wanted: Iterable[str] | None = None,
) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """Parse DEPENCE `Content/Geometry.dat` (`SN3DGEOMETRY`) into `{HASH: (pos_cm, norm, uv, idx)}`."""
    wanted_set = {str(h).upper() for h in wanted if h} if wanted is not None else None
    header = stream.read(25)
    if len(header) < 25 or header[:12] != b"SN3DGEOMETRY":
        raise ValueError("Invalid SN3DGEOMETRY header")
    count = struct.unpack_from("<I", header, 13)[0]
    found: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
    for _ in range(count):
        block = stream.read(45)
        if len(block) < 45:
            raise ValueError("Geometry.dat: truncated block header")
        key = block[1:41].decode("ascii", "replace").upper()
        size = struct.unpack_from("<I", block, 41)[0]
        if block[0] == 0 and size >= 9 and (wanted_set is None or key in wanted_set):
            body = stream.read(size)
            if len(body) < size:
                raise ValueError("Geometry.dat: truncated T3D block")
            vertices, indices = struct.unpack_from("<II", body, 1)
            if 9 + vertices * 32 + indices * 4 == size and vertices > 0 and indices >= 3:
                raw = np.frombuffer(body, dtype=np.float32, count=vertices * 8, offset=9).reshape(vertices, 8)
                idx = np.frombuffer(body, dtype=np.uint32, count=indices, offset=9 + vertices * 32)
                usable = (len(idx) // 3) * 3
                if usable >= 3 and int(idx[:usable].max(initial=0)) < vertices:
                    found[key] = (
                        raw[:, 0:3].astype(np.float32, copy=True),
                        raw[:, 3:6].astype(np.float32, copy=True),
                        raw[:, 6:8].astype(np.float32, copy=True),
                        idx[:usable].astype(np.uint32, copy=True),
                    )
        else:
            stream.read(size)
    return found


def read_resource_depack_entry(depack_bytes: bytes, key_hash: str) -> bytes | None:
    """Lookup a binary resource (texture/asset) by 40-char hash inside `resource.depack` (ZIP or packed)."""
    target = key_hash.strip().upper()
    if not depack_bytes or not target:
        return None
    if depack_bytes[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(depack_bytes)) as zf:
                for name in zf.namelist():
                    if target in name.upper():
                        return zf.read(name)
        except (zipfile.BadZipFile, OSError, KeyError):
            return None
    return None


def _pad4(data: bytes, pad: bytes = b"\x00") -> bytes:
    rem = len(data) % 4
    return data if rem == 0 else data + pad * (4 - rem)


def build_glb_v2_bytes(
    model_name: str,
    mesh_tuple: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray],
    *,
    base_color_srgb: tuple[float, float, float] = (0.72, 0.74, 0.78),
    metallic: float = 0.0,
    roughness: float = 0.65,
    scale_to_meters: float = _CM_TO_M,
) -> bytes:
    """Pack a single `(pos_cm, norm, uv, indices)` mesh into valid glTF 2.0 binary `.glb` bytes."""
    pos, norm, uv, idx = mesh_tuple
    pos_m = np.ascontiguousarray(pos * scale_to_meters, dtype="<f4")
    norm_arr = np.ascontiguousarray(norm, dtype="<f4")
    uv_arr = np.ascontiguousarray(uv, dtype="<f4")
    idx_arr = np.ascontiguousarray(idx, dtype="<u4")

    p_min = [float(v) for v in pos_m.min(axis=0)]
    p_max = [float(v) for v in pos_m.max(axis=0)]

    chunks: list[bytes] = []
    buffer_views: list[dict[str, Any]] = []
    offset = 0

    def _add_view(raw: bytes, target: int) -> int:
        nonlocal offset
        padded = _pad4(raw, b"\x00")
        bv_idx = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(raw), "target": target})
        chunks.append(padded)
        offset += len(padded)
        return bv_idx

    pos_bv = _add_view(pos_m.tobytes(), 34962)
    norm_bv = _add_view(norm_arr.tobytes(), 34962)
    uv_bv = _add_view(uv_arr.tobytes(), 34962)
    idx_bv = _add_view(idx_arr.tobytes(), 34963)

    accessors = [
        {
            "bufferView": pos_bv,
            "byteOffset": 0,
            "componentType": 5126,
            "count": len(pos_m),
            "type": "VEC3",
            "min": p_min,
            "max": p_max,
        },
        {"bufferView": norm_bv, "byteOffset": 0, "componentType": 5126, "count": len(norm_arr), "type": "VEC3"},
        {"bufferView": uv_bv, "byteOffset": 0, "componentType": 5126, "count": len(uv_arr), "type": "VEC2"},
        {"bufferView": idx_bv, "byteOffset": 0, "componentType": 5125, "count": len(idx_arr), "type": "SCALAR"},
    ]

    gltf = {
        "asset": {"version": "2.0", "generator": "Wubaiji DepenceCodec 3.0"},
        "scene": 0,
        "scenes": [{"name": model_name, "nodes": [0]}],
        "nodes": [{"name": model_name, "mesh": 0}],
        "meshes": [
            {
                "name": model_name,
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                        "indices": 3,
                        "material": 0,
                        "mode": 4,
                    }
                ],
            }
        ],
        "materials": [
            {
                "name": f"{model_name}_mat",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [base_color_srgb[0], base_color_srgb[1], base_color_srgb[2], 1.0],
                    "metallicFactor": metallic,
                    "roughnessFactor": roughness,
                },
            }
        ],
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": offset}],
    }
    json_bytes = _pad4(json.dumps(gltf, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), b" ")
    total_len = 12 + 8 + len(json_bytes) + 8 + offset
    return b"".join(
        (
            struct.pack("<III", 0x46546C67, 2, total_len),
            struct.pack("<II", len(json_bytes), 0x4E4F534A),
            json_bytes,
            struct.pack("<II", offset, 0x004E4942),
            *chunks,
        )
    )


class DepenceCodec:
    """Headless `.depence` archive `IFormatCodec`."""

    _DESCRIPTOR: Final[CodecDescriptor] = CodecDescriptor(
        codec_id="depence",
        display_name="Syncronorm DEPENCE R4 (.depence)",
        extensions=(".depence",),
        can_import=True,
        can_export=False,
        media_type="application/vnd.syncronorm.depence+zip",
    )

    @property
    def descriptor(self) -> CodecDescriptor:
        return self._DESCRIPTOR

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool:
        if filename.casefold().endswith(".depence"):
            return header_bytes[:4] == b"PK\x03\x04" or len(header_bytes) == 0
        return header_bytes[:4] == b"PK\x03\x04" and b"project.xml" in header_bytes

    @staticmethod
    def _scan_project_xml(
        root: ET.Element,
    ) -> tuple[
        dict[str, list[DepenceChannelDef]],
        dict[str, ET.Element],
        dict[str, _ObjNode],
        list[ET.Element],
        list[ET.Element],
        list[ET.Element],
        list[ET.Element],
        set[str],
    ]:
        mode_counts: dict[str, dict[tuple[Any, ...], list[Any]]] = {}
        objs_by_guid: dict[str, ET.Element] = {}
        nodes: dict[str, _ObjNode] = {}
        fixtures_all: list[ET.Element] = []
        patches: list[ET.Element] = []
        group_els: list[ET.Element] = []
        spline_els: list[ET.Element] = []
        mesh_hashes: set[str] = set()

        for el in root.iter():
            tag = _ln(el.tag)
            if tag == "Mode":
                DepenceCodec._collect_mode_count(el, mode_counts)
            elif tag == "Object":
                DepenceCodec._collect_object_element(el, objs_by_guid, nodes, fixtures_all, spline_els, mesh_hashes)
            elif tag == "Patch":
                patches.append(el)
            elif tag == "Group":
                group_els.append(el)

        global_modes: dict[str, list[DepenceChannelDef]] = {
            mg: parse_depence_mode(max(vers.values(), key=lambda v: v[0])[1]) for mg, vers in mode_counts.items()
        }
        return global_modes, objs_by_guid, nodes, fixtures_all, patches, group_els, spline_els, mesh_hashes

    @staticmethod
    def _collect_mode_count(
        el: ET.Element,
        mode_counts: dict[str, dict[tuple[Any, ...], list[Any]]],
    ) -> None:
        mg = _at(el, "GUID") or ""
        if not mg:
            return
        fp = tuple(
            sorted(
                (_at(src, "Slot1"), _at(src, "Name"), _at(src, "IsVirtualSource"))
                for s in el
                if _ln(s.tag) == "Sources"
                for src in s
            )
        )
        bucket = mode_counts.setdefault(mg, {})
        if fp not in bucket:
            bucket[fp] = [1, el]
        else:
            bucket[fp][0] += 1

    @staticmethod
    def _collect_object_element(
        el: ET.Element,
        objs_by_guid: dict[str, ET.Element],
        nodes: dict[str, _ObjNode],
        fixtures_all: list[ET.Element],
        spline_els: list[ET.Element],
        mesh_hashes: set[str],
    ) -> None:
        tn = _at(el, "TypeName") or ""
        guid = _at(el, "GUID") or ""
        if tn == "TFixture":
            fixtures_all.append(el)
            if guid:
                objs_by_guid[guid] = el
        if tn in _SPLINE_TYPES:
            spline_els.append(el)
        if tn == "T3DModel":
            mh = (_at(el, "MeshHashCode") or "").strip().upper()
            if mh:
                mesh_hashes.add(mh)
        if not guid:
            return
        quat = next(
            (_normalized_quat([_at(c, k) for k in ("qX", "qY", "qZ", "qW")]) for c in el if _ln(c.tag) == "Quaternion"),
            None,
        )
        nodes[guid] = _ObjNode(
            guid=guid,
            name=_at(el, "Name") or "?",
            type_name=tn,
            parent_guid=_at(el, "ParentObjectGUID") or ZERO_GUID,
            pos_x=_f(_at(el, "PosX")),
            pos_y=_f(_at(el, "PosY")),
            pos_z=_f(_at(el, "PosZ")),
            rot_x=_f(_at(el, "RotX")),
            rot_y=_f(_at(el, "RotY")),
            rot_z=_f(_at(el, "RotZ")),
            scale=(_f(_at(el, "ScaleX"), 1.0), _f(_at(el, "ScaleY"), 1.0), _f(_at(el, "ScaleZ"), 1.0)),
            quat=quat,
        )

    @staticmethod
    def _build_motor_ranges(
        root: ET.Element,
        fixtures_all: list[ET.Element],
    ) -> dict[str, dict[str, tuple[float, float]]]:
        by_parent: dict[str, list[ET.Element]] = defaultdict(list)
        for el in root.iter():
            if _ln(el.tag) == "Object":
                p = _at(el, "ParentObjectGUID") or ""
                if p:
                    by_parent[p].append(el)

        motor_ranges_by_fg: dict[str, dict[str, tuple[float, float]]] = {}
        for fx_el in fixtures_all:
            fg = _at(fx_el, "GUID") or ""
            if not fg:
                continue
            chain = DepenceCodec._collect_fixture_motor_chain(fg, by_parent)
            if not chain:
                continue
            for m_el in fx_el.iter():
                if _ln(m_el.tag) != "Mode":
                    continue
                src_rng = DepenceCodec._match_mode_motor_sources(m_el, chain)
                if src_rng:
                    motor_ranges_by_fg[fg] = src_rng
        return motor_ranges_by_fg

    @staticmethod
    def _collect_fixture_motor_chain(
        fg: str,
        by_parent: Mapping[str, list[ET.Element]],
    ) -> dict[str, tuple[float, float]]:
        chain: dict[str, tuple[float, float]] = {}
        seen: set[str] = set()
        stack = [fg]
        while stack:
            cur_g = stack.pop()
            for child in by_parent.get(cur_g, ()):
                cg = _at(child, "GUID") or ""
                if not cg or cg in seen:
                    continue
                seen.add(cg)
                if _at(child, "TypeName") in _MOTOR_TYPES:
                    so = _at(child, "SpecifiedObjectGUID") or ""
                    mn = _f(_at(child, "MinAngle"), 0.0)
                    mx = _f(_at(child, "MaxAngle"), 0.0)
                    if so and mn < mx:
                        chain.setdefault(so, (mn, mx))
                stack.append(cg)
        return chain

    @staticmethod
    def _match_mode_motor_sources(
        m_el: ET.Element,
        chain: Mapping[str, tuple[float, float]],
    ) -> dict[str, tuple[float, float]]:
        src_rng: dict[str, tuple[float, float]] = {}
        for src in m_el.iter():
            if _ln(src.tag) != "Source":
                continue
            links = [
                fe.attrib["LinkedGUID"] for fe in src.iter() if _ln(fe.tag) == "Object" and "LinkedGUID" in fe.attrib
            ]
            if len(links) == 1 and links[0] in chain:
                src_rng[_at(src, "Name") or ""] = chain[links[0]]
        return src_rng

    @staticmethod
    def _build_fixture_profile(
        *,
        raw_name: str,
        fg: str,
        mg: str,
        chans: list[DepenceChannelDef],
        phys: list[DepenceChannelDef],
        motor_ranges_by_fg: Mapping[str, dict[str, tuple[float, float]]],
        profile_index: int,
    ) -> FixtureProfile:
        fn_names: dict[str, str] = {}
        fn_defaults: dict[str, int] = {}
        ch_modes: dict[str, tuple[ChannelModeRange, ...]] = {}
        for c in phys:
            if c.channel_type.startswith("function_") or "#" in c.channel_type:
                fn_names[c.channel_type] = c.source_name
            if c.default_value or c.channel_type in ABSOLUTE_HOME_MOTOR_CHANNELS:
                fn_defaults[c.channel_type] = c.default_value
            if c.modes:
                ch_modes[c.channel_type] = tuple(
                    ChannelModeRange(name=m["name"], dmx_min=m["dmx_min"], dmx_max=m["dmx_max"]) for m in c.modes
                )
        src_to_ct = {c.source_name: c.channel_type for c in chans if c.channel_type}
        fg_ranges = motor_ranges_by_fg.get(fg) or motor_ranges_by_fg.get(mg) or {}
        m_ranges = {src_to_ct[s]: r for s, r in fg_ranges.items() if s in src_to_ct}
        return FixtureProfile(
            id=str(uuid.uuid5(uuid.NAMESPACE_OID, f"depence:{raw_name}:{mg}:{profile_index}")),
            name=raw_name,
            channel_count=len(phys),
            channels=tuple(c.channel_type for c in phys),
            function_channel_names=fn_names,
            function_channel_defaults=fn_defaults,
            channel_modes=ch_modes,
            motor_ranges=m_ranges,
            device_library_id=mg,
            family="depence",
        )

    @staticmethod
    def _resolve_patched_fixtures(
        patches: list[ET.Element],
        objs_by_guid: Mapping[str, ET.Element],
        nodes: dict[str, _ObjNode],
        global_modes: Mapping[str, list[DepenceChannelDef]],
        motor_ranges_by_fg: Mapping[str, dict[str, tuple[float, float]]],
    ) -> tuple[dict[tuple[Any, ...], FixtureProfile], list[FixtureInstance], dict[str, str]]:
        local_mode_cache: dict[tuple[str, tuple[Any, ...]], list[DepenceChannelDef]] = {}

        def _resolve_mode(obj: ET.Element | None, mg: str) -> list[DepenceChannelDef]:
            if obj is not None:
                for m_el in obj.iter():
                    if _ln(m_el.tag) != "Mode" or (_at(m_el, "GUID") or "") != mg:
                        continue
                    fp = _mode_content_fingerprint(m_el)
                    key = (mg, fp)
                    hit = local_mode_cache.get(key)
                    if hit is None:
                        hit = parse_depence_mode(m_el)
                        local_mode_cache[key] = hit
                    return hit
            return global_modes.get(mg, [])

        patch_names = {_at(p, "PatchName") or "" for p in patches}
        use_all_patches = "Default Patch" not in patch_names
        seen_fx: set[str] = set()
        profile_by_sig: dict[tuple[Any, ...], FixtureProfile] = {}
        fixtures_out: list[FixtureInstance] = []
        guid_to_fixture_id: dict[str, str] = {}

        for patch in patches:
            if not use_all_patches and (_at(patch, "PatchName") or "") not in ("Default Patch", ""):
                continue
            items_el = next((c for c in patch if _ln(c.tag) == "Items"), None)
            if items_el is None:
                continue
            for x in items_el:
                if _at(x, "IsPatched") not in ("True", "true", "1"):
                    continue
                fg = _at(x, "FixtureGUID") or ""
                mg = _at(x, "ModeGUID") or ""
                obj = objs_by_guid.get(fg)
                chans = _resolve_mode(obj, mg)
                if obj is None or not chans or fg in seen_fx:
                    continue
                seen_fx.add(fg)
                phys = [c for c in chans if not c.is_virtual]
                min_slot = min((c.slot1 for c in phys if c.slot1 > 0), default=1)
                universe = max(1, _i(_at(x, "dmxLine"), 0) + 1)
                start_ch = max(1, _i(_at(x, "dmxChan"), 1)) + min_slot - 1
                raw_name = (_at(obj, "Name") or f"Fixture {len(fixtures_out) + 1}").strip()

                sig = (raw_name, tuple((c.channel_type, c.feature, c.is_virtual) for c in chans))
                profile = profile_by_sig.get(sig)
                if profile is None:
                    profile = DepenceCodec._build_fixture_profile(
                        raw_name=raw_name,
                        fg=fg,
                        mg=mg,
                        chans=chans,
                        phys=phys,
                        motor_ranges_by_fg=motor_ranges_by_fg,
                        profile_index=len(profile_by_sig),
                    )
                    profile_by_sig[sig] = profile

                wx, wy, wz = _world_pos(fg, nodes)
                wquat = _world_quat(fg, nodes)
                fixtures_out.append(
                    FixtureInstance(
                        id=fg,
                        def_id=profile.id,
                        name=f"{raw_name} {len(fixtures_out) + 1}",
                        universe=universe,
                        start_channel=start_ch,
                        pos_x=_f(_at(obj, "PosX")),
                        pos_y=_f(_at(obj, "PosZ")),
                        pos_z=wy,
                        world_x=wx,
                        world_z=wz,
                        rot_x=_f(_at(obj, "RotX")),
                        rot_y=_f(_at(obj, "RotY")),
                        rot_z=_f(_at(obj, "RotZ")),
                        installation_quaternion=wquat,
                    )
                )
                guid_to_fixture_id[fg] = fg
        return profile_by_sig, fixtures_out, guid_to_fixture_id

    @staticmethod
    def _build_selection_groups(
        group_els: list[ET.Element],
        guid_to_fixture_id: Mapping[str, str],
    ) -> list[FixtureGroup]:
        unnamed_idx = 0
        merged_groups: dict[tuple[str, str], list[str]] = {}
        group_order: list[tuple[str, str, str]] = []
        for g_el in group_els:
            if (_at(g_el, "TypeName") or "") != "V3D.TSelectionGroup":
                continue
            g_guid = _at(g_el, "GUID") or str(uuid.uuid4())
            folder_guid = _at(g_el, "ParentGUID") or ZERO_GUID
            g_name = (_at(g_el, "Name") or "").strip()
            if not g_name or g_name == "?":
                unnamed_idx += 1
                g_name = f"未命名组 {unnamed_idx}"
            items_list: list[tuple[int, str]] = []
            for child in g_el:
                if _ln(child.tag) != "ITEMS":
                    continue
                for it in child:
                    fguid = _at(it, "FixtureGUID")
                    if fguid and fguid in guid_to_fixture_id:
                        items_list.append((_i(_at(it, "SelectionIndex")), guid_to_fixture_id[fguid]))
            items_list.sort(key=lambda pair: pair[0])
            key = (folder_guid, g_name)
            if key not in merged_groups:
                merged_groups[key] = []
                group_order.append((folder_guid, g_name, g_guid))
            existing_set = set(merged_groups[key])
            for _sidx, fid in items_list:
                if fid not in existing_set:
                    merged_groups[key].append(fid)
                    existing_set.add(fid)

        return [
            FixtureGroup(
                id=g_guid,
                name=g_name,
                fixture_ids=tuple(merged_groups[(folder_guid, g_name)]),
                base_order_fixture_ids=tuple(merged_groups[(folder_guid, g_name)]),
            )
            for folder_guid, g_name, g_guid in group_order
        ]

    @staticmethod
    def _decode_archive_assets(
        *,
        source: bytes,
        keys: Any,
        show_names: list[str],
        has_geom: bool,
        mesh_hashes: set[str],
        depack_entry: str | None,
        opts: Mapping[str, Any],
        warnings: list[str],
    ) -> tuple[list[TimelineProgram], dict[str, bytes]]:
        programs_out: list[TimelineProgram] = []
        for s_name in show_names:
            try:
                s_bytes = read_zip_entry_bytes(source, s_name, keys=keys)
                prog = _parse_sequence_program(s_bytes)
                if prog is not None:
                    programs_out.append(prog)
            except (ValueError, zipfile.BadZipFile, OSError) as exc:
                warnings.append(f"Skipped sequence {s_name}: {exc}")

        glb_models: dict[str, bytes] = {}
        if has_geom and opts.get("extract_glb", True):
            try:
                geom_bytes = read_zip_entry_bytes(source, "Content/Geometry.dat", keys=keys)
                meshes = read_sn3dgeometry_meshes(io.BytesIO(geom_bytes), mesh_hashes or None)
                for mh, mesh_tuple in meshes.items():
                    glb_models[mh] = build_glb_v2_bytes(f"depence_{mh[:8]}", mesh_tuple)
            except (ValueError, zipfile.BadZipFile, OSError) as exc:
                warnings.append(f"Geometry.dat extraction skipped: {exc}")

        if depack_entry is not None and opts.get("inspect_depack", False):
            try:
                depack_bytes = read_zip_entry_bytes(source, depack_entry, keys=keys)
                _ = read_resource_depack_entry(depack_bytes, "")
            except (ValueError, zipfile.BadZipFile, OSError) as exc:
                warnings.append(f"resource.depack read warning: {exc}")
        return programs_out, glb_models

    def decode(
        self,
        source: bytes,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        opts = dict(options or {})
        keys = resolve_zipcrypto_keys(
            keys=opts.get("keys") or opts.get("zip_keys"),
            password=opts.get("password"),
            env_var=ENV_DEPENCE_ZIPCRYPTO_KEYS,
        )
        warnings: list[str] = []

        with zipfile.ZipFile(io.BytesIO(source)) as archive:
            names = archive.namelist()
            if "project.xml" not in names:
                raise ValueError(".depence archive missing project.xml")
            show_names = sorted(n for n in names if n.endswith(".show"))
            has_geom = "Content/Geometry.dat" in names
            depack_entry = next((n for n in names if n.lower().endswith("resource.depack")), None)

        xml_bytes = read_zip_entry_bytes(source, "project.xml", keys=keys, max_bytes=MAX_DEPENCE_XML_BYTES)
        root = parse_xml_bytes_safe(xml_bytes, max_bytes=MAX_DEPENCE_XML_BYTES)

        global_modes, objs_by_guid, nodes, fixtures_all, patches, group_els, spline_els, mesh_hashes = (
            self._scan_project_xml(root)
        )
        motor_ranges_by_fg = self._build_motor_ranges(root, fixtures_all)
        profile_by_sig, fixtures_out, guid_to_fixture_id = self._resolve_patched_fixtures(
            patches, objs_by_guid, nodes, global_modes, motor_ranges_by_fg
        )
        groups_out = self._build_selection_groups(group_els, guid_to_fixture_id)
        splines_out = _parse_splines(spline_els)
        programs_out, glb_models = self._decode_archive_assets(
            source=source,
            keys=keys,
            show_names=show_names,
            has_geom=has_geom,
            mesh_hashes=mesh_hashes,
            depack_entry=depack_entry,
            opts=opts,
            warnings=warnings,
        )

        active_tracks = programs_out[0].tracks if programs_out else ()
        doc = ProjectDocument(
            metadata=ProjectMetadata(
                name=str(opts.get("project_name", "DEPENCE Import")),
                current_program_id=programs_out[0].id if programs_out else "",
            ),
            fixture_profiles=tuple(profile_by_sig.values()),
            fixtures=tuple(fixtures_out),
            fixture_groups=tuple(groups_out),
            splines=splines_out,
            tracks=active_tracks,
            programs=tuple(programs_out),
        )
        return CodecImportResult(
            document=doc,
            warnings=tuple(warnings),
            imported_fixtures=len(fixtures_out),
            imported_tracks=sum(len(p.tracks) for p in programs_out),
            metadata={
                "fixture_profile_count": len(profile_by_sig),
                "selection_group_count": len(groups_out),
                "spline_count": len(splines_out),
                "glb_models": glb_models,
            },
        )

    def encode(
        self,
        document: ProjectDocument,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        _ = (document, options)
        raise NotImplementedError("DepenceCodec is import-only; export to .dmxt or .mvr instead.")


__all__ = [
    "ENV_DEPENCE_ZIPCRYPTO_KEYS",
    "ENV_DFIX_ZIPCRYPTO_KEYS",
    "MAX_DEPENCE_XML_BYTES",
    "MAX_ZIP_MEMBER_BYTES",
    "DepenceChannelDef",
    "DepenceCodec",
    "ZipCryptoStream",
    "build_glb_v2_bytes",
    "parse_depence_mode",
    "parse_xml_bytes_safe",
    "read_resource_depack_entry",
    "read_sn3dgeometry_meshes",
    "read_zip_entry_bytes",
    "resolve_env_zipcrypto_keys",
    "resolve_zipcrypto_keys",
]
