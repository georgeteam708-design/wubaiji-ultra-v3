"""Map the released DX12 shader inputs to a cold fixture and optionally compile them off-line."""

from __future__ import annotations

import ctypes
import re
import struct
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
NATIVE = HERE.parent
SOURCE = NATIVE / "src"
RAW = r'R"HLSL\(([\s\S]*?)\)HLSL"'
SHADER_FLAGS = (1 << 11) | (1 << 15)
CACHE_VERSION = b"v2_w2"


def raw_shader(relative, symbol):
    path = SOURCE / relative
    text = path.read_text(encoding="utf-8")
    declarations = list(re.finditer(rf"\b{symbol}\s*(?:\[\s*\])?\s*=\s*((?:{RAW}\s*)+);", text))
    if len(declarations) != 1:
        raise ValueError(f"Expected one definition of {symbol} in {relative}")
    result = "".join(re.findall(RAW, declarations[0][1])).encode("utf-8")
    if b"\0" in result:
        raise ValueError(f"Unexpected NUL in {symbol}")
    return result


def fnv1a(data):
    h = 14695981039346656037
    for value in data:
        h = ((h ^ value) * 1099511628211) & ((1 << 64) - 1)
    return h


@dataclass
class Job:
    source: bytes
    entry: str
    target: str
    flags: int
    source_name: bytes | None
    origin: list[str] = field(default_factory=list)
    deferred: bool = False

    @property
    def filename(self):
        if self.source_name is None:
            return f"imgui-{self.entry}-{self.target}-{sha256(self.source).hexdigest()[:16]}.dxbc"
        key = fnv1a(self.source + self.entry.encode("ascii") + self.target.encode("ascii") + CACHE_VERSION)
        return f"{self.entry}_{self.target}_{key:016x}.dxbc"


def bindings():
    assembly = {
        "post_src": ("kDisplayHdrHlsl", "kPostHlsl"),
        "scene_src": (
            "kSkyCubeUvHlsl",
            "kVideoProjectorHlsl",
            "kSceneHlsl",
            "kScenePart2Hlsl",
            "kScenePart3Hlsl",
            "kScenePart4Hlsl",
            "kNightSkyHlsl",
        ),
        "water_src": ("scene_src", "kWaterParticleHlsl"),
        "night_src": ("scene_src", "kStarPointsHlsl", "kMilkyWayBakeHlsl"),
    }
    text = (SOURCE / "rhi/dx12_shaders.cpp").read_text("utf-8")
    chunks = {
        "kDisplayHdrHlsl": raw_shader("render/display_hdr_hlsl.hpp", "kDisplayHdrHlsl"),
        "kPostHlsl": raw_shader("rhi/dx12_shaders.cpp", "kPostHlsl"),
        "kSkyCubeUvHlsl": raw_shader("render/sky_reflection_cubeuv.hpp", "kSkyCubeUvHlsl"),
        "kVideoProjectorHlsl": raw_shader("rhi/video_projector_shaders.hpp", "kVideoProjectorHlsl"),
        "kSceneHlsl": raw_shader("rhi/dx12_shaders.cpp", "kSceneHlsl"),
        "kScenePart2Hlsl": raw_shader("rhi/dx12_shaders.cpp", "kScenePart2Hlsl"),
        "kScenePart3Hlsl": raw_shader("rhi/dx12_shaders.cpp", "kScenePart3Hlsl"),
        "kScenePart4Hlsl": raw_shader("rhi/dx12_shaders.cpp", "kScenePart4Hlsl"),
        "kNightSkyHlsl": raw_shader("rhi/night_sky_shader.hpp", "kNightSkyHlsl"),
        "kWaterParticleHlsl": raw_shader("rhi/water_particle_shader.hpp", "kWaterParticleHlsl"),
        "kStarPointsHlsl": raw_shader("rhi/night_sky_shader.hpp", "kStarPointsHlsl"),
        "kMilkyWayBakeHlsl": raw_shader("rhi/night_sky_shader.hpp", "kMilkyWayBakeHlsl"),
    }
    for name, parts in assembly.items():
        rhs = " + ".join((f"std::string({parts[0]})", *parts[1:])) if parts[0].startswith("k") else " + ".join(parts)
        if f"const std::string {name} = {rhs};" not in text:
            raise ValueError(f"Runtime shader source recipe changed for {name}")
        chunks[name] = b"".join(chunks[part] for part in parts)
    return chunks


