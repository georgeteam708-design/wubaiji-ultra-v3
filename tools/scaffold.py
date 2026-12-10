"""One-Command Commercial Feature Scaffolder (`python -m tools.scaffold`).

Generates 100%-compliant canonical skeletons for all 5 Pluggy/UI extension points:
- `panel`: zero-Qt `viewmodel.py` + thin Warm-Ivory `panel.py` (no inline QSS, no raw hex,
  uses `register_simple_panel`) + `ScenarioHarness` headless unit test.
- `effect`: L3.5 `IEffectPlugin` + `@hookimpl` + `ScenarioHarness` unit test.
- `codec`: L3 headless `IFormatCodec` (bytes-in/bytes-out, zero UI dialogs) + unit test.
- `track`: L3.5 `ITrackTypePlugin` + `@hookimpl` + unit test.
- `ai-provider`: L3 `IAIProvider` + `@hookimpl` + unit test.

Every generated file passes `ruff check` (including `C90`), `pyright`, `lint-imports`,
and `tools.quality.check_commercial_gates` out of the box.
"""

from __future__ import annotations

import argparse
import keyword
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from tools.quality.ast_redundancy import REPO_ROOT

SCAFFOLD_KINDS: Final[tuple[str, ...]] = ("panel", "effect", "codec", "track", "ai-provider")
_SNAKE_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]{1,40}$")


@dataclass(frozen=True, slots=True)
class ScaffoldPlanItem:
    """One generated file relative to the output repository root."""

    rel_path: str
    content: str


def validate_snake_name(name: str) -> str:
    """Validate that `name` is a clean, non-keyword Python `snake_case` identifier."""
    cleaned = name.strip()
    if not _SNAKE_NAME_RE.match(cleaned) or keyword.iskeyword(cleaned):
        raise ValueError(
            f"Invalid snake_name {name!r}: expected lowercase snake_case matching "
            r"^[a-z][a-z0-9_]{1,40}$ (non-keyword)"
        )
    return cleaned


def to_pascal_case(snake_name: str) -> str:
    """Convert `my_panel_name` -> `MyPanelName`."""
    return "".join(part.capitalize() for part in snake_name.split("_") if part)


