"""Headless `.dmxt` v3 (`msgspec` + `orjson` + `zstd`) & legacy v1/v2 `IFormatCodec`."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any, Final

import msgspec
import orjson
import zstandard

from wubaiji.domain.project import CURRENT_PROJECT_SCHEMA_VERSION, ProjectDocument
from wubaiji.ports.registries import CodecDescriptor, CodecExportResult, CodecImportResult

from .legacy_dmxt_adapter import (
    document_to_legacy_dict,
    legacy_dict_to_document,
    parse_dmxt_json,
)

DMXT3_MAGIC: Final[bytes] = b"DMXT3\x00"
DMXT_BINARY_MAGIC: Final[bytes] = DMXT3_MAGIC
ZSTD_MAGIC: Final[bytes] = b"\x28\xb5\x2f\xfd"


class DmxtCodec:
    """Headless `.dmxt` v3 (`msgspec` + `orjson` + `zstd`) and legacy v1/v2 showfile codec."""

    _DESCRIPTOR: Final[CodecDescriptor] = CodecDescriptor(
        codec_id="dmxt",
        display_name="Wubaiji Showfile (.dmxt)",
        extensions=(".dmxt",),
        can_import=True,
        can_export=True,
        media_type="application/vnd.wubaiji.dmxt+json",
    )

    @property
    def descriptor(self) -> CodecDescriptor:
        return self._DESCRIPTOR

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool:
        if header_bytes.startswith((DMXT3_MAGIC, ZSTD_MAGIC)):
            return True
        ext_match = filename.casefold().endswith(".dmxt")
        stripped = header_bytes.lstrip(b"\xef\xbb\xbf \t\r\n")
        if stripped.startswith(b"{"):
            if ext_match:
                return True
            return (
                b'"fixture_defs"' in header_bytes
                or b'"programs"' in header_bytes
                or b'"network_config"' in header_bytes
            )
        return ext_match

    def decode(
        self,
        source: bytes,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        _ = options
        if not source:
            raise ValueError("Empty .dmxt payload")

        container = "json"
        raw_bytes = bytes(source)
        if raw_bytes.startswith(DMXT3_MAGIC):
            container = "dmxt3_zstd"
            compressed = raw_bytes[len(DMXT3_MAGIC) :]
            raw_bytes = zstandard.ZstdDecompressor().decompress(compressed)
        elif raw_bytes.startswith(ZSTD_MAGIC):
            container = "zstd_json"
            raw_bytes = zstandard.ZstdDecompressor().decompress(raw_bytes)

        data = parse_dmxt_json(raw_bytes)
        warnings: list[str] = []
        document = legacy_dict_to_document(data, warnings=warnings)
        track_count = sum(len(p.tracks) for p in document.programs) if document.programs else len(document.tracks)
        return CodecImportResult(
            document=document,
            warnings=tuple(warnings),
            imported_fixtures=len(document.fixtures),
            imported_tracks=track_count,
            metadata={
                "container": container,
                "schema_version": document.metadata.schema_version,
                "program_count": len(document.programs),
            },
        )

    def encode(
        self,
        document: ProjectDocument,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        opts = dict(options or {})
        include_frames = bool(opts.get("include_frames", True))
        pack_frames_v2 = bool(opts.get("pack_frames_v2", True))
        schema_version = int(opts.get("schema_version", CURRENT_PROJECT_SCHEMA_VERSION))
        container = str(opts.get("container", "json")).strip().lower()

        payload_dict = document_to_legacy_dict(
            document,
            include_frames=include_frames,
            pack_frames_v2=pack_frames_v2,
            schema_version=schema_version,
        )
        try:
            json_bytes = orjson.dumps(payload_dict, option=orjson.OPT_NON_STR_KEYS)
        except TypeError:
            json_bytes = msgspec.json.encode(payload_dict)

        if bool(opts.get("binary", False)) or container in ("zstd", "dmxt3", "dmxt3_zstd"):
            level = int(opts.get("zstd_level", 3))
            compressed = zstandard.ZstdCompressor(level=level, write_checksum=True).compress(json_bytes)
            wire = DMXT3_MAGIC + compressed
        else:
            wire = json_bytes

        return CodecExportResult(
            payload=wire,
            warnings=(),
            byte_count=len(wire),
            sha256_hex=hashlib.sha256(wire).hexdigest(),
        )


__all__ = ["DMXT3_MAGIC", "ZSTD_MAGIC", "DmxtCodec"]