def make_jobs():
    jobs = {}

    def add(family, source, entry, target=None, deferred=False, flags=SHADER_FLAGS, srcname=b"e3d_dx12"):
        if target is None:
            target = f"{entry.split('_', 1)[0]}_5_1"
        origin = [family]
        job = Job(source, entry, target, flags, srcname, origin, deferred)
        match = jobs.get(job.filename)
        if match is None:
            jobs[job.filename] = job
            return
        if (match.source, match.flags, match.source_name) != (job.source, job.flags, job.source_name):
            raise ValueError(f"Colliding shader key: {job.filename}")
        match.origin.extend(origin)
        match.deferred &= deferred

    source = bindings()
    fragment = (SOURCE / "rhi/dx12_shaders.cpp").read_text("utf-8")
    hits = re.findall(r'compile_hlsl\((\w+_src)\.c_str\(\), "(\w+)", "([vpc]s_5_1)"', fragment)
    expected_core_shaders = 56
    if len(hits) != expected_core_shaders:
        raise ValueError(f"Expected the sealed {expected_core_shaders} core FXC call sites, found {len(hits)}")
    for name, entry, profile in hits:
        fallback = entry in ("vs_volumetric", "ps_volumetric")
        family = "volumetric-fallback" if fallback else f"ShaderPipelineSet:{name}"
        add(family, source[name], entry, profile, deferred=fallback)

    authored = (
        (
            "PMREM",
            source["kSkyCubeUvHlsl"] + raw_shader("render/sky_reflection_atlas.cpp", "kFilterHlsl"),
            ("vs_pmrem", "ps_pmrem_blur", "ps_pmrem_ggx"),
        ),
        (
            "Takram cloud copy",
            raw_shader("render/takram_cloud_cube.cpp", "kCopyShaders"),
            ("vs_cloud_copy", "ps_cloud_copy"),
        ),
        (
            "Takram weather mips",
            raw_shader("render/takram_cloud_resources.cpp", "source"),
            ("vs_weather_mip", "ps_weather_mip"),
        ),
        (
            "Takram cloud shadow",
            raw_shader("render/takram_cloud_media_hlsl.hpp", "kTakramCloudMediaHlsl")
            + raw_shader("render/takram_cloud_shadow.cpp", "kShadowHlsl"),
            ("vs_cloud_shadow", "ps_cloud_shadow"),
        ),
        ("Aurora", raw_shader("render/takram_sky_aurora.cpp", "kAuroraHlsl"), ("vs_aurora", "ps_aurora")),
        (
            "Ocean spectrum",
            raw_shader("render/ocean_spectrum_kernels.hpp", "kOceanSpectrumHlsl"),
            ("cs_ocean_rows", "cs_ocean_columns", "cs_ocean_derivatives", "cs_ocean_mip"),
        ),
        (
            "Water contact",
            raw_shader("render/water_impact_field.cpp", "kImpactHlsl"),
            ("vs_stamp", "ps_stamp", "vs_stencil", "ps_stencil"),
        ),
    )
    for family, text, entries in authored:
        for entry in entries:
            add(family, text, entry)

    for province, pass_names in (
        ("Cloud", ("Ray", "Aerial")),
        ("View", ("Shadow", "ShadowResolve", "Ray", "Resolve", "Aerial")),
    ):
        file = "render/takram_cloud_cube_hlsl.hpp" if province == "Cloud" else "render/takram_cloud_view_hlsl.hpp"
        for name in pass_names:
            for kind, target in (("Vertex", "vs_5_1"), ("Pixel", "ps_5_1")):
                symbol = f"kTakram{province}{name}{kind}Hlsl"
                add(symbol, raw_shader(file, symbol), "main", target)

    lazy = (
        (
            "Ocean foam without reference texture",
            raw_shader("render/ocean_spectrum_kernels.hpp", "kOceanSpectrumHlsl"),
            ("cs_ocean_foam",),
        ),
        (
            "Rain and snow",
            raw_shader("render/precipitation_shaders.hpp", "kPrecipitationHlsl"),
            ("vs_precipitation", "ps_precipitation_main", "ps_precipitation_capture"),
        ),
        (
            "SMAA",
            source["kDisplayHdrHlsl"] + raw_shader("render/smaa_shaders.hpp", "kSmaaHlsl"),
            ("vs_smaa", "ps_smaa_edges", "ps_smaa_weights", "ps_smaa_blend"),
        ),
    )
    for family, text, entries in lazy:
        for entry in entries:
            add(family, text, entry, deferred=True)

    imgui = (NATIVE / "third_party/dear-imgui-1.93.0/backends/imgui_impl_dx12.cpp").read_text("utf-8")
    compact = imgui.replace("\\\n", "")
    for symbol, profile in (("vertexShader", "vs_5_0"), ("pixelShader", "ps_5_0")):
        match = re.search(r"\b" + symbol + r'\s*=\s*"([^"]+)";', compact)
        if not match or "\\" in match[1]:
            raise ValueError(f"Unexpected ImGui HLSL form for {symbol}")
        add(f"ImGui direct {symbol}", match[1].encode("ascii"), "main", profile, flags=0, srcname=None)
    return jobs


