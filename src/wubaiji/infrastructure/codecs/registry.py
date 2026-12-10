"""Pluggy-driven `CodecRegistry` wiring all built-in headless format codecs."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

import pluggy

from wubaiji.infrastructure.codecs.depence_codec import DepenceCodec
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.codecs.fixture_codec import DfixFixtureCodec, OflFixtureCodec, PatchCsvCodec
from wubaiji.infrastructure.codecs.mvr_gdtf_codec import GdtfCodec, MvrCodec
from wubaiji.infrastructure.codecs.otio_codec import OtioCodec
from wubaiji.infrastructure.codecs.visual_media_codec import DdsfCodec, QfpyroCodec
from wubaiji.ports.registries import IFormatCodec, create_plugin_manager, hookimpl

_BUILTIN_PLUGIN_NAME: Final[str] = "wubaiji_builtin_codecs"


class CodecRegistry:
    """In-process registry implementing `IFormatCodecRegistry`."""

    def __init__(self, initial: Iterable[IFormatCodec] = ()) -> None:
        self._codecs: dict[str, IFormatCodec] = {}
        for codec in initial:
            self.register(codec)

    def register(self, codec: IFormatCodec) -> None:
        cid = codec.descriptor.codec_id.strip().lower()
        if not cid:
            raise ValueError("Codec descriptor must define a non-empty codec_id")
        self._codecs[cid] = codec

    def get(self, codec_id: str) -> IFormatCodec | None:
        return self._codecs.get(codec_id.strip().lower())

    def find_by_extension(self, extension: str, *, for_export: bool = False) -> tuple[IFormatCodec, ...]:
        norm = extension.strip().lower()
        if norm and not norm.startswith("."):
            norm = f".{norm}"
        if not norm:
            return ()
        matches: list[IFormatCodec] = []
        for codec in self._codecs.values():
            desc = codec.descriptor
            if for_export and not desc.can_export:
                continue
            if not for_export and not desc.can_import:
                continue
            if any(ext.lower() == norm for ext in desc.extensions):
                matches.append(codec)
        return tuple(matches)

    def find_for_bytes(self, header_bytes: bytes, filename: str = "") -> tuple[IFormatCodec, ...]:
        """Find registered importable codecs matching filename/magic header."""
        matches: list[IFormatCodec] = []
        for codec in self._codecs.values():
            if not codec.descriptor.can_import:
                continue
            if codec.sniff(header_bytes, filename=filename):
                matches.append(codec)
        return tuple(matches)

    def list_all(self) -> tuple[IFormatCodec, ...]:
        return tuple(self._codecs.values())


class BuiltinCodecsPlugin:
    """Pluggy hook provider registering all 10 built-in headless Wubaiji codecs."""

    @hookimpl
    def wubaiji_register_codecs(self) -> tuple[IFormatCodec, ...]:
        return (
            DmxtCodec(),
            DepenceCodec(),
            DfixFixtureCodec(),
            PatchCsvCodec(),
            OflFixtureCodec(),
            MvrCodec(),
            GdtfCodec(),
            OtioCodec(),
            DdsfCodec(),
            QfpyroCodec(),
        )


def register_builtin_codecs(
    pm: pluggy.PluginManager | None = None,
    *,
    registry: CodecRegistry | None = None,
) -> CodecRegistry:
    """Register `BuiltinCodecsPlugin` on `pm` and populate a `CodecRegistry`."""
    manager = pm if pm is not None else create_plugin_manager()
    if manager.get_plugin(_BUILTIN_PLUGIN_NAME) is None:
        manager.register(BuiltinCodecsPlugin(), name=_BUILTIN_PLUGIN_NAME)

    target = registry if registry is not None else CodecRegistry()
    batches: list[Iterable[IFormatCodec]] = manager.hook.wubaiji_register_codecs()
    for batch in batches:
        for codec in batch:
            target.register(codec)
    return target


__all__ = [
    "BuiltinCodecsPlugin",
    "CodecRegistry",
    "register_builtin_codecs",
]