def _plan_panel(name: str, pascal: str, title: str) -> list[ScaffoldPlanItem]:
    init_py = f'''"""Workspace panel package `{name}` (`{title}`)."""
from __future__ import annotations

from typing import Any

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.widgets.common_chrome import register_simple_panel

from .viewmodel import {pascal}ViewModel

{name.upper()}_PANEL_DESCRIPTOR = PanelDescriptor(
    panel_id="{name}",
    title="{title}",
    icon_name="layout-grid",
    default_dock_zone="right",
    supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
    workspace_presets=("arrangement", "control"),
    closable=True,
    singleton=True,
    order=250,
)


def _create_widget(ctx: Any, parent: Any = None) -> Any:
    from .panel import {pascal}Panel

    return {pascal}Panel(ctx=ctx, parent=parent)


def register_panels(registry: Any, ctx: Any) -> tuple[str, ...]:
    """Register the `{name}` panel via `register_simple_panel`."""
    panel_id = register_simple_panel(
        registry,
        {name.upper()}_PANEL_DESCRIPTOR,
        ctx,
        vm_factory={pascal}ViewModel,
        widget_factory=_create_widget,
    )
    return (panel_id,)


__all__ = [
    "{name.upper()}_PANEL_DESCRIPTOR",
    "{pascal}ViewModel",
    "register_panels",
]
'''

    vm_py = f'''"""Pure headless ViewModel for `{name}` panel (STRICTLY ZERO Qt imports)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class {pascal}State:
    """Immutable view snapshot rendered by `{pascal}Panel`."""

    query: str = ""
    item_count: int = 0
    status_text: str = "就绪"


class {pascal}ViewModel:
    """Headless state & command coordinator for `{name}`."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx
        self._state = {pascal}State()

    @property
    def state(self) -> {pascal}State:
        return self._state

    def set_query(self, query: str) -> {pascal}State:
        cleaned = query.strip()
        self._state = {pascal}State(
            query=cleaned,
            item_count=self._state.item_count,
            status_text=f"筛选: {{cleaned}}" if cleaned else "就绪",
        )
        return self._state

    def refresh(self) -> {pascal}State:
        session = getattr(self._ctx, "session", None)
        doc = getattr(session, "document", None)
        count = len(getattr(doc, "fixtures", ())) if doc is not None else 0
        self._state = {pascal}State(
            query=self._state.query,
            item_count=count,
            status_text=f"共 {{count}} 项",
        )
        return self._state


__all__ = ["{pascal}State", "{pascal}ViewModel"]
'''

    panel_py = f'''"""Thin PySide6 View for `{name}` panel (ZERO inline QSS, ZERO raw `#RRGGBB` literals)."""
from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import BadgeLabel, EmptyStateBanner, SearchFilterBar

from .viewmodel import {pascal}ViewModel


class {pascal}Panel(QWidget):
    """Warm-Ivory panel widget delegating all state logic to `{pascal}ViewModel`."""

    def __init__(self, ctx: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = {pascal}ViewModel(ctx)
        set_widget_semantic_props(self, role="panel", repolish=False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self._search = SearchFilterBar("搜索 {title}…", show_count_badge=True, parent=self)
        self._search.text_changed.connect(self._on_query_changed)
        layout.addWidget(self._search)

        self._status_badge = BadgeLabel(self._vm.state.status_text, parent=self)
        layout.addWidget(self._status_badge)

        self._empty = EmptyStateBanner(
            "{title}",
            "使用 ViewModel 状态与 ScenarioHarness 完成业务逻辑开发。",
            parent=self,
        )
        layout.addWidget(self._empty, 1)

        self._footer = QLabel(self._vm.state.status_text, self)
        set_widget_semantic_props(self._footer, role="panel-subtitle", repolish=False)
        layout.addWidget(self._footer)
        self.refresh()

    @property
    def view_model(self) -> {pascal}ViewModel:
        return self._vm

    def _on_query_changed(self, text: str) -> None:
        snap = self._vm.set_query(text)
        self._sync_view(snap.status_text, snap.item_count)

    def refresh(self) -> None:
        snap = self._vm.refresh()
        self._sync_view(snap.status_text, snap.item_count)

    def _sync_view(self, status_text: str, item_count: int) -> None:
        self._search.set_count(item_count)
        self._status_badge.setText(status_text)
        self._footer.setText(status_text)


__all__ = ["{pascal}Panel"]
'''

    test_py = f'''"""Headless Tier-1 unit tests for `{name}` panel ViewModel (ZERO Qt)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.harness import ScenarioHarness  # noqa: E402

from wubaiji.ui.panels.{name} import {name.upper()}_PANEL_DESCRIPTOR, register_panels  # noqa: E402
from wubaiji.ui.panels.{name}.viewmodel import {pascal}ViewModel  # noqa: E402
from wubaiji.ui.shell.registry import WorkspaceRegistry  # noqa: E402


@pytest.mark.unit
def test_{name}_viewmodel_and_registration() -> None:
    with ScenarioHarness() as h:
        vm = {pascal}ViewModel(h.ctx)
        snap = vm.set_query("wave")
        assert snap.query == "wave"
        refreshed = vm.refresh()
        assert refreshed.item_count >= 0

        registry = WorkspaceRegistry()
        registered = register_panels(registry, h.ctx)
        assert registered == ("{name}",)
        assert {name.upper()}_PANEL_DESCRIPTOR.panel_id == "{name}"
'''

    return [
        ScaffoldPlanItem(f"src/wubaiji/ui/panels/{name}/__init__.py", init_py),
        ScaffoldPlanItem(f"src/wubaiji/ui/panels/{name}/viewmodel.py", vm_py),
        ScaffoldPlanItem(f"src/wubaiji/ui/panels/{name}/panel.py", panel_py),
        ScaffoldPlanItem(f"tests/unit/test_{name}_panel_vm.py", test_py),
    ]


