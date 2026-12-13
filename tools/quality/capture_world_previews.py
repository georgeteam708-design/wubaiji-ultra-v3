"""Capture the stage settings examples from WB3D on a private Windows desktop.

    python -m tools.quality.capture_world_previews --dll <wubaiji_engine3d.dll>

Requires a hardware DX12 device, production models and pywin32. The simulated
channels go directly into an offline frame. No application shell, network,
project, audio player or output transport is started. PNGs are unscaled
readbacks or exact pixel rectangles cut from them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import traceback
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from wubaiji.application.landscape import LandscapeStroke, center
from wubaiji.domain.dmx import DmxUniverseFrame
from wubaiji.domain.enums import RenderBackendKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure._wb3d_wire import QueryPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost, resolve_engine3d_dll_path
from wubaiji.infrastructure.scene_snapshot import SceneSnapshotSync
from wubaiji.infrastructure.world_environments import apply_world, set_stage_camera
from wubaiji.infrastructure.world_maps import with_world
from wubaiji.infrastructure.world_quality import QUALITY_PRESETS, RENDER_SCALES, WorldQuality, apply_quality
from wubaiji.ports.services import OfflineRenderFrame, OfflineRenderSpec

_ROOT: Final = Path(__file__).resolve().parents[2]
_WORLD: Final = "aurora"
_SIZE: Final = (960, 540)
_STEPS: Final = 28
_DESKTOP: Final = "WBJ_QUALITY_"
type Rect = tuple[int, int, int, int]


def _camera() -> dict[str, Any]:
    return {"target": (0, 5.2, -4), "yaw": 0.0, "pitch": 0.09, "distance": 55.0, "fov_deg": 45.0}


def _scene() -> ProjectDocument:
    doc = with_world(ProjectDocument(), _WORLD)
    for piece, cells in (
        ("village", ((-5, -1),)),
        ("village", ((5, -6),)),
        ("tree", ((-5, 1), (-5, 3))),
        ("bridge", ((5, -5), (5, -2))),
        ("house", ((5, -1),)),
        ("tree", ((5, 0),)),
    ):
        stroke = LandscapeStroke(doc, piece, -0.02)
        for cell in cells:
            stroke.sample(center(cell, -0.02))
        doc = stroke.plan().result
    return doc


def _fountains() -> tuple[list[dict[str, Any]], DmxUniverseFrame]:
    """A static cue in four rings. Only WB3D's fluid simulation advances."""
    jets = []
    channels = bytearray(512)
    for count, rx, rz, height in ((32, 14, 6, 10), (20, 9, 4, 15), (10, 4, 2, 18), (2, 0.9, 0, 22)):
        spec = {
            "channels": [[i, -1, role] for i, role in enumerate(("R", "G", "B", "pump", "motor_x"))],
            "water": {"role": "jet", "height": height, "nozzle_radius_m": 0.085},
        }
        for i in range(count):
            theta = math.tau * i / count
            offset = 5 * len(jets)
            jets.append(
                {
                    "id": f"preview/{len(jets)}",
                    "family": "generic",
                    "universe": 1,
                    "base_offset": offset,
                    "anchor": (rx * math.cos(theta), 0, rz * math.sin(theta) - 4.5),
                    "spec_json": json.dumps(spec),
                }
            )
            rgb = (255, 149, 52) if count in (20, 2) else (44, 183, 255)
            pump = round(216 + 39 * math.cos(4 * theta))
            channels[offset : offset + 5] = bytes((*rgb, pump, 128))
    return jets, DmxUniverseFrame(1, bytes(channels))


def _setup(host: Dx12Render3DHost) -> DmxUniverseFrame:
    if host.backend_kind != RenderBackendKind.DX12_HARDWARE:
        raise RuntimeError("A hardware DX12 adapter is required")
    jets, cue = _fountains()
    send = host.submit_command_fb
    send(Wb3dWireCodec.encode_cmd_configure_scene(token="main", domain_universes=(1,), show_idle=False, fixtures=jets))
    sync = SceneSnapshotSync()
    sync.push(_scene(), project_file=None, token="main", command_id=2, submit=send)
    if sync.issues:
        raise RuntimeError(sync.issues)
    send(
        Wb3dWireCodec.encode_cmd_set_viewport_tools(
            token="main", tool=0, overlays_mask=0, names_visible=False, live_mode=True
        )
    )
    apply_world(host, _WORLD)
    set_stage_camera(host, _camera())
    return cue


