"""Production entrypoint for 雾白纪 ULTRA (v3 Clean Architecture).

Bootstraps structured logging and delegates directly to `wubaiji.app.main`.
Strictly ZERO `tools/` imports, ZERO PyQt6 imports, ZERO runtime monkey-patching.
"""

from __future__ import annotations

import sys
from pathlib import Path


def _ensure_src_on_path() -> None:
    if getattr(sys, "frozen", False):
        return
    src_dir = str((Path(__file__).resolve().parent / "src").resolve())
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)


def main(argv: list[str] | None = None) -> int:
    _ensure_src_on_path()
    from wubaiji.app import is_stage_request
    from wubaiji.app import main as run_app

    args = sys.argv[1:] if argv is None else argv
    if is_stage_request(args):
        # Godot uses a local result file. Do not bootstrap the desktop logger or Sentry.
        return run_app(args)
    from wubaiji.infrastructure.logging.bootstrap import bootstrap_logging, shutdown_logging

    bootstrap_logging()
    try:
        return run_app(args)
    finally:
        shutdown_logging()


if __name__ == "__main__":
    raise SystemExit(main())
