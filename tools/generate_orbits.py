"""Rebuild the five authored worlds and the custom project globe with python -m tools.generate_orbits."""

from __future__ import annotations

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType

from tools.orbit_boreal import aurora
from tools.orbit_depths import depths
from tools.orbit_scale import add_scale
from tools.orbit_skies import cloud, tide
from tools.orbit_surface import Planet, make_planet
from tools.orbit_survey import survey
from tools.orbit_wilds import ember, forest

BASE = Path(__file__).resolve().parents[1] / "assets" / "worlds" / "orbit"
_PAINTERS = MappingProxyType({"tide": tide, "cloud": cloud, "aurora": aurora, "forest": forest, "ember": ember})
KEYS = tuple(_PAINTERS)
MODELS = (*KEYS, "free")


def build(key: str, size: int = 1024) -> Planet:
    """Bake only the requested world. Smaller maps support fast unit tests."""
    if key == "free":
        model = make_planet(key, depths, size, survey)
        add_scale(model)
        return model
    if key not in _PAINTERS:
        raise ValueError(f"Unknown planet: {key}")
    return make_planet(key, _PAINTERS[key], size)


def export(keys: tuple[str, ...], destination: Path) -> None:
    """Finish the whole batch before replacing any live file on the same volume."""
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".orbit-", dir=destination.parent) as stage:
        for key in keys:
            (Path(stage) / f"{key}.glb").write_bytes(build(key).binary())
        for key in keys:
            source = Path(stage) / f"{key}.glb"
            source.replace(destination / source.name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=MODELS, help="Export one planet instead of the full atlas")
    args = parser.parse_args()
    export((args.only,) if args.only else MODELS, BASE)


if __name__ == "__main__":
    main()