def validate_dxbc(blob, requested):
    if len(blob) < 32 or blob[:4] != b"DXBC":
        raise ValueError("Invalid DXBC header")
    size, count = struct.unpack_from("<II", blob, 24)
    if size != len(blob) or count > (size - 32) // 4:
        raise ValueError("Invalid DXBC length or count")
    programs = []
    for offset in struct.unpack_from(f"<{count}I", blob, 32):
        if not 32 + 4 * count <= offset <= size - 8:
            raise ValueError("Invalid DXBC part offset")
        tag, length = struct.unpack_from("<4sI", blob, offset)
        if offset + 8 + length > size:
            raise ValueError("Invalid DXBC part length")
        if tag == b"DXIL":
            raise ValueError("DXIL cannot enter a DXBC cache")
        if tag in (b"SHDR", b"SHEX"):
            if length < 8:
                raise ValueError("Truncated DXBC program")
            programs.append(struct.unpack_from("<I", blob, offset + 8)[0])
    if len(programs) != 1:
        raise ValueError("Expected one SM5 token program")
    token = programs[0]
    prefix = {0: "ps", 1: "vs", 5: "cs"}[token >> 16]
    actual = f"{prefix}_{(token >> 4) & 15}_{token & 15}"
    if actual not in (requested, requested.replace("_5_1", "_5_0")):
        raise ValueError(f"Unexpected SM5 profile {actual}; requested {requested}")
    return actual


class Compiler:
    def __init__(self, path, expected_hash):
        actual_hash = sha256(path.read_bytes()).hexdigest()
        if actual_hash != expected_hash:
            raise ValueError(f"D3DCompiler SHA mismatch: {actual_hash}")
        self.dll = ctypes.WinDLL(str(path), winmode=0x800)
        self.call = self.dll.D3DCompile
        blob_out = ctypes.POINTER(ctypes.c_void_p)
        self.call.argtypes = (
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_uint,
            ctypes.c_uint,
            blob_out,
            blob_out,
        )
        self.call.restype = ctypes.c_long

    @staticmethod
    def take(blob):
        if not blob:
            return b""
        vtable = ctypes.cast(blob, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        try:
            pointer = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)(vtable[3])(blob)
            length = ctypes.WINFUNCTYPE(ctypes.c_size_t, ctypes.c_void_p)(vtable[4])(blob)
            return ctypes.string_at(pointer, length)
        finally:
            ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])(blob)

    def compile(self, job):
        profiles = (job.target, job.target.replace("_5_1", "_5_0"))
        for target in dict.fromkeys(profiles):
            code, messages = ctypes.c_void_p(), ctypes.c_void_p()
            hr = self.call(
                job.source,
                len(job.source),
                job.source_name,
                None,
                None,
                job.entry.encode("ascii"),
                target.encode("ascii"),
                job.flags,
                0,
                ctypes.byref(code),
                ctypes.byref(messages),
            )
            payload, log = self.take(code), self.take(messages)
            if hr >= 0:
                validate_dxbc(payload, target)
                return payload, target
        raise ValueError(f"D3DCompile failed for {job.filename} ({hr & 0xFFFFFFFF:#010x}): {log!r}")
