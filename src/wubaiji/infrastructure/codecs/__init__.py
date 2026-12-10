"""Headless format codecs and Pluggy codec registry."""

from __future__ import annotations

from wubaiji.infrastructure.codecs.depence_codec import (
    ENV_DEPENCE_ZIPCRYPTO_KEYS,
    ENV_DFIX_ZIPCRYPTO_KEYS,
    DepenceCodec,
    ZipCryptoStream,
    resolve_env_zipcrypto_keys,
    resolve_zipcrypto_keys,
)
from wubaiji.infrastructure.codecs.dmxt_codec import DMXT3_MAGIC, DMXT_BINARY_MAGIC, DmxtCodec
from wubaiji.infrastructure.codecs.fixture_codec import (
    DfixFixtureCodec,
    OflFixtureCodec,
    PatchCsvCodec,
)
from wubaiji.infrastructure.codecs.legacy_dmxt_adapter import (
    document_to_legacy_dict,
    legacy_dict_to_document,
    parse_dmxt_json,
    unpack_frames_blob,
)
from wubaiji.infrastructure.codecs.mvr_gdtf_codec import (
    GdtfCodec,
    MvrCodec,
    MvrXchangeCommit,
    MvrXchangeHub,
    MvrXchangeStation,
    build_xchange_message,
    parse_xchange_message,
)
from wubaiji.infrastructure.codecs.otio_codec import OtioCodec, OtioInterchangeError
from wubaiji.infrastructure.codecs.registry import (
    BuiltinCodecsPlugin,
    CodecRegistry,
    register_builtin_codecs,
)
from wubaiji.infrastructure.codecs.visual_media_codec import DdsfCodec, QfpyroCodec

__all__ = [
    "DMXT3_MAGIC",
    "DMXT_BINARY_MAGIC",
    "ENV_DEPENCE_ZIPCRYPTO_KEYS",
    "ENV_DFIX_ZIPCRYPTO_KEYS",
    "BuiltinCodecsPlugin",
    "CodecRegistry",
    "DdsfCodec",
    "DepenceCodec",
    "DfixFixtureCodec",
    "DmxtCodec",
    "GdtfCodec",
    "MvrCodec",
    "MvrXchangeCommit",
    "MvrXchangeHub",
    "MvrXchangeStation",
    "OflFixtureCodec",
    "OtioCodec",
    "OtioInterchangeError",
    "PatchCsvCodec",
    "QfpyroCodec",
    "ZipCryptoStream",
    "build_xchange_message",
    "document_to_legacy_dict",
    "legacy_dict_to_document",
    "parse_dmxt_json",
    "parse_xchange_message",
    "register_builtin_codecs",
    "resolve_env_zipcrypto_keys",
    "resolve_zipcrypto_keys",
    "unpack_frames_blob",
]