def _inspect(host: Dx12Render3DHost, requested: WorldQuality) -> dict[str, Any]:
    raw = host.query_fb(Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_INSPECT))
    reply = Wb3dWireCodec.decode_envelope(raw)
    if not reply.ok:
        raise RuntimeError(reply.error_message)
    state = json.loads(reply.data["json_utf8"])
    assets = state["sceneAssets"]
    if assets["failed"] or assets["loading"] or not assets["models"]:
        raise RuntimeError(assets)
    if state["visibleJets"] != 64 or state["submittedWaterParticles"] <= 0:
        raise RuntimeError("Missing fountains")
    camera, expected = state["camera"], _camera()
    if math.dist(camera["target"], expected["target"]) > 1e-4 or any(
        abs(camera[actual] - expected[field]) > 1e-4
        for actual, field in (("yaw_radians", "yaw"), ("pitch_radians", "pitch"), ("distance", "distance"))
    ):
        raise RuntimeError("The reference camera moved")
    quality, platform = state["quality"], state["intelPlatform"]
    size = tuple(platform["renderResolution"])
    env = state["environmentState"]
    if tuple(platform["outputResolution"]) != _SIZE or not all(size):
        raise RuntimeError("Invalid output surface")
    mode = quality["upscaleMode"]
    if mode != requested.aa and (mode, requested.aa) != ("auto_drs", "auto"):
        raise RuntimeError((requested, quality))
    scale = 0.77 if mode == "fsr1" else requested.scale / 100
    if requested.aa != "auto" and any(abs(n - full * scale) > 1 for n, full in zip(size, _SIZE, strict=True)):
        raise RuntimeError((requested, quality, size))
    if (quality["bloom"], quality["ssrEnabled"], env["reflection"]) != (
        requested.bloom,
        requested.ssr,
        requested.reflection,
    ):
        raise RuntimeError((requested, quality, env["reflection"]))
    return {
        "render": size,
        "mode": mode,
        "backend": quality["upscalerBackend"],
        "settings": requested.to_dict(),
        "particles": state["submittedWaterParticles"],
        "hour": env["hour"],
    }


def _frame(dll: Path, settings: WorldQuality) -> tuple[OfflineRenderFrame, dict[str, Any]]:
    width, height = _SIZE
    host = Dx12Render3DHost(
        dll_path=str(dll), resource_root=str(_ROOT), headless=True, prefer_warp=False, width=width, height=height
    )
    try:
        cue = _setup(host)
        # Offline begin resets both scale and AA. Prime a clean session first,
        # then use the same quality command as the options screen.
        first = OfflineRenderSpec(width=width, height=height, show_seconds=3.25, authored_seconds=3.25)
        frame = host.render_offline_frame(first)
        if not apply_quality(host, settings):
            raise RuntimeError(f"Cannot apply {settings}")
        for i in range(1, _STEPS + 1):
            seconds = 3.25 + i / 16
            spec = OfflineRenderSpec(
                width=width, height=height, frame_index=i, show_seconds=seconds, authored_seconds=seconds
            )
            frame = host.render_offline_frame(spec, (cue,))
        return frame, _inspect(host, settings)
    finally:
        host.close()


def _examples() -> dict[WorldQuality, dict[str, Rect]]:
    full = (0, 0, *_SIZE)
    native = QUALITY_PRESETS["quality"]
    detail = (532, 191, 320, 180)
    scale = (225, 165, 320, 180)
    rows: dict[WorldQuality, dict[str, Rect]] = {settings: {name: full} for name, settings in QUALITY_PRESETS.items()}
    for aa in ("native", "fsr1"):
        rows.setdefault(replace(native, aa=aa), {})[aa] = detail
    for value in RENDER_SCALES:
        rows.setdefault(replace(native, scale=value), {})[f"scale_{value}"] = scale
    for name, rect in (
        ("reflection", (224, 227, 512, 288)),
        # Lamp highlights just above the waterline make the halo visible in both crops.
        ("bloom", (338, 241, 320, 180)),
    ):
        rows[native][name + "_on"] = rect
        rows.setdefault(replace(native, **{name: False}), {})[name + "_off"] = rect
    return rows


