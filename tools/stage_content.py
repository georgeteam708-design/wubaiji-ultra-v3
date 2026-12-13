"""Build the portable, renderer-only content directory for Godot."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import zlib
from pathlib import Path
from typing import Final

import msgspec

from tools.stage_cap import build as build_cap
from tools.stage_equipment import build as build_equipment
from tools.stage_motion_rig import build as build_motion
from tools.stage_oase_rig import build as build_oase_rig
from tools.stage_rig import build as build_rig
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.godot_stage import export_preview
from wubaiji.infrastructure.world_maps import with_world
from wubaiji.ui.shell._godot_player import studio_routes
from wubaiji.ui.shell.registry import STUDIO_PANEL_SPECS

ROOT: Final = Path(__file__).resolve().parents[1]
# Only these public shows can ship. A project copied into examples for local
# testing must not silently end up in another user's game.
PUBLIC_SHOWS: Final = (
    "to_the_moon_fountain.dmxt",
    "narcissus_moored_in_dreams.dmxt",
    "signal_workshop_pump_branch.dmxt",
    "snezhnaya_grand_fountain.dmxt",
    "waterscreen_arc_cinema.dmxt",
)
JET: Final = "a37cd608d259c9162f51fb4913176581eb42b2d183a252dfb1676bb74eb7f0f3"


def build_studio(content: Path) -> None:
    icons = {
        "construction": "box",
        "arrangement": "music",
        "control": "adjustments",
        "oarsmen": "route",
        "quad": "layout-grid",
        "minimal_studio": "layout",
    }
    icons.update({p.panel_id: p.icon_name for p in STUDIO_PANEL_SPECS})
    source = ROOT / "resources/icons/tabler"
    dest = content / "icons"
    dest.mkdir(exist_ok=True)
    shutil.copy2(source / "LICENSE", dest / "LICENSE")
    for icon in {*icons.values(), "folder-open", "link", "x", "search"}:
        shutil.copy2(source / "outline" / f"{icon}.svg", dest / f"{icon}.svg")
    routes = [{**item, "icon": icons[str(item["id"])]} for item in studio_routes()]
    (content / "studio.json").write_bytes(msgspec.json.encode(routes))


def build(content: Path) -> None:
    """Recreate the demo from an actual show. No device or audio transport is opened."""
    assets = ROOT / "assets"
    content.mkdir(parents=True, exist_ok=True)
    (content / ".gdignore").touch()
    build_equipment(content)
    build_rig(content)
    build_motion(content)
    build_cap(content)
    build_oase_rig(content)
    demo = ROOT / "examples" / PUBLIC_SHOWS[0]
    document = DmxtCodec().decode(demo.read_bytes()).document
    for name in PUBLIC_SHOWS:
        shutil.copy2(demo.parent / name, content / name)
    shutil.copy2(assets / "stage" / "NOTICE.md", content / "NOTICE.md")
    build_studio(content)
    raw = content / "demo.json"
    export_preview(with_world(document, "tide"), raw, project_file=str(demo))
    stage = msgspec.json.decode(raw.read_bytes())
    stage["name"] = stage["name"].split(" (")[0]
    for world in stage["worlds"]:
        world["path"] = f"worlds/{world['key']}.glb"
        if not (assets / "stage" / world["path"]).is_file():
            raise FileNotFoundError(world["path"])
    for model in stage["models"]:
        model["path"] = Path(model["path"]).relative_to(assets / "worlds").as_posix()
    raw.write_bytes(msgspec.json.encode(stage))
    for src in (
        assets / "stage/worlds",
        assets / "stage/skies",
        assets / "worlds/brush",
        assets / "stage/brush",
        assets / "worlds/orbit",
        assets / "brand/fonts",
        assets / "ui_mode_audio/Ambient",
    ):
        target = content / src.name
        target.mkdir(exist_ok=True)
        for f in src.iterdir():
            if f.suffix.lower() not in {".hdr", ".glb", ".otf", ".txt", ".md", ".ogg"} or f.name.startswith(
                "SourceHan"
            ):
                continue
            if f.stat().st_size < 160 and f.suffix in {".hdr", ".glb", ".otf", ".ogg"}:
                raise ValueError(f"git lfs pull required for {f.name}")
            shutil.copy2(f, target / f.name)
    jet = ROOT / f"resources/engine3d/_blobs/{JET}.bin.zlib"
    if hashlib.sha256(zlib.decompress(jet.read_bytes())).hexdigest() != JET:
        raise ValueError("Jet mesh digest mismatch")
    shutil.copy2(jet, content / "jet.bin.zlib")
    sys.stdout.write(f"{len(stage['fixtures'])} emitters, {stage['frame_count']} frames\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "game/content")
    build(parser.parse_args().out)
