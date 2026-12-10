"""Produce the build-time shader headers from the sealed application inventory."""

from __future__ import annotations

import argparse
import json
import sys
from hashlib import sha256
from pathlib import Path

import shader_inventory as inv


def write_atomic(path, text):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(text, encoding="ascii", newline="\n")
    temp.replace(path)


def byte_array(name, data):
    rows = (", ".join(f"0x{value:02x}" for value in data[offset : offset + 16]) for offset in range(0, len(data), 16))
    return f"inline constexpr unsigned char {name}[] = {{\n    " + ",\n    ".join(rows) + "\n};\n"


def core_header(entries):
    text = [
        "#pragma once\n#include <cstddef>\n#include <cstdint>\n",
        "namespace e3d::dx12::embedded_dxbc {\n",
        "struct Shader {\n    std::uint64_t cache_key;\n    const char* entry;\n"
        "    const char* target;\n    std::uint32_t flags;\n    const unsigned char* data;\n"
        "    std::size_t size;\n};\n",
    ]
    rows = []
    for index, (key, job, code) in enumerate(sorted(entries, key=lambda row: (row[0], row[1].entry, row[1].target))):
        name = f"code_{index:02d}"
        text.append(byte_array(name, code))
        rows.append(
            f'    {{0x{key:016x}ULL, "{job.entry}", "{job.target}", 0x{job.flags:x}u, {name}, sizeof({name})}},'
        )
    text.extend(("inline constexpr Shader shaders[] = {\n", "\n".join(rows), "\n};\n}\n"))
    return "".join(text)


def hud_header(entries):
    if set(entries) != {"vs_5_0", "ps_5_0"}:
        raise ValueError("Expected one ImGui SM5.0 VS and one PS")
    text = ["#pragma once\nnamespace e3d::dx12::embedded_imgui {\n"]
    for target, code in sorted(entries.items()):
        text.append(byte_array(target, code))
    text.append("}\n")
    return "".join(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--compiler-sha256", required=True)
    args = parser.parse_args()
    jobs = inv.make_jobs()
    compiler_sha256 = args.compiler_sha256.lower()
    compiler = inv.Compiler(args.compiler.resolve(strict=True), compiler_sha256)
    manifest = {"compiler_sha256": compiler_sha256, "entries": []}
    engine, hud = [], {}
    for file, job in sorted(jobs.items()):
        code, actual = compiler.compile(job)
        digest = sha256(code).hexdigest()
        if job.source_name is None:
            if job.target in hud or job.flags != 0 or actual != job.target:
                raise ValueError(f"Invalid direct ImGui shader: {file}")
            hud[job.target] = code
        else:
            key = int(Path(file).stem.rsplit("_", 1)[1], 16)
            engine.append((key, job, code))
        manifest["entries"].append(
            {
                "file": file,
                "entry": job.entry,
                "requested": job.target,
                "actual": actual,
                "flags": job.flags,
                "source_sha256": sha256(job.source).hexdigest(),
                "shader_sha256": digest,
                "bytes": len(code),
                "origins": job.origin,
                "deferred": job.deferred,
            }
        )
    if len(engine) != 92 or len(hud) != 2:
        raise ValueError(f"Unexpected inventory sizes {(len(engine), len(hud))}")
    args.out.mkdir(parents=True, exist_ok=True)
    write_atomic(args.out / "embedded_dxbc.generated.hpp", core_header(engine))
    write_atomic(args.out / "embedded_imgui.generated.hpp", hud_header(hud))
    write_atomic(args.out / "embedded_dxbc.json", json.dumps(manifest, indent=2) + "\n")
    sys.stdout.write(f"Embedded {len(engine)} engine DXBC shaders and {len(hud)} ImGui shaders\n")


if __name__ == "__main__":
    main()