def _write_png(frame: OfflineRenderFrame, rect: Rect, out: Path) -> None:
    from PySide6.QtGui import QImage

    source = QImage(frame.pixels, frame.width, frame.height, frame.stride_bytes, QImage.Format.Format_RGBA8888)
    crop = source.copy(*rect).convertToFormat(QImage.Format.Format_RGB888)
    if not crop.save(str(out)) or out.stat().st_size > 1_000_000:
        raise RuntimeError(f"Failed PNG export or size check for {out.name}")
    if QImage(str(out)).convertToFormat(crop.format()) != crop:
        raise RuntimeError("PNG failed lossless readback check")


def _capture(dll: Path, out: Path) -> None:
    import win32api
    import win32service

    desk: Any = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
    if not str(win32service.GetUserObjectInformation(int(desk), 2)).startswith(_DESKTOP):
        raise RuntimeError("Refusing to capture on an interactive desktop")
    size = 0
    hashes: set[bytes] = set()
    for settings, crops in _examples().items():
        frame, info = _frame(dll, settings)
        for name, rect in crops.items():
            target = out / (name + ".png")
            _write_png(frame, rect, target)
            digest = hashlib.sha256(target.read_bytes()).digest()
            if digest in hashes:
                raise RuntimeError(f"No visible setting change for {name}")
            hashes.add(digest)
            size += target.stat().st_size
        with (out / "capture.log").open("a", encoding="utf8") as log:
            print(json.dumps({**info, "rectangles": crops, "frame": frame.sha256_hex}), file=log)
    if size >= 8_000_000:
        raise RuntimeError(f"Previews exceed the 8 MB budget ({size} bytes)")


def _launch(dll: Path, out: Path) -> None:
    import win32api
    import win32con
    import win32event
    import win32process
    import win32security
    import win32service

    name = _DESKTOP + uuid.uuid4().hex
    desktop = win32service.CreateDesktop(name, 0, win32con.GENERIC_ALL, win32security.SECURITY_ATTRIBUTES())
    startup = win32process.STARTUPINFO()
    startup.lpDesktop = name
    cmd = [
        sys.executable,
        "-B",
        "-m",
        "tools.quality.capture_world_previews",
        "--worker",
        "--dll",
        str(dll),
        "--output",
        str(out),
    ]
    env = dict(
        os.environ,
        LOCALAPPDATA=str(out),
        APPDATA=str(out),
        TEMP=str(out),
        TMP=str(out),
        WUBAIJI_ENGINE3D_RESOURCE_ROOT=str(_ROOT),
        WUBAIJI_ENGINE3D_DLL=str(dll),
        QT_QPA_PLATFORM="windows",
    )
    try:
        proc, thread, *_ = win32process.CreateProcess(
            None, subprocess.list2cmdline(cmd), None, None, False, win32con.CREATE_NO_WINDOW, env, str(_ROOT), startup
        )
        win32api.CloseHandle(thread)
        try:
            win32event.WaitForSingleObject(proc, win32event.INFINITE)
            code = win32process.GetExitCodeProcess(proc)
        finally:
            win32api.CloseHandle(proc)
    finally:
        desktop.CloseDesktop()
    log = out / "capture.log"
    if log.is_file():
        sys.stdout.write(log.read_text(encoding="utf8"))
    if code:
        raise RuntimeError(f"DX12 capture exited with status {code}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dll", type=Path)
    parser.add_argument("--output", type=Path, default=_ROOT / "assets/worlds/previews")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Windows DX12 is required")
    dll = Path(args.dll or resolve_engine3d_dll_path()).resolve(strict=True)
    if not dll.is_file():
        parser.error("Specify the local WB3D library with --dll")
    out = args.output.resolve()
    if args.worker:
        try:
            _capture(dll, out)
        except Exception:
            with (out / "capture.log").open("a", encoding="utf8") as log:
                traceback.print_exc(file=log)
            raise
        return
    sys.stdout.write(f"WB3D {hashlib.sha256(dll.read_bytes()).hexdigest()}\n")
    with tempfile.TemporaryDirectory(prefix="wbj-previews-") as tmp:
        staged = Path(tmp)
        _launch(dll, staged)
        out.mkdir(parents=True, exist_ok=True)
        for crops in _examples().values():
            for key in crops:
                filename = key + ".png"
                (out / filename).write_bytes((staged / filename).read_bytes())


if __name__ == "__main__":
    main()
