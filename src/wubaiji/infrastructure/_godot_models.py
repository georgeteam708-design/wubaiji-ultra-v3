"""Inspect external glTF files once during Godot export, without loading the mesh.

The glTF 2.0 specification permits relative references in buffers and images.
Keep those references anchored to the model directory even when the preview
file and the Godot working directory are elsewhere. Never rewrite the asset.
"""

from __future__ import annotations

import struct
from pathlib import Path, PureWindowsPath
from typing import Final
from urllib.parse import unquote

import msgspec

_MAX_MANIFEST: Final = 64 * 1024 * 1024
_HEADER: Final = struct.Struct("<4sIII4s")


class _Resource(msgspec.Struct, frozen=True):
    uri: str | None = None


class _Manifest(msgspec.Struct, frozen=True):
    buffers: tuple[_Resource, ...] = ()
    images: tuple[_Resource, ...] = ()


def _read(path: Path) -> _Manifest:
    size = length = path.stat().st_size
    with path.open("rb") as source:
        if path.suffix.lower() == ".glb":
            header = source.read(_HEADER.size)
            if len(header) != _HEADER.size:
                raise ValueError(f"GLB 文件不完整 · {path.name}")
            magic, version, total, length, chunk = _HEADER.unpack(header)
            if (magic, version, total, chunk) != (b"glTF", 2, size, b"JSON") or length + _HEADER.size > size:
                raise ValueError(f"GLB 头部无效 · {path.name}")
        elif path.suffix.lower() != ".gltf":
            raise ValueError(f"请先在 Blender 中将模型导出为 GLB 或 glTF · {path.name}")
        if length > _MAX_MANIFEST:
            raise ValueError(f"模型 JSON 超过 64 MiB，请改用带二进制数据的 GLB · {path.name}")
        try:
            return msgspec.json.decode(source.read(length), type=_Manifest)
        except msgspec.DecodeError as exc:
            raise ValueError(f"模型 JSON 无效 · {path.name}") from exc


def validate_model(path: Path) -> None:
    """Check resource locators before passing the original model path to GLTFDocument."""
    manifest = _read(path)
    for group in (manifest.buffers, manifest.images):
        for resource in group:
            uri = resource.uri
            if uri is None or uri.startswith("data:"):
                continue
            relative = unquote(uri, errors="strict")
            if (
                not relative
                or "?" in uri
                or "#" in uri
                or any(ch in relative for ch in (":", "\x00", "\\"))
                or PureWindowsPath(relative).anchor
                or ".." in Path(relative).parts
            ):
                raise ValueError(f"模型资源必须使用本地相对路径 · {path.name}")
            file = (path.parent / relative).resolve()
            if not file.is_relative_to(path.parent) or not file.is_file():
                raise ValueError(f"模型资源缺失或超出模型目录 · {path.name} · {file.name}")
