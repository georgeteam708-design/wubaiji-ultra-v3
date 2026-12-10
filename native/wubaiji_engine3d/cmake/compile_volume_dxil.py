"""Build the volumetric PSO's paired, signed DXIL from the existing C++ HLSL."""

from __future__ import annotations

import json
import re
import struct
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

STAGES = (("vs_volumetric", "vs_6_0"), ("ps_volumetric", "ps_6_0"))
FLAGS = ("-HV", "2018", "-Ges", "-O3", "-Zpc")
RAW = r'R"HLSL\(([\s\S]*?)\)HLSL"'


def hlsl(path: Path, name: str) -> str:
    # Universal newlines match translation of CRLF C++ source files by MSVC.
    source = path.read_text(encoding="utf-8")
    declarations = re.findall(rf"\b{name}\s*(?:\[\s*\])?\s*=\s*((?:{RAW}\s*)+);", source)
    if len(declarations) != 1:
        raise ValueError(f"Expected one raw-string declaration for {name} in {path}")
    return "".join(re.findall(RAW, declarations[0][0]))


def gather_source(source: str) -> str:
    # Keep the original source and its runtime FXC cache keys byte-for-byte stable.
    original = """    int2 depthPixel = min(int2(uv * uInputSize.xy), int2(uInputSize.xy) - 1);
    float depth = gDepth.Load(int3(depthPixel, 0));"""
    gathered = """    // WickedEngine's Spot shader samples four depths, adapted here for conventional Z.
    float4 depths = gDepth.GatherRed(gLinearClamp, uv);
    float depth = min(min(depths.x, depths.y), min(depths.z, depths.w));"""
    if source.count(original) != 1:
        raise ValueError("Expected the volume depth load exactly once")
    return source.replace(original, gathered, 1)


def validate_container(blob: bytes) -> None:
    if len(blob) < 32 or blob[:4] != b"DXBC" or not any(blob[4:20]):
        raise ValueError("Missing signed DXIL container")
    size, count = struct.unpack_from("<II", blob, 24)
    if size != len(blob) or count > (size - 32) // 4:
        raise ValueError("Invalid DXIL container length")
    parts = struct.unpack_from(f"<{count}I", blob, 32)
    if not any(32 + 4 * count <= part <= size - 8 and blob[part : part + 4] == b"DXIL" for part in parts):
        raise ValueError("Missing DXIL program part")


def byte_array(name: str, blob: bytes) -> str:
    rows = (", ".join(f"0x{value:02x}" for value in blob[offset : offset + 16]) for offset in range(0, len(blob), 16))
    body = ",\n    ".join(rows)
    return f"inline constexpr unsigned char {name}[] = {{\n    {body}\n}};\n"


def main(dxc: Path, display: Path, post: Path, output: Path) -> None:
    tools = (dxc, dxc.with_name("dxcompiler.dll"), dxc.with_name("dxil.dll"))
    tool_hashes = {tool.name: sha256(tool.read_bytes()).hexdigest() for tool in tools}
    output.mkdir(parents=True, exist_ok=True)
    source = hlsl(display, "kDisplayHdrHlsl") + hlsl(post, "kPostHlsl")
    source_path = output / "volume.hlsl"
    source_path.write_bytes(source.encode("utf-8"))
    gather_path = output / "volume-gather.hlsl"
    gather_path.write_bytes(gather_source(source).encode("utf-8"))
    arrays = ["#pragma once\n", "namespace e3d::dx12::offline_volume {\n"]
    stages = {}
    jobs = [(name, name, profile, source_path) for name, profile in STAGES]
    jobs.append(("ps_volumetric_gather", "ps_volumetric", "ps_6_0", gather_path))
    for name, entry, profile, shader_source in jobs:
        artifact = output / f"{name}.dxil"
        subprocess.run(
            [str(dxc), *FLAGS, "-E", entry, "-T", profile, "-Fo", str(artifact), str(shader_source)],
            cwd=dxc.parent,
            check=True,
        )
        blob = artifact.read_bytes()
        validate_container(blob)
        arrays.append(byte_array(name, blob))
        stages[name] = {"profile": profile, "bytes": len(blob), "sha256": sha256(blob).hexdigest()}

    receipt = {
        "tools": tool_hashes,
        "flags": FLAGS,
        "stages": stages,
        "hlsl_sha256": sha256(source_path.read_bytes()).hexdigest(),
        "gather_hlsl_sha256": sha256(gather_path.read_bytes()).hexdigest(),
    }
    (output / "volume-dxil.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    arrays.append("}\n")
    header = output / "volume_dxil.generated.hpp"
    pending = header.with_suffix(".tmp")
    pending.write_text("\n".join(arrays), encoding="ascii")
    pending.replace(header)


if __name__ == "__main__":
    main(*(Path(value).resolve() for value in sys.argv[1:]))