def _plan_effect(name: str, pascal: str, title: str) -> list[ScaffoldPlanItem]:
    plugin_py = f'''"""Headless L3.5 Pluggy Effect Plugin `{name}` (ZERO Qt imports)."""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from wubaiji.domain.effects import EffectPresetMeta
from wubaiji.domain.fixtures import FixtureInstance
from wubaiji.ports.registries import EffectEvalContext, IEffectPlugin, hookimpl


class {pascal}EffectPlugin:
    """Canonical `IEffectPlugin` implementation for `{name}`."""

    @property
    def plugin_id(self) -> str:
        return "effect.{name}"

    @property
    def editions(self) -> tuple[str, ...]:
        return ("ultra",)

    def list_presets(self) -> tuple[EffectPresetMeta, ...]:
        return (
            EffectPresetMeta(
                preset_id="{name}_pulse",
                name="{title}",
                category="custom",
                description="Scaffolded headless effect preset `{name}`.",
                channels=("dimmer",),
                tags=("{name}",),
                editions=("ultra",),
            ),
        )

    def evaluate(
        self,
        preset_id: str,
        ctx: EffectEvalContext,
        fixtures: Sequence[FixtureInstance],
    ) -> Mapping[str, Mapping[str, int]]:
        _ = preset_id
        level = round((0.5 + 0.5 * math.sin(ctx.phase * 2.0 * math.pi)) * 255.0)
        clamped = max(0, min(255, level))
        return {{fix.id: {{"dimmer": clamped}} for fix in fixtures}}

    @hookimpl
    def wubaiji_register_effects(self) -> tuple[IEffectPlugin, ...]:
        return (self,)


__all__ = ["{pascal}EffectPlugin"]
'''

    test_py = f'''"""Tier-1 headless unit test for `{pascal}EffectPlugin`."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.harness import ScenarioHarness  # noqa: E402

from wubaiji.domain.fixtures import FixtureInstance  # noqa: E402
from wubaiji.plugins.effects.{name}_plugin import {pascal}EffectPlugin  # noqa: E402
from wubaiji.ports.registries import EffectEvalContext, IEffectPlugin  # noqa: E402


@pytest.mark.unit
def test_{name}_effect_plugin_contract() -> None:
    plugin = {pascal}EffectPlugin()
    assert isinstance(plugin, IEffectPlugin)
    with ScenarioHarness(plugins=(plugin,)) as h:
        assert h.ctx.effects.get_preset("{name}_pulse") is not None
        out = plugin.evaluate(
            "{name}_pulse",
            EffectEvalContext(phase=0.25, time_seconds=1.0),
            (FixtureInstance(id="fx1", def_id="generic", name="FX 1", universe=1, start_channel=1),),
        )
        assert out["fx1"]["dimmer"] == 255
'''

    return [
        ScaffoldPlanItem(f"src/wubaiji/plugins/effects/{name}_plugin.py", plugin_py),
        ScaffoldPlanItem(f"tests/unit/test_{name}_effect_plugin.py", test_py),
    ]


def _plan_codec(name: str, pascal: str, title: str) -> list[ScaffoldPlanItem]:
    codec_py = f'''"""Headless L3 Format Codec `{name}` (bytes-in/bytes-out, ZERO Qt/UI dialogs)."""
from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

import msgspec

from wubaiji.domain.project import ProjectDocument
from wubaiji.ports.registries import (
    CodecDescriptor,
    CodecExportResult,
    CodecImportResult,
    IFormatCodec,
    hookimpl,
)


class {pascal}Codec:
    """Headless `IFormatCodec` implementation for `.{name}` documents."""

    def __init__(self) -> None:
        self._descriptor = CodecDescriptor(
            codec_id="{name}",
            display_name="{title}",
            extensions=(".{name}",),
            can_import=True,
            can_export=True,
            media_type="application/json",
        )

    @property
    def descriptor(self) -> CodecDescriptor:
        return self._descriptor

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool:
        return filename.lower().endswith(".{name}") or header_bytes.lstrip().startswith(b"{{")

    def decode(
        self,
        source: bytes,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        _ = options
        doc = msgspec.json.decode(source, type=ProjectDocument)
        return CodecImportResult(
            document=doc,
            imported_fixtures=len(doc.fixtures),
        )

    def encode(
        self,
        document: ProjectDocument,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        _ = options
        payload = msgspec.json.encode(document)
        return CodecExportResult(
            payload=payload,
            byte_count=len(payload),
            sha256_hex=hashlib.sha256(payload).hexdigest(),
        )

    @hookimpl
    def wubaiji_register_codecs(self) -> tuple[IFormatCodec, ...]:
        return (self,)


__all__ = ["{pascal}Codec"]
'''

    test_py = f'''"""Tier-1 headless roundtrip unit test for `{pascal}Codec`."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.harness import ScenarioHarness  # noqa: E402

from wubaiji.domain.project import ProjectDocument  # noqa: E402
from wubaiji.infrastructure.codecs.{name}_codec import {pascal}Codec  # noqa: E402
from wubaiji.ports.registries import IFormatCodec  # noqa: E402


@pytest.mark.unit
def test_{name}_codec_roundtrip() -> None:
    codec = {pascal}Codec()
    assert isinstance(codec, IFormatCodec)
    with ScenarioHarness(plugins=(codec,)) as h:
        assert h.ctx.codecs.get("{name}") is codec
        exported = codec.encode(ProjectDocument())
        assert exported.byte_count > 0
        imported = codec.decode(exported.payload)
        assert isinstance(imported.document, ProjectDocument)
'''

    return [
        ScaffoldPlanItem(f"src/wubaiji/infrastructure/codecs/{name}_codec.py", codec_py),
        ScaffoldPlanItem(f"tests/unit/test_{name}_codec.py", test_py),
    ]


