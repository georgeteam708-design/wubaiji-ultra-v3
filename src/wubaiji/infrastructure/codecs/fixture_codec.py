"""Headless fixture package codecs: DEPENCE `.dfix`, DEPENCE Patch `.csv`, and Open Fixture Library (`.ofl`).

Zero Qt imports, zero UI dialogs. All three codecs implement `IFormatCodec`.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import statistics
import struct
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from wubaiji.domain.fixtures import ChannelModeRange, FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.infrastructure.codecs.depence_codec import (
    ENV_DFIX_ZIPCRYPTO_KEYS,
    ZipCryptoStream,
    parse_depence_mode,
    parse_xml_bytes_safe,
    read_zip_entry_bytes,
    resolve_zipcrypto_keys,
)
from wubaiji.ports.registries import CodecDescriptor, CodecExportResult, CodecImportResult

# ──────────────────────────────────────────────────────────────────────────────
#  Shared ZipCrypto writer helper (for .dfix export roundtrip)
# ──────────────────────────────────────────────────────────────────────────────


def build_zipcrypto_archive(
    entries: Mapping[str, bytes],
    *,
    keys: tuple[int, int, int] | None = None,
    password: bytes | str | None = None,
    compress: bool = True,
) -> bytes:
    """Create a PKWARE ZipCrypto-encrypted ZIP archive using caller-supplied credentials."""
    resolved_keys = resolve_zipcrypto_keys(keys=keys, password=password)
    if resolved_keys is None:
        raise ValueError("build_zipcrypto_archive requires explicit `keys` or `password`.")
    local_parts: list[bytes] = []
    central_parts: list[bytes] = []
    offset = 0

    for filename, raw in entries.items():
        name_bytes = filename.encode("utf-8")
        crc = zlib.crc32(raw) & 0xFFFFFFFF
        uncompressed_size = len(raw)

        if compress:
            comp = zlib.compressobj(level=6, wbits=-15)
            body = comp.compress(raw) + comp.flush()
            compress_type = 8
        else:
            body = raw
            compress_type = 0

        # PKWARE 12-byte encryption header ending with MSB of CRC32
        header_plain = b"\x00" * 11 + bytes([(crc >> 24) & 0xFF])
        stream = ZipCryptoStream.from_keys(*resolved_keys)
        encrypted_payload = stream.encrypt(header_plain + body)
        compressed_size = len(encrypted_payload)

        flag_bits = 0x1 | 0x800  # encrypted + UTF-8 filename
        local_hdr = struct.pack(
            "<IHHHHHIIIHH",
            0x04034B50,
            20,
            flag_bits,
            compress_type,
            0,
            0x5421,
            crc,
            compressed_size,
            uncompressed_size,
            len(name_bytes),
            0,
        )
        local_parts.append(local_hdr + name_bytes + encrypted_payload)

        central_hdr = struct.pack(
            "<IHHHHHHIIIHHHHHII",
            0x02014B50,
            20,
            20,
            flag_bits,
            compress_type,
            0,
            0x5421,
            crc,
            compressed_size,
            uncompressed_size,
            len(name_bytes),
            0,
            0,
            0,
            0,
            0,
            offset,
        )
        central_parts.append(central_hdr + name_bytes)
        offset += len(local_hdr) + len(name_bytes) + compressed_size

    cd_bytes = b"".join(central_parts)
    eocd = struct.pack(
        "<IHHHHIIH",
        0x06054B50,
        0,
        0,
        len(entries),
        len(entries),
        len(cd_bytes),
        offset,
        0,
    )
    return b"".join(local_parts) + cd_bytes + eocd


# ──────────────────────────────────────────────────────────────────────────────
#  1. DEPENCE Fixture Package Codec (.dfix)
# ──────────────────────────────────────────────────────────────────────────────

_DEFAULT_DFIX_FAMILIES: Final[dict[str, str]] = {
    "moving": "moving_head",
    "wash": "par",
    "par": "par",
    "beam": "beam",
    "spot": "spot",
    "strobe": "strobe",
    "laser": "laser",
    "fountain": "fountain",
    "water": "fountain",
    "fire": "flame",
    "flame": "flame",
    "valve": "valve",
}


def _infer_family_from_channels(name: str, channels: Sequence[str]) -> str:
    lower = name.lower()
    for token, family in _DEFAULT_DFIX_FAMILIES.items():
        if token in lower:
            return family
    ch_set = set(channels)
    if "valve" in ch_set or "pump" in ch_set:
        return "fountain"
    if "motor_x" in ch_set or "motor_y" in ch_set:
        return "moving_head"
    if {"R", "G", "B"}.issubset(ch_set):
        return "rgb"
    return "generic"


def _ln(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


class DfixFixtureCodec:
    """Codec for DEPENCE `.dfix` fixture packages (`Syncronorm_PackageFile`)."""

    _DESCRIPTOR: Final[CodecDescriptor] = CodecDescriptor(
        codec_id="dfix",
        display_name="DEPENCE Fixture Package (.dfix)",
        extensions=(".dfix",),
        can_import=True,
        can_export=True,
        media_type="application/x-depence-fixture",
    )

    @property
    def descriptor(self) -> CodecDescriptor:
        return self._DESCRIPTOR

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool:
        ext_match = filename.lower().endswith(".dfix")
        stripped = header_bytes.lstrip()
        if header_bytes[:4] == b"PK\x03\x04":
            return ext_match
        if ext_match and stripped.startswith((b"{", b"[")):
            return True
        return b"Syncronorm_PackageFile" in header_bytes[:256]

    def decode(
        self,
        source: bytes,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        opts = options or {}
        stripped = source.lstrip()
        if stripped.startswith((b"{", b"[")):
            return self._decode_json_dfix(source)

        resolved_keys = resolve_zipcrypto_keys(
            keys=opts.get("keys") or opts.get("zip_keys"),
            password=opts.get("password"),
            env_var=ENV_DFIX_ZIPCRYPTO_KEYS,
        )
        try:
            raw_xml = read_zip_entry_bytes(
                source,
                "Package.xml",
                keys=resolved_keys,
                env_var=ENV_DFIX_ZIPCRYPTO_KEYS,
            )
        except (KeyError, ValueError, zipfile.BadZipFile, zlib.error) as exc:
            raise ValueError(f"Failed to read Package.xml from .dfix archive: {exc}") from exc

        root = parse_xml_bytes_safe(raw_xml)
        profiles: list[FixtureProfile] = []
        warnings: list[str] = []

        objects = [el for el in root.iter() if _ln(el.tag) == "Object" and el.attrib.get("TypeName") == "TFixture"]
        if not objects:
            objects = [el for el in root.iter() if _ln(el.tag) == "Fixture"]

        seen_ids: set[str] = set()
        for idx, obj in enumerate(objects):
            guid = str(obj.attrib.get("GUID") or f"dfix_{idx}")
            name = str(obj.attrib.get("Name") or obj.attrib.get("FixtureType") or f"DFIX Fixture {idx + 1}").strip()
            modes = [child for child in list(obj) if _ln(child.tag) == "Mode"]
            if not modes:
                modes = [el for el in obj.iter() if _ln(el.tag) == "Mode"]

            if not modes:
                profile_id = guid if guid not in seen_ids else f"{guid}_{idx}"
                seen_ids.add(profile_id)
                ch_count = max(1, int(obj.attrib.get("ChannelCount", 1) or 1))
                channels = tuple(["dimmer"] + [f"ch_{i}" for i in range(2, ch_count + 1)])
                profiles.append(
                    FixtureProfile(
                        id=profile_id,
                        name=name,
                        channel_count=len(channels),
                        channels=channels,
                        gdtf_type_id=guid,
                        device_library_id=guid,
                        family=_infer_family_from_channels(name, channels),
                    )
                )
                continue

            for m_idx, mode_el in enumerate(modes):
                mode_name = str(mode_el.attrib.get("Name") or f"Mode {m_idx + 1}").strip()
                parsed_channels = parse_depence_mode(mode_el)
                phys = [c for c in parsed_channels if not c.is_virtual]
                if not phys:
                    warnings.append(f"Fixture {name!r} mode {mode_name!r} produced zero channels; using 1ch dimmer")
                    ch_names: tuple[str, ...] = ("dimmer",)
                    func_names: dict[str, str] = {}
                    func_defaults: dict[str, int] = {}
                    modes_map: dict[str, tuple[ChannelModeRange, ...]] = {}
                else:
                    ch_names = tuple(ch.channel_type for ch in phys)
                    func_names = {
                        ch.channel_type: ch.source_name
                        for ch in phys
                        if ch.channel_type.startswith("function_") or "#" in ch.channel_type
                    }
                    func_defaults = {ch.channel_type: ch.default_value for ch in phys if ch.default_value}
                    modes_map = {
                        ch.channel_type: tuple(
                            ChannelModeRange(name=m["name"], dmx_min=m["dmx_min"], dmx_max=m["dmx_max"])
                            for m in ch.modes
                        )
                        for ch in phys
                        if ch.modes
                    }
                pid_raw = guid if len(modes) == 1 else f"{guid}:{mode_name}"
                profile_id = pid_raw if pid_raw not in seen_ids else f"{pid_raw}_{m_idx}"
                seen_ids.add(profile_id)
                disp_name = name if len(modes) == 1 else f"{name} ({mode_name})"
                profiles.append(
                    FixtureProfile(
                        id=profile_id,
                        name=disp_name,
                        channel_count=len(ch_names),
                        channels=ch_names,
                        function_channel_names=func_names,
                        function_channel_defaults=func_defaults,
                        channel_modes=modes_map,
                        gdtf_type_id=guid,
                        device_library_id=guid,
                        family=_infer_family_from_channels(name, ch_names),
                    )
                )

        if not profiles:
            raise ValueError("No fixture definitions found inside .dfix package")

        doc = ProjectDocument(
            metadata=ProjectMetadata(name=profiles[0].name),
            fixture_profiles=tuple(profiles),
        )
        return CodecImportResult(
            document=doc,
            warnings=tuple(warnings),
            metadata={
                "diagnostics": [f"Imported {len(profiles)} fixture profile(s) from .dfix"],
                "format": "dfix",
                "package_root": _ln(root.tag),
                "profile_count": len(profiles),
            },
        )

    def _decode_json_dfix(self, source: bytes) -> CodecImportResult:
        payload = json.loads(source.decode("utf-8-sig"))
        raw_profiles = payload.get("fixture_profiles") or payload.get("profiles") or []
        if not isinstance(raw_profiles, list):
            raise ValueError("Invalid JSON .dfix payload: expected list of profiles")
        profiles = [FixtureProfile.from_legacy_dict(dict(p)) for p in raw_profiles if isinstance(p, Mapping)]
        doc = ProjectDocument(
            metadata=ProjectMetadata(name=str(payload.get("name") or "DFIX Library")),
            fixture_profiles=tuple(profiles),
        )
        return CodecImportResult(
            document=doc,
            metadata={
                "diagnostics": [f"Imported {len(profiles)} fixture profile(s) from JSON .dfix"],
                "format": "dfix_json",
                "profile_count": len(profiles),
            },
        )

    def encode(
        self,
        document: ProjectDocument,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        root = ET.Element("Syncronorm_PackageFile", {"Version": "4.0", "PackageType": "Fixture"})
        for idx, profile in enumerate(document.fixture_profiles):
            guid = (
                profile.gdtf_type_id
                or profile.device_library_id
                or str(uuid.uuid5(uuid.NAMESPACE_DNS, f"dfix:{profile.id}:{idx}"))
            )
            obj = ET.SubElement(
                root,
                "Object",
                {
                    "TypeName": "TFixture",
                    "Name": profile.name,
                    "GUID": guid,
                    "IsAggregat": "False",
                    "ChannelCount": str(profile.channel_count),
                },
            )
            mode = ET.SubElement(obj, "Mode", {"Name": f"{profile.channel_count}ch"})
            for slot_idx, ch_type in enumerate(profile.channels, start=1):
                feature_name = _channel_to_depence_feature(ch_type)
                source_el = ET.SubElement(
                    mode,
                    "Source",
                    {
                        "Slot1": str(slot_idx),
                        "Name": profile.function_channel_names.get(ch_type, ch_type),
                        "Feature": feature_name,
                        "Default_Value": str(profile.function_channel_defaults.get(ch_type, 0)),
                    },
                )
                ET.SubElement(
                    source_el,
                    "Feature",
                    {"TypeName": feature_name, "Minimum_Value": "0.0", "Maximum_Value": "1.0"},
                )

        xml_body = ET.tostring(root, encoding="unicode")
        package_xml = b"\xef\xbb\xbf" + b'<?xml version="1.0" encoding="utf-8"?>\r\n' + xml_body.encode("utf-8")
        opts = options or {}
        resolved_keys = resolve_zipcrypto_keys(
            keys=opts.get("keys") or opts.get("zip_keys"),
            password=opts.get("password"),
            env_var=ENV_DFIX_ZIPCRYPTO_KEYS,
        )
        if resolved_keys is not None:
            archive_bytes = build_zipcrypto_archive({"Package.xml": package_xml}, keys=resolved_keys, compress=True)
        else:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                zf.writestr("Package.xml", package_xml)
            archive_bytes = buf.getvalue()
        return CodecExportResult(
            payload=archive_bytes,
            byte_count=len(archive_bytes),
            sha256_hex=hashlib.sha256(archive_bytes).hexdigest(),
        )


def _channel_to_depence_feature(ch_type: str) -> str:
    mapping = {
        "R": "TFeature_Red",
        "G": "TFeature_Green",
        "B": "TFeature_Blue",
        "W": "TFeature_White",
        "dimmer": "TFeature_Dimmer",
        "motor_x": "TFeature_MotorPan",
        "motor_y": "TFeature_MotorTilt",
        "motor_z": "TFeature_MoveMotor",
        "motor_x_fine": "TFeature_MotorPan_Fine",
        "motor_y_fine": "TFeature_MotorTilt_Fine",
        "pump": "TFeature_PumpPower",
        "valve": "TFeature_Valve",
    }
    return mapping.get(ch_type, "TFeature_Function")


# ──────────────────────────────────────────────────────────────────────────────
#  2. DEPENCE Patch CSV Codec (.csv)
# ──────────────────────────────────────────────────────────────────────────────

COL_CHECKED, COL_ID, COL_NAME = 0, 1, 2
COL_UNIVERSE, COL_START_CH, COL_ADDR = 3, 4, 5
COL_STAGE_POS, COL_MAKER, COL_CH_COUNT = 6, 7, 8
COL_X_CM, COL_Z_CM, COL_X_M, COL_Z_M = 9, 10, 11, 12
COL_XROT, COL_ZROT = 13, 14
MIN_PATCH_COLS = 15
Y_AXIS_SIGN = -1.0


def _csv_float(val: Any, default: float = 0.0) -> float:
    try:
        out = float(str(val).strip())
        return out if math.isfinite(out) else default
    except (ValueError, TypeError):
        return default


def _csv_int(val: Any, default: int = 0) -> int:
    try:
        out = float(str(val).strip())
        return int(out) if math.isfinite(out) else default
    except (ValueError, TypeError):
        return default


def normalize_angle_deg(angle: float) -> float:
    a = float(angle) % 360.0
    if a > 180.0:
        a -= 360.0
    return a


@dataclass(frozen=True)
class PatchRow:
    seq_id: int
    type_name: str
    universe: int
    start_channel: int
    channel_count: int
    x_cm: float
    z_cm: float
    x_rot_deg: float
    z_rot_deg: float
    checked: bool
    y_cm: float = 0.0
    maker: str = ""
    stage_pos: str = ""

    @property
    def is_patchable(self) -> bool:
        return self.channel_count > 0


@dataclass
class PatchTypeGroup:
    type_name: str
    channel_count: int
    rows: list[PatchRow] = field(default_factory=list)


def names_are_kin(name_a: str, name_b: str) -> bool:
    """Check whether two fixture type names share the same manufacturer/model lineage."""
    ta = [t for t in str(name_a).lower().replace("_", " ").replace("-", " ").split() if t]
    tb = [t for t in str(name_b).lower().replace("_", " ").replace("-", " ").split() if t]
    if not ta or not tb:
        return False
    common = set(ta) & set(tb)
    return len(common) >= max(1, min(len(ta), len(tb)) // 2)


def propagate_family_channels(profiles: Sequence[FixtureProfile]) -> tuple[FixtureProfile, ...]:
    """Propagate known semantic channel layouts to same-channel-count kin profiles."""
    templates = [p for p in profiles if not all(ch.startswith("ch_") or ch == "function_0" for ch in p.channels)]
    updated: list[FixtureProfile] = []
    for p in profiles:
        is_generic = all(ch.startswith("ch_") or ch == "function_0" for ch in p.channels)
        if not is_generic:
            updated.append(p)
            continue
        donor = next(
            (t for t in templates if t.channel_count == p.channel_count and names_are_kin(t.name, p.name)),
            None,
        )
        if donor is None:
            updated.append(p)
        else:
            updated.append(
                FixtureProfile(
                    id=p.id,
                    name=p.name,
                    channel_count=p.channel_count,
                    channels=donor.channels,
                    function_channel_names=dict(donor.function_channel_names),
                    function_channel_defaults=dict(donor.function_channel_defaults),
                    channel_modes=dict(donor.channel_modes),
                    motor_ranges=dict(donor.motor_ranges),
                    gdtf_type_id=p.gdtf_type_id,
                    device_library_id=p.device_library_id,
                    family=donor.family,
                )
            )
    return tuple(updated)


def _decode_csv_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "gb18030", "cp936", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_patch_csv_bytes(raw: bytes, *, only_checked: bool = False) -> tuple[list[PatchRow], list[str]]:
    text = _decode_csv_text(raw)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return [], []
    delimiter = ";" if lines[0].count(";") >= lines[0].count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)

    rows: list[PatchRow] = []
    warnings: list[str] = []
    for row_idx, cols in enumerate(reader):
        if len(cols) < MIN_PATCH_COLS:
            continue
        if row_idx == 0 and _csv_int(cols[COL_ID], -1) < 0 and _csv_int(cols[COL_CH_COUNT], -1) < 0:
            continue  # header row

        checked_raw = str(cols[COL_CHECKED]).strip().lower()
        checked = checked_raw in ("1", "true", "yes", "是", "√", "x")
        if only_checked and not checked:
            continue

        ch_count = _csv_int(cols[COL_CH_COUNT], 0)
        if ch_count <= 0:
            warnings.append(f"Row {row_idx + 1} skipped (non-patchable channel_count={ch_count})")
            continue

        type_name = str(cols[COL_NAME]).strip() or f"Fixture_{cols[COL_ID].strip()}"
        seq_id = _csv_int(cols[COL_ID], row_idx + 1)
        universe = max(1, _csv_int(cols[COL_UNIVERSE], 1))
        start_ch = max(1, _csv_int(cols[COL_START_CH], 1))
        x_cm = _csv_float(cols[COL_X_CM], 0.0)
        z_cm = _csv_float(cols[COL_Z_CM], 0.0)
        x_rot = normalize_angle_deg(_csv_float(cols[COL_XROT], 0.0))
        z_rot = normalize_angle_deg(_csv_float(cols[COL_ZROT], 0.0))

        rows.append(
            PatchRow(
                seq_id=seq_id,
                type_name=type_name,
                universe=universe,
                start_channel=start_ch,
                channel_count=ch_count,
                x_cm=x_cm,
                z_cm=z_cm,
                x_rot_deg=x_rot,
                z_rot_deg=z_rot,
                checked=checked,
                maker=str(cols[COL_MAKER]).strip(),
                stage_pos=str(cols[COL_STAGE_POS]).strip(),
            )
        )
    return rows, warnings


class PatchCsvCodec:
    """Headless DEPENCE R4 Patch CSV (`.csv`) importer & exporter."""

    _DESCRIPTOR: Final[CodecDescriptor] = CodecDescriptor(
        codec_id="patch-csv",
        display_name="DEPENCE Patch Table (.csv)",
        extensions=(".csv",),
        can_import=True,
        can_export=True,
        media_type="text/csv",
    )

    @property
    def descriptor(self) -> CodecDescriptor:
        return self._DESCRIPTOR

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool:
        if filename.lower().endswith(".csv"):
            return True
        head = _decode_csv_text(header_bytes[:512])
        first_line = head.splitlines()[0] if head.splitlines() else ""
        return first_line.count(";") >= 10

    def decode(
        self,
        source: bytes,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        opts = options or {}
        only_checked = bool(opts.get("only_checked", False))
        rows, warnings = parse_patch_csv_bytes(source, only_checked=only_checked)
        if not rows:
            raise ValueError("Patch CSV contains zero patchable fixture rows")

        by_type: dict[str, list[PatchRow]] = defaultdict(list)
        for row in rows:
            by_type[row.type_name].append(row)

        profiles: list[FixtureProfile] = []
        profile_id_by_name: dict[str, str] = {}
        for type_name, group_rows in by_type.items():
            mode_ch = Counter(r.channel_count for r in group_rows).most_common(1)[0][0]
            pid = f"csv_{hashlib.sha1(type_name.encode('utf-8')).hexdigest()[:12]}"
            profile_id_by_name[type_name] = pid
            channels = _default_channels_for_count(type_name, mode_ch)
            profiles.append(
                FixtureProfile(
                    id=pid,
                    name=type_name,
                    channel_count=mode_ch,
                    channels=channels,
                    family=_infer_family_from_channels(type_name, channels),
                )
            )

        profiles_propagated = propagate_family_channels(profiles)
        fixtures: list[FixtureInstance] = []
        for idx, row in enumerate(rows):
            pid = profile_id_by_name[row.type_name]
            world_x = row.x_cm
            world_z = Y_AXIS_SIGN * row.z_cm
            fixtures.append(
                FixtureInstance(
                    id=f"patch_{row.seq_id}_{idx}",
                    def_id=pid,
                    name=f"{row.type_name} #{row.seq_id}",
                    universe=row.universe,
                    start_channel=row.start_channel,
                    pos_x=row.x_cm,
                    pos_y=row.y_cm,
                    pos_z=row.z_cm,
                    world_x=world_x,
                    world_z=world_z,
                    rot_x=row.x_rot_deg,
                    rot_z=row.z_rot_deg,
                )
            )

        xs = [r.x_cm for r in rows]
        zs = [r.z_cm for r in rows]
        doc = ProjectDocument(
            metadata=ProjectMetadata(name="Patch CSV Import"),
            fixture_profiles=profiles_propagated,
            fixtures=tuple(fixtures),
        )
        return CodecImportResult(
            document=doc,
            warnings=tuple(warnings),
            imported_fixtures=len(fixtures),
            metadata={
                "diagnostics": [
                    f"Imported {len(fixtures)} fixtures across {len(profiles_propagated)} profiles from Patch CSV"
                ],
                "format": "patch_csv",
                "fixture_count": len(fixtures),
                "median_x_cm": statistics.median(xs),
                "median_z_cm": statistics.median(zs),
            },
        )

    def encode(
        self,
        document: ProjectDocument,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        prof_by_id = {p.id: p for p in document.fixture_profiles}
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=";", lineterminator="\n")
        writer.writerow(
            [
                "Checked",
                "ID",
                "Name",
                "Universe",
                "StartChannel",
                "DMXAddress",
                "StagePos",
                "Manufacturer",
                "Channels",
                "PosX_cm",
                "PosZ_cm",
                "PosX_m",
                "PosZ_m",
                "RotX",
                "RotZ",
            ]
        )
        for idx, fx in enumerate(document.fixtures, start=1):
            prof = prof_by_id.get(fx.def_id)
            type_name = prof.name if prof is not None else fx.name
            ch_count = prof.channel_count if prof is not None else 1
            x_cm = fx.pos_x if fx.pos_x or fx.pos_z else fx.world_x
            z_cm = fx.pos_z if fx.pos_x or fx.pos_z else (Y_AXIS_SIGN * fx.world_z)
            writer.writerow(
                [
                    "1",
                    str(idx),
                    type_name,
                    str(fx.universe),
                    str(fx.start_channel),
                    f"{fx.universe}.{fx.start_channel:03d}",
                    "Stage",
                    prof.family if prof is not None else "Generic",
                    str(ch_count),
                    f"{x_cm:.3f}",
                    f"{z_cm:.3f}",
                    f"{x_cm / 100.0:.4f}",
                    f"{z_cm / 100.0:.4f}",
                    f"{fx.rot_x:.3f}",
                    f"{fx.rot_z:.3f}",
                ]
            )
        payload = ("\ufeff" + buf.getvalue()).encode("utf-8")
        return CodecExportResult(
            payload=payload,
            byte_count=len(payload),
            sha256_hex=hashlib.sha256(payload).hexdigest(),
        )


def _default_channels_for_count(type_name: str, count: int) -> tuple[str, ...]:
    lower = type_name.lower()
    if count == 1 and any(k in lower for k in ("valve", "jet", "flame", "喷")):
        return ("valve",)
    if count == 1 and any(k in lower for k in ("pump", "haze", "smoke", "fog", "泵")):
        return ("pump",)
    if count == 3 and any(k in lower for k in ("rgb", "led", "par")):
        return ("R", "G", "B")
    if count == 4 and any(k in lower for k in ("rgbw", "led", "par")):
        return ("R", "G", "B", "W")
    if count >= 5 and any(k in lower for k in ("moving", "beam", "spot", "摇头")):
        base = ["dimmer", "motor_x", "motor_x_fine", "motor_y", "motor_y_fine"]
        while len(base) < count:
            base.append(f"ch_{len(base) + 1}")
        return tuple(base[:count])
    return tuple(["dimmer"] + [f"ch_{i}" for i in range(2, count + 1)])


# ──────────────────────────────────────────────────────────────────────────────
#  3. Open Fixture Library Codec (.ofl / OFL JSON + 46 Built-in Fixtures)
# ──────────────────────────────────────────────────────────────────────────────

_COMPACT_OFL_FIXTURES: Final[list[tuple[str, str, str, str]]] = [
    (
        "Generic",
        "LED Par 64 18x12W",
        "C",
        "6ch=dimmer,R,G,B,W,function_Strobe|8ch=dimmer,R,G,B,W,function_Strobe,function_ColorMacro,function_AutoSpeed",
    ),
    ("Generic", "LED Par 54 7x10W", "C", "7ch=dimmer,R,G,B,W,function_ColorMacro,function_Strobe"),
    ("Generic", "LED Par 36 3W", "C", "4ch=dimmer,R,G,B|6ch=dimmer,R,G,B,function_Strobe,function_ColorMacro"),
    (
        "Generic",
        "RGBWA UV Par 6ch",
        "C",
        "6ch=dimmer,R,G,B,W,W"
        "|10ch=dimmer,R,G,B,W,W,function_Strobe,function_ColorMacro,function_AutoSpeed,function_AutoMode",
    ),
    (
        "Generic",
        "Flat Par 12x8W RGBWA",
        "C",
        "6ch=dimmer,R,G,B,W,W|11ch=dimmer,R,G,B,W,W,function_Strobe,"
        "function_ColorMacro,function_AutoSpeed,function_AutoMode,function_DimCurve",
    ),
    (
        "Generic",
        "Wash Light Zoom 19x15W",
        "C",
        "12ch=dimmer,R,G,B,W,function_Strobe,function_ColorMacro,function_Zoom,"
        "function_Focus,motor_x,motor_y,function_Speed"
        "|21ch=dimmer,R,G,B,W,function_RFine,function_GFine,function_BFine,function_WFine,"
        "function_Strobe,function_ColorMacro,function_Zoom,motor_x_fine,function_Focus,"
        "motor_x,motor_x_fine,motor_y,motor_y_fine,function_Speed,function_Reset,function_LampCtrl",
    ),
    (
        "Generic",
        "LED Wash Light 7x12W",
        "C",
        "8ch=dimmer,R,G,B,W,function_Strobe,function_ColorMacro,function_AutoSpeed",
    ),
    ("Generic", "COB Par 100W", "C", "4ch=dimmer,function_CCT,G,M"),
    (
        "Generic",
        "Moving Head Beam 7R",
        "H",
        "16ch=dimmer,function_Strobe,function_ColorWheel,function_GoboWheel,function_GoboRotate,"
        "function_Prism,function_PrismRotate,function_Focus,function_Zoom,motor_x,motor_x_fine,"
        "motor_y,motor_y_fine,function_Speed,function_Reset,function_LampCtrl"
        "|14ch=dimmer,function_Strobe,function_ColorWheel,function_GoboWheel,function_GoboRotate,"
        "function_Prism,function_Focus,function_Zoom,motor_x,motor_x_fine,motor_y,motor_y_fine,"
        "function_Speed,function_Reset",
    ),
    (
        "Generic",
        "Moving Head Spot 150W",
        "H",
        "18ch=dimmer,motor_x_fine,function_Strobe,function_ColorWheel,function_ColorWheelFine,"
        "function_GoboWheel,function_GoboRotate,function_Prism,function_PrismRotate,function_Frost,"
        "function_Focus,function_Zoom,motor_x,motor_x_fine,motor_y,motor_y_fine,"
        "function_Speed,function_Reset",
    ),
    (
        "Generic",
        "Moving Head Wash 19x15W",
        "H",
        "22ch=dimmer,motor_x_fine,R,G,B,W,function_Strobe,function_ColorMacro,function_ColorWheel,"
        "function_Zoom,motor_x_fine,function_Focus,motor_x_fine,motor_x,motor_x_fine,"
        "motor_y,motor_y_fine,function_Speed,function_Reset,function_LampCtrl,"
        "function_FanMode,function_AutoMode",
    ),
    (
        "Generic",
        "Mini Moving Head 60W",
        "H",
        "12ch=dimmer,function_Strobe,R,G,B,function_ColorMacro,function_GoboWheel,function_Focus,"
        "motor_x,motor_x_fine,motor_y,motor_y_fine"
        "|8ch=dimmer,function_Strobe,function_ColorMacro,function_GoboWheel,"
        "motor_x,motor_x_fine,motor_y,motor_y_fine",
    ),
    (
        "Generic",
        "Beam Moving Head 230W",
        "H",
        "16ch=dimmer,function_Strobe,function_ColorWheel,function_GoboWheel,function_GoboRotate,"
        "function_Prism,function_PrismRotate,function_Frost,function_Focus,function_Zoom,"
        "motor_x,motor_x_fine,motor_y,motor_y_fine,function_Speed,function_Reset",
    ),
    (
        "Generic",
        "Hybrid Moving Head 280W",
        "H",
        "20ch=dimmer,motor_x_fine,function_Strobe,function_ColorWheel,function_GoboWheel,"
        "function_GoboRotate,function_Prism,function_PrismRotate,function_Frost,function_Focus,"
        "motor_x_fine,function_Zoom,motor_x_fine,motor_x,motor_x_fine,motor_y,motor_y_fine,"
        "function_Speed,function_Reset,function_LampCtrl",
    ),
    (
        "Generic",
        "LED Bar 6x18W RGBWA",
        "C",
        "6ch=dimmer,R,G,B,W,W|12ch=dimmer,R,G,B,W,W,function_Strobe,function_ColorMacro,"
        "function_AutoSpeed,function_AutoMode,function_DimCurve,function_MasterDim",
    ),
    (
        "Generic",
        "LED Bar 12x10W RGB",
        "C",
        "4ch=dimmer,R,G,B|8ch=dimmer,R,G,B,function_Strobe,function_ColorMacro,function_AutoSpeed,function_AutoMode",
    ),
    (
        "Generic",
        "LED Batten 1m RGBWA",
        "C",
        "5ch=dimmer,R,G,B,W|9ch=dimmer,R,G,B,W,function_Strobe,function_ColorMacro,function_AutoSpeed,function_AutoMode",
    ),
    (
        "Generic",
        "LED Pixel Bar 10x12W",
        "M",
        "10ch=dimmer,R,G,B,function_Strobe,function_ColorMacro,function_AutoSpeed,"
        "function_AutoMode,function_AutoSens,function_DimCurve|30ch=" + ",".join(["R,G,B"] * 10),
    ),
    (
        "Generic",
        "LED Curtain 8x8 RGB",
        "M",
        "8ch=dimmer,R,G,B,function_Strobe,function_ColorMacro,function_AutoSpeed,function_AutoMode",
    ),
    (
        "Generic",
        "Strobe LED 100W",
        "S",
        "2ch=dimmer,function_StrobeSpeed|4ch=dimmer,function_StrobeSpeed,function_BlinderDim,function_BlinderStrobe",
    ),
    (
        "Generic",
        "Strobe Double LED 200W",
        "S",
        "3ch=dimmer,function_StrobeSpeed,function_Mode"
        "|5ch=function_DimL,function_StrobeL,function_DimR,function_StrobeR,function_Mode",
    ),
    ("Generic", "Strobe White 3000W", "S", "1ch=dimmer|2ch=dimmer,function_StrobeSpeed"),
    (
        "Generic",
        "Strobe Bar 6Cell RGB",
        "S",
        "5ch=dimmer,function_StrobeSpeed,function_ColorMacro,function_AutoSpeed,function_Microphone"
        "|18ch=dimmer,R,G,B,dimmer,R,G,B,dimmer,R,G,B,dimmer,R,G,B,function_StrobeMaster,function_Mode",
    ),
    (
        "Generic",
        "Laser RGB 500mW",
        "L",
        "4ch=R,G,B,function_Pattern|7ch=R,G,B,function_Pattern,function_PatternRotate,function_Strobe,function_Mode",
    ),
    (
        "Generic",
        "Laser Single Green 200mW",
        "L",
        "3ch=dimmer,function_Pattern,function_PatternRotate"
        "|5ch=dimmer,function_Pattern,function_PatternRotate,function_Strobe,function_Mode",
    ),
    (
        "Generic",
        "Laser RGB Full Color 1W",
        "L",
        "8ch=R,G,B,function_Pattern,function_PatternRotate,function_Strobe,function_Zoom,function_Mode",
    ),
    (
        "Generic",
        "Follow Spot 200W LED",
        "F",
        "6ch=dimmer,function_Strobe,function_ColorWheel,function_GoboWheel,function_Zoom,function_Focus"
        "|10ch=dimmer,motor_x_fine,function_Strobe,function_ColorWheel,function_GoboWheel,"
        "function_GoboRotate,function_Frost,function_Zoom,motor_x_fine,function_Focus",
    ),
    ("Generic", "Follow Spot 400W Discharge", "F", "4ch=dimmer,function_Strobe,function_Zoom,function_Focus"),
    (
        "Generic",
        "Follow Spot 100W LED",
        "F",
        "8ch=dimmer,motor_x_fine,function_Strobe,function_ColorWheel,function_GoboWheel,"
        "function_Frost,function_Zoom,function_Focus",
    ),
    (
        "Generic",
        "LED Matrix 5x5 RGB",
        "M",
        "25ch=" + ",".join(["R,G,B"] * 8 + ["R"]) + "|75ch=" + ",".join(["R,G,B"] * 25),
    ),
    (
        "Generic",
        "Blinder 4x100W LED",
        "B",
        "4ch=dimmer,dimmer,dimmer,dimmer|8ch=dimmer,dimmer,dimmer,dimmer,R,G,B,function_Mode"
        "|12ch=dimmer,R,G,B,dimmer,R,G,B,function_Strobe,function_ColorMacro,function_AutoSpeed,function_AutoMode",
    ),
    ("Generic", "Smoke Machine 1500W", "K", "2ch=valve,pump|4ch=valve,pump,function_FanSpeed,function_Mode"),
    ("Generic", "Hazer 900W", "K", "1ch=pump|2ch=pump,function_FanSpeed"),
    ("Generic", "Bubble Machine 600W", "K", "2ch=pump,function_FanSpeed|3ch=pump,function_FanSpeed,function_Rotation"),
    ("Generic", "Snow Machine 1000W", "K", "1ch=pump|2ch=pump,function_FanSpeed"),
    ("Generic", "CO2 Jet 6m", "K", "1ch=valve"),
    ("Generic", "Flame Projector 3m", "E", "1ch=valve|2ch=valve,function_Ignition"),
    (
        "Generic",
        "Moonflower LED 36x1W",
        "E",
        "7ch=dimmer,R,G,B,function_Strobe,function_ColorMacro,function_AutoSpeed"
        "|14ch=R,G,B,function_RFade,function_GFade,function_BFade,function_Strobe,"
        "function_ColorMacro,function_AutoSpeed,function_AutoMode,motor_x,motor_y,function_Speed,function_Reset",
    ),
    (
        "Generic",
        "Derby Effect LED 8x3W",
        "E",
        "6ch=dimmer,R,G,B,function_Strobe,function_AutoSpeed"
        "|12ch=dimmer,R,G,B,function_Motor1,function_Motor2,function_Strobe,"
        "function_ColorMacro,function_AutoSpeed,function_AutoMode,function_Sound,function_Reset",
    ),
    (
        "Generic",
        "Scanner Effect 100W",
        "E",
        "9ch=dimmer,function_Strobe,function_ColorWheel,function_GoboWheel,function_GoboRotate,"
        "function_Prism,function_Focus,motor_x,motor_y",
    ),
    (
        "Generic",
        "LED Ring Light 60cm RGB",
        "E",
        "9ch=dimmer,R,G,B,W,function_Strobe,function_ColorMacro,function_AutoSpeed,function_AutoMode",
    ),
    (
        "Generic",
        "Moving Mirror Effect",
        "E",
        "8ch=motor_x,motor_y,function_Speed,dimmer,function_Strobe,function_ColorWheel,function_Pattern,function_Reset",
    ),
    ("Generic", "UV Blacklight Bar 6x40W", "E", "1ch=dimmer|2ch=dimmer,function_Strobe"),
    (
        "Generic",
        "Strip Light 8ch RGB",
        "C",
        "8ch=dimmer,R,G,B,function_Strobe,function_ColorMacro,function_AutoSpeed,function_AutoMode",
    ),
    (
        "Generic",
        "LED Stick 1m RGB",
        "C",
        "4ch=dimmer,R,G,B|7ch=dimmer,R,G,B,function_Strobe,function_ColorMacro,function_AutoSpeed",
    ),
    (
        "Generic",
        "IP65 Par Light 9x12W",
        "C",
        "7ch=dimmer,R,G,B,W,function_Strobe,function_ColorMacro"
        "|11ch=dimmer,R,G,B,W,motor_x_fine,function_Strobe,function_ColorMacro,"
        "function_AutoMode,function_AutoSpeed,function_DimCurve",
    ),
]


def _expand_compact_modes(spec: str) -> list[tuple[str, list[str]]]:
    modes: list[tuple[str, list[str]]] = []
    for part in spec.split("|"):
        mode_name, ch_csv = part.split("=", 1)
        modes.append((mode_name, ch_csv.split(",")))
    return modes


BUILTIN_OFL_FIXTURES: Final[list[tuple[str, str, str, list[tuple[str, list[str]]]]]] = [
    (mfg, name, cat, _expand_compact_modes(modes_spec)) for mfg, name, cat, modes_spec in _COMPACT_OFL_FIXTURES
]

_OFL_CATEGORY_FAMILY: Final[dict[str, str]] = {
    "C": "par",
    "H": "moving_head",
    "S": "strobe",
    "L": "laser",
    "F": "spot",
    "M": "matrix",
    "B": "blinder",
    "K": "smoke",
    "E": "effect",
}

_OFL_TEMPLATE_TO_CHANNEL: Final[dict[str, str]] = {
    "red": "R",
    "green": "G",
    "blue": "B",
    "white": "W",
    "amber": "W",
    "uv": "W",
    "dimmer": "dimmer",
    "master dimmer": "dimmer",
    "intensity": "dimmer",
    "pan": "motor_x",
    "tilt": "motor_y",
    "pan fine": "motor_x_fine",
    "tilt fine": "motor_y_fine",
    "fog": "pump",
    "haze": "pump",
    "pump": "pump",
    "valve": "valve",
}


def expand_builtin_ofl_profiles(filter_query: str = "") -> list[FixtureProfile]:
    """Expand the 46 built-in OFL fixtures into per-mode `FixtureProfile` definitions."""
    q = filter_query.strip().lower()
    profiles: list[FixtureProfile] = []
    for mfg, model_name, cat_code, modes in BUILTIN_OFL_FIXTURES:
        if q and q not in mfg.lower() and q not in model_name.lower():
            continue
        family = _OFL_CATEGORY_FAMILY.get(cat_code, "generic")
        for mode_name, channels in modes:
            pid = f"ofl:{mfg.lower()}:{model_name.lower().replace(' ', '_')}:{mode_name}"
            func_names: dict[str, str] = {}
            for ch in channels:
                if ch.startswith("function_"):
                    func_names[ch] = ch[len("function_") :]
            profiles.append(
                FixtureProfile(
                    id=pid,
                    name=f"{model_name} ({mode_name})",
                    channel_count=len(channels),
                    channels=tuple(channels),
                    function_channel_names=func_names,
                    family=family,
                )
            )
    return profiles


def _map_ofl_channel_key(ch_key: str, available: Mapping[str, Any]) -> str:
    base_key = ch_key.rstrip("0123456789") if "$" in ch_key else ch_key
    spec = available.get(ch_key) or available.get(base_key)
    lower_key = ch_key.lower()

    if isinstance(spec, Mapping):
        cap = spec.get("capability")
        cap_type = str(cap.get("type") or "").lower() if isinstance(cap, Mapping) else ""
        color = str(cap.get("color") or "").lower() if isinstance(cap, Mapping) else ""
        if cap_type == "colorintensity":
            return _OFL_TEMPLATE_TO_CHANNEL.get(color, f"function_{ch_key}")
        if cap_type == "intensity":
            return "dimmer"
        if cap_type == "pan":
            return "motor_x_fine" if "fine" in lower_key else "motor_x"
        if cap_type == "tilt":
            return "motor_y_fine" if "fine" in lower_key else "motor_y"

    for token, mapped in _OFL_TEMPLATE_TO_CHANNEL.items():
        if token in lower_key:
            return mapped
    return f"function_{ch_key}"


def ofl_dict_to_profiles(data: Mapping[str, Any], *, name_hint: str = "") -> list[FixtureProfile]:
    """Convert an Open Fixture Library JSON dictionary into `FixtureProfile` instances."""
    if data.get("ofl_catalog") is True:
        return expand_builtin_ofl_profiles(str(data.get("query") or ""))

    base_name = str(data.get("name") or name_hint or "OFL Fixture").strip()
    available = data.get("availableChannels")
    if not isinstance(available, Mapping):
        available = {}
    modes = data.get("modes")
    if not isinstance(modes, list) or not modes:
        raise ValueError("OFL JSON missing non-empty 'modes' list")

    cats = data.get("categories")
    family = str(cats[0]).lower().replace(" ", "_") if isinstance(cats, list) and cats else "generic"

    profiles: list[FixtureProfile] = []
    for idx, mode in enumerate(modes):
        if not isinstance(mode, Mapping):
            continue
        mode_name = str(mode.get("name") or mode.get("shortName") or f"mode_{idx + 1}").strip()
        raw_channels = mode.get("channels")
        if not isinstance(raw_channels, list) or not raw_channels:
            continue
        mapped_channels: list[str] = []
        func_names: dict[str, str] = {}
        for ch_entry in raw_channels:
            if ch_entry is None:
                mapped_channels.append("function_Unused")
                continue
            ch_str = str(ch_entry)
            mapped = _map_ofl_channel_key(ch_str, available)
            mapped_channels.append(mapped)
            if mapped.startswith("function_"):
                func_names[mapped] = ch_str
        pid = f"ofl:{base_name.lower().replace(' ', '_')}:{mode_name.lower().replace(' ', '_')}"
        profiles.append(
            FixtureProfile(
                id=pid,
                name=f"{base_name} ({mode_name})",
                channel_count=len(mapped_channels),
                channels=tuple(mapped_channels),
                function_channel_names=func_names,
                family=family,
            )
        )
    if not profiles:
        raise ValueError("No valid modes extracted from OFL JSON")
    return profiles


class OflFixtureCodec:
    """Open Fixture Library (`.ofl` / OFL JSON) fixture profile codec."""

    _DESCRIPTOR: Final[CodecDescriptor] = CodecDescriptor(
        codec_id="ofl",
        display_name="Open Fixture Library (.ofl / JSON)",
        extensions=(".ofl", ".json"),
        can_import=True,
        can_export=True,
        media_type="application/json",
    )

    @property
    def descriptor(self) -> CodecDescriptor:
        return self._DESCRIPTOR

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool:
        return bool(
            filename.lower().endswith(".ofl")
            or b"availableChannels" in header_bytes
            or b'"ofl_catalog"' in header_bytes
        )

    def decode(
        self,
        source: bytes,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        opts = options or {}
        payload = json.loads(source.decode("utf-8-sig"))
        if isinstance(payload, list):
            profiles: list[FixtureProfile] = []
            for item in payload:
                if isinstance(item, Mapping):
                    profiles.extend(ofl_dict_to_profiles(item))
        elif isinstance(payload, Mapping):
            profiles = ofl_dict_to_profiles(payload, name_hint=str(opts.get("name_hint") or ""))
        else:
            raise ValueError("Unsupported OFL JSON root type")

        doc = ProjectDocument(
            metadata=ProjectMetadata(name=profiles[0].name if profiles else "OFL Catalog"),
            fixture_profiles=tuple(profiles),
        )
        return CodecImportResult(
            document=doc,
            metadata={
                "diagnostics": [f"Loaded {len(profiles)} OFL fixture profile(s)"],
                "format": "ofl",
                "profile_count": len(profiles),
            },
        )

    def encode(
        self,
        document: ProjectDocument,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        entries: list[dict[str, Any]] = []
        for prof in document.fixture_profiles:
            avail: dict[str, Any] = {}
            ch_list: list[str] = []
            for idx, ch in enumerate(prof.channels):
                key = prof.function_channel_names.get(ch) or (f"{ch}_{idx}" if ch in avail else ch)
                avail[key] = _channel_to_ofl_spec(ch)
                ch_list.append(key)
            entries.append(
                {
                    "name": prof.name,
                    "categories": [prof.family or "Other"],
                    "availableChannels": avail,
                    "modes": [{"name": f"{prof.channel_count}ch", "channels": ch_list}],
                }
            )
        out_obj: Any = entries[0] if len(entries) == 1 else {"ofl_fixtures": entries}
        payload = json.dumps(out_obj, ensure_ascii=False, indent=2).encode("utf-8")
        return CodecExportResult(
            payload=payload,
            byte_count=len(payload),
            sha256_hex=hashlib.sha256(payload).hexdigest(),
        )


def _channel_to_ofl_spec(ch: str) -> dict[str, Any]:
    if ch in ("R", "G", "B", "W"):
        color = {"R": "Red", "G": "Green", "B": "Blue", "W": "White"}[ch]
        return {"capability": {"type": "ColorIntensity", "color": color}}
    if ch == "dimmer":
        return {"capability": {"type": "Intensity"}}
    if ch in ("motor_x", "motor_x_fine"):
        return {"capability": {"type": "Pan"}}
    if ch in ("motor_y", "motor_y_fine"):
        return {"capability": {"type": "Tilt"}}
    return {"capability": {"type": "Generic"}}


__all__ = [
    "BUILTIN_OFL_FIXTURES",
    "DfixFixtureCodec",
    "OflFixtureCodec",
    "PatchCsvCodec",
    "PatchRow",
    "PatchTypeGroup",
    "build_zipcrypto_archive",
    "expand_builtin_ofl_profiles",
    "names_are_kin",
    "normalize_angle_deg",
    "ofl_dict_to_profiles",
    "parse_patch_csv_bytes",
    "propagate_family_channels",
]