def _plan_track(name: str, pascal: str, title: str) -> list[ScaffoldPlanItem]:
    track_py = f'''"""Headless L3.5 Timeline Track Type Plugin `{name}` (ZERO Qt imports)."""
from __future__ import annotations

from wubaiji.domain.enums import TrackKind
from wubaiji.domain.timeline import Clip, Track
from wubaiji.ports.registries import ITrackTypePlugin, hookimpl


class {pascal}TrackPlugin:
    """Canonical `ITrackTypePlugin` implementation for custom track `{name}`."""

    @property
    def track_kind(self) -> TrackKind:
        return TrackKind.CUSTOM

    @property
    def custom_kind_id(self) -> str:
        return "{name}"

    @property
    def display_name(self) -> str:
        return "{title}"

    @property
    def supports_dmx_output(self) -> bool:
        return False

    @property
    def supports_move_in_dry(self) -> bool:
        return False

    def create_default_track(self, track_id: str, name: str) -> Track:
        return Track(id=track_id, name=name, kind=TrackKind.CUSTOM, custom_kind_id="{name}")

    def validate_clip(self, track: Track, clip: Clip) -> tuple[str, ...]:
        errors: list[str] = []
        if clip.track_id != track.id:
            errors.append(f"Clip {{clip.id}} track_id mismatch ({{clip.track_id}} != {{track.id}})")
        return tuple(errors)

    @hookimpl
    def wubaiji_register_track_types(self) -> tuple[ITrackTypePlugin, ...]:
        return (self,)


__all__ = ["{pascal}TrackPlugin"]
'''

    test_py = f'''"""Tier-1 headless unit test for `{pascal}TrackPlugin`."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.harness import ScenarioHarness  # noqa: E402

from wubaiji.domain.enums import TrackKind  # noqa: E402
from wubaiji.domain.timeline import Clip  # noqa: E402
from wubaiji.plugins.tracks.{name}_track import {pascal}TrackPlugin  # noqa: E402
from wubaiji.ports.registries import ITrackTypePlugin  # noqa: E402


@pytest.mark.unit
def test_{name}_track_plugin_contract() -> None:
    plugin = {pascal}TrackPlugin()
    assert isinstance(plugin, ITrackTypePlugin)
    with ScenarioHarness(plugins=(plugin,)) as h:
        resolved = h.ctx.track_types.get(TrackKind.CUSTOM, "{name}")
        assert resolved is plugin
        track = plugin.create_default_track("tr_1", "{title}")
        assert plugin.validate_clip(track, Clip(id="c_1", track_id="tr_1")) == ()
'''

    return [
        ScaffoldPlanItem(f"src/wubaiji/plugins/tracks/{name}_track.py", track_py),
        ScaffoldPlanItem(f"tests/unit/test_{name}_track_plugin.py", test_py),
    ]


def _plan_ai_provider(name: str, pascal: str, title: str) -> list[ScaffoldPlanItem]:
    provider_py = f'''"""Headless L3 AI Provider `{name}` (`{title}`, ZERO Qt imports, ZERO `urllib`)."""
from __future__ import annotations

from collections.abc import Callable

from wubaiji.domain.ai import LocalModelManifest
from wubaiji.ports.registries import (
    AICompletionRequest,
    AICompletionResponse,
    IAIProvider,
    hookimpl,
)


class {pascal}AIProvider:
    """Canonical `IAIProvider` adapter skeleton for `{name}`."""

    def __init__(self, *, model: str = "{name}-default", available: bool = True) -> None:
        self._model = model
        self._available = available

    @property
    def provider_id(self) -> str:
        return "{name}"

    @property
    def supports_grammar(self) -> bool:
        return False

    def is_available(self) -> bool:
        return self._available

    def complete(
        self,
        request: AICompletionRequest,
        *,
        on_token: Callable[[str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AICompletionResponse:
        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("{pascal}AIProvider request cancelled")
        content = "{{}}"
        if on_token is not None:
            on_token(content)
        return AICompletionResponse(
            content=content,
            model=request.model or self._model,
            finish_reason="stop",
        )

    def active_local_manifest(self) -> LocalModelManifest | None:
        return None

    @hookimpl
    def wubaiji_register_ai_providers(self) -> tuple[IAIProvider, ...]:
        return (self,)


__all__ = ["{pascal}AIProvider"]
'''

    test_py = f'''"""Tier-1 headless unit test for `{pascal}AIProvider`."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.harness import ScenarioHarness  # noqa: E402

from wubaiji.infrastructure.ai.{name}_provider import {pascal}AIProvider  # noqa: E402
from wubaiji.ports.registries import AICompletionRequest, IAIProvider  # noqa: E402


@pytest.mark.unit
def test_{name}_ai_provider_contract() -> None:
    provider = {pascal}AIProvider()
    assert isinstance(provider, IAIProvider)
    with ScenarioHarness(plugins=(provider,)) as h:
        assert h.ctx.ai_registry.get_provider("{name}") is provider
        resp = provider.complete(AICompletionRequest(messages=({{"role": "user", "content": "ping"}},)))
        assert resp.finish_reason == "stop"
'''

    return [
        ScaffoldPlanItem(f"src/wubaiji/infrastructure/ai/{name}_provider.py", provider_py),
        ScaffoldPlanItem(f"tests/unit/test_{name}_ai_provider.py", test_py),
    ]


def build_scaffold_plan(kind: str, snake_name: str, *, title: str | None = None) -> list[ScaffoldPlanItem]:
    """Compute the deterministic list of files to generate for `(kind, snake_name)`."""
    if kind not in SCAFFOLD_KINDS:
        raise ValueError(f"Unsupported scaffold kind {kind!r}; choose from {', '.join(SCAFFOLD_KINDS)}")
    clean_name = validate_snake_name(snake_name)
    pascal = to_pascal_case(clean_name)
    display = title.strip() if title and title.strip() else pascal

    builders = {
        "panel": _plan_panel,
        "effect": _plan_effect,
        "codec": _plan_codec,
        "track": _plan_track,
        "ai-provider": _plan_ai_provider,
    }
    return builders[kind](clean_name, pascal, display)


def generate_scaffold(
    kind: str,
    snake_name: str,
    *,
    output_root: Path = REPO_ROOT,
    title: str | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> list[Path]:
    """Write all scaffolded files under `output_root` and return their absolute paths."""
    items = build_scaffold_plan(kind, snake_name, title=title)
    written: list[Path] = []
    for item in items:
        target = output_root / item.rel_path
        if target.exists() and not force:
            raise FileExistsError(f"Refusing to overwrite existing file without --force: {target}")
    for item in items:
        target = output_root / item.rel_path
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(item.content, encoding="utf-8")
        written.append(target)
    return written


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.scaffold",
        description="Scaffold a 100%-compliant Wubaiji ULTRA panel, effect, codec, track, or ai-provider.",
    )
    parser.add_argument("kind", choices=SCAFFOLD_KINDS, help="Extension kind to scaffold")
    parser.add_argument("snake_name", help="Lowercase snake_case identifier (e.g. stage_notes)")
    parser.add_argument("--title", type=str, default=None, help="Optional human-readable display title")
    parser.add_argument("--output-root", type=Path, default=REPO_ROOT, help="Target repo root (default: repo root)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing files if present")
    parser.add_argument("--dry-run", action="store_true", help="Print planned files without writing")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(list(argv) if argv is not None else None)
    try:
        paths = generate_scaffold(
            args.kind,
            args.snake_name,
            output_root=args.output_root,
            title=args.title,
            force=bool(args.force),
            dry_run=bool(args.dry_run),
        )
    except (ValueError, FileExistsError) as exc:
        sys.stderr.write(f"Scaffold error: {exc}\n")
        return 2

    prefix = "[dry-run] " if args.dry_run else "[created] "
    for path in paths:
        sys.stdout.write(f"{prefix}{path}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
