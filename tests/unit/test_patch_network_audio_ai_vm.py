"""Tier-1 headless unit tests for Patch, Network/Monitor, Linker, Audio, AI ViewModels & Dialog Catalog.

Strictly `@pytest.mark.unit` — ZERO QApplication instantiation, ZERO hardware/network/disk dependency.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from wubaiji.domain.ai import (
    AIModeRequest,
    AIPlanProposal,
    AIPlanStep,
    LocalModelManifest,
    PolicyDecision,
)
from wubaiji.domain.audio import AudioFeatures, MusicStructureEvent
from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    ZERO_UNIVERSE_BYTES,
    DmxMixRequest,
    DmxUniverseFrame,
)
from wubaiji.domain.enums import (
    DmxLayerId,
    DmxProtocol,
    InterlockState,
    PolicyOutcome,
)
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import DocumentSnapshotRef, ProjectDocument
from wubaiji.ports.fakes import FakeAudioEngine, FakeDmxTransport, FakeEventBus, FakeSettingsStore
from wubaiji.ports.registries import IPanelDescriptor
from wubaiji.ui.dialogs.catalog import (
    DIALOG_REGISTRY,
    LEGACY_DIALOG_DISPOSITION,
)
from wubaiji.ui.panels.ai.viewmodel import AIViewModel
from wubaiji.ui.panels.audio.viewmodel import (
    AudioBridgeViewModel,
    AudioModDrawViewModel,
    AudioSourceMode,
    AudioSourceViewModel,
    CurveSamplePoint,
    simplify_curve_points,
)
from wubaiji.ui.panels.linker.viewmodel import (
    LINK_PRESETS,
    SELFMAP_PRESETS,
    LinkerViewModel,
)
from wubaiji.ui.panels.network.viewmodel import (
    MonitorSnapshotMode,
    MonitorViewModel,
    NetworkViewModel,
    apply_grand_master_byte,
    compute_directed_broadcast,
    compute_level_histogram,
    sacn_multicast_ip,
)
from wubaiji.ui.panels.patch.viewmodel import (
    ChannelControllerViewModel,
    FixtureGroupViewModel,
    PatchViewModel,
    compute_renumber_plan,
    suggest_start_channel,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
UI_ROOT = REPO_ROOT / "src" / "wubaiji" / "ui"


class _FakeSession:
    def __init__(self, doc: ProjectDocument | None = None) -> None:
        self._doc = doc or ProjectDocument()
        self.history: list[tuple[ProjectDocument, str]] = []

    @property
    def document(self) -> ProjectDocument:
        return self._doc

    def replace_document(
        self,
        document: ProjectDocument,
        *,
        label: str = "",
        record_undo: bool = True,
        bump_patch_rev: bool = False,
    ) -> ProjectDocument:
        if record_undo:
            self.history.append((self._doc, label))
            self._doc = document.with_bumped_revision(bump_patch=bump_patch_rev)
        else:
            self._doc = document
        return self._doc


class _FakeUndo:
    def __init__(self, session: _FakeSession) -> None:
        self._session = session

    def can_undo(self) -> bool:
        return len(self._session.history) > 0

    def undo(self, _current: ProjectDocument) -> tuple[ProjectDocument, DocumentSnapshotRef] | None:
        if not self._session.history:
            return None
        prev_doc, label = self._session.history.pop()
        return prev_doc, DocumentSnapshotRef(snapshot_id="snap", revision=prev_doc.revision, label=label)


class _FakeMixer:
    def __init__(self) -> None:
        self.interlock_state = InterlockState.DISARMED
        self.gm = 1.0
        self.layers: dict[tuple[DmxLayerId, int], DmxMixRequest] = {}
        self.virtual_override: dict[int, bytes] = {}

    def grand_master(self) -> float:
        return self.gm

    def set_grand_master(self, gain: float) -> None:
        self.gm = gain

    def arm_interlock(self) -> None:
        self.interlock_state = InterlockState.ARMED

    def disarm_interlock(self) -> None:
        self.interlock_state = InterlockState.DISARMED

    def reset_interlock(self) -> None:
        self.interlock_state = InterlockState.ARMED

    def trigger_blackout(self, _reason: str = "") -> None:
        self.interlock_state = InterlockState.BLACKOUT

    def submit_layer(self, request: DmxMixRequest) -> None:
        self.layers[(request.layer, request.universe)] = request

    def clear_layer(self, layer: DmxLayerId, universe: int | None = None) -> None:
        for k in list(self.layers):
            if k[0] == layer and (universe is None or k[1] == universe):
                del self.layers[k]

    def mix_universe(self, universe: int) -> DmxUniverseFrame:
        buf = self.virtual_override.get(universe, ZERO_UNIVERSE_BYTES)
        return DmxUniverseFrame(universe=universe, channels=buf)

    def snapshot_universe(self, universe: int) -> DmxUniverseFrame | None:
        virt = self.mix_universe(universe).channels
        if self.interlock_state == InterlockState.BLACKOUT:
            return DmxUniverseFrame(universe=universe, channels=ZERO_UNIVERSE_BYTES)
        phys = bytes(apply_grand_master_byte(b, self.gm) for b in virt)
        return DmxUniverseFrame(universe=universe, channels=phys)


class _FakeWorkspaceRegistry:
    def __init__(self) -> None:
        self.panels: dict[str, IPanelDescriptor] = {}

    def register_panel(self, panel: IPanelDescriptor) -> None:
        self.panels[panel.descriptor.panel_id] = panel


class _FakeAIProvider:
    def __init__(self, pid: str = "local_qwen4", manifest: LocalModelManifest | None = None) -> None:
        self._pid = pid
        self._manifest = manifest

    @property
    def provider_id(self) -> str:
        return self._pid

    @property
    def supports_grammar(self) -> bool:
        return True

    def is_available(self) -> bool:
        return True

    def active_local_manifest(self) -> LocalModelManifest | None:
        return self._manifest


class _FakeAIRegistry:
    def __init__(self, providers: Sequence[Any]) -> None:
        self._providers = list(providers)

    def list_providers(self) -> tuple[Any, ...]:
        return tuple(self._providers)


class _FakeAIService:
    def __init__(self, manifest: LocalModelManifest | None = None) -> None:
        self._manifest = manifest

    def evaluate_policy(self, action: str, _args: Mapping[str, Any]) -> PolicyDecision:
        return PolicyDecision(decision_id="d1", action=action, outcome=PolicyOutcome.ALLOW, reason="ok")

    def run_mode(
        self,
        request: AIModeRequest,
        _doc: ProjectDocument,
        *,
        provider_id: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AIPlanProposal:
        _ = is_cancelled
        return AIPlanProposal(
            proposal_id="p1",
            request_id=request.request_id,
            mode_id=request.mode_id,
            summary=f"[{provider_id}] {request.prompt}",
            steps=(AIPlanStep(step_id="s1", action="clip_post_refine", summary="refine"),),
        )

    def active_local_model(self) -> LocalModelManifest | None:
        return self._manifest


def _imported_roots(tree: ast.AST) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def _referenced_identifiers(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names


@pytest.mark.unit
def test_viewmodels_strictly_zero_qt_and_no_forbidden_imports() -> None:
    owned_panels = ("patch", "network", "linker", "audio", "ai")
    vm_files = [UI_ROOT / "panels" / name / "viewmodel.py" for name in owned_panels]
    for p in vm_files:
        assert p.is_file(), f"Missing ViewModel: {p}"
    forbidden = {"PySide6", "PyQt6", "pyqtgraph", "QtWebEngine", "urllib", "http"}
    for path in vm_files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        leaked = _imported_roots(tree) & forbidden
        assert not leaked, f"{path}: forbidden {sorted(leaked)}"

    all_ui_files = list((UI_ROOT / "panels").rglob("*.py")) + list((UI_ROOT / "dialogs").rglob("*.py"))
    owned_ui_files = [p for p in all_ui_files if "dialogs" in p.parts or any(name in p.parts for name in owned_panels)]
    forbidden_ui_modules = {"PyQt6", "pyqtgraph", "http", "urllib"}
    banned_ids = {"QGraphicsView", "QtWebEngine", "processEvents"}
    for path in owned_ui_files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        leaked_mods = _imported_roots(tree) & forbidden_ui_modules
        assert not leaked_mods, f"{path}: {sorted(leaked_mods)}"
        leaked_ids = _referenced_identifiers(tree) & banned_ids
        assert not leaked_ids, f"{path}: {sorted(leaked_ids)}"
    assert "PyQt6" not in sys.modules


@pytest.mark.unit
def test_single_source_catalogs_and_clean_theme_discipline() -> None:
    from wubaiji.infrastructure.video import pyav_exporter
    from wubaiji.plugins import engines
    from wubaiji.ui.dialogs import video_export

    assert LINK_PRESETS is engines.LINK_PRESETS
    assert SELFMAP_PRESETS is engines.SELFMAP_PRESETS
    assert video_export.RESOLUTION_PRESETS is pyav_exporter.RESOLUTION_PRESET_CHOICES
    assert video_export.FPS_PRESETS is pyav_exporter.FPS_PRESET_CHOICES
    assert video_export.CODEC_PRESETS is pyav_exporter.CODEC_PRESET_CHOICES

    stylesheet_text = (UI_ROOT / "theme" / "stylesheet.py").read_text(encoding="utf-8")
    defined_roles = set(re.findall(r'role="([^"]+)"', stylesheet_text))
    owned_dirs = [UI_ROOT / "dialogs", *(UI_ROOT / "panels" / d for d in ("network", "patch", "linker", "audio", "ai"))]
    hex_re = re.compile(r"#[0-9a-fA-F]{6}\b")
    role_re = re.compile(r'role="([^"]+)"')
    for d in owned_dirs:
        for path in sorted(d.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            assert ".setStyleSheet(" not in text, f"Inline setStyleSheet in {path}"
            assert not hex_re.search(text), f"Hardcoded hex literal in {path}"
            assert len(text.splitlines()) <= 900, f"Oversized file >900 LOC: {path}"
            for role in role_re.findall(text):
                assert role in defined_roles, f"Orphan role={role!r} in {path}"


@pytest.mark.unit
def test_patch_vm_scales_to_11382_fixtures_and_groups_and_controller() -> None:
    prof = FixtureProfile(
        id="fountain_4ch",
        name="喷泉四通道",
        channel_count=4,
        channels=("dimmer", "r", "g", "b"),
    )
    # Construct 11,382 fixtures across universes (parity with 至冬7.0 scale)
    fixtures: list[FixtureInstance] = []
    for i in range(11_382):
        uni = (i // 128) + 1
        ch = (i % 128) * 4 + 1
        fixtures.append(
            FixtureInstance(id=f"fx_{i}", def_id="fountain_4ch", name=f"Jet {i}", universe=uni, start_channel=ch)
        )
    doc = ProjectDocument(fixture_profiles=(prof,), fixtures=tuple(fixtures))
    session = _FakeSession(doc)
    vm = PatchViewModel(session=session)

    rows, conflicts = vm.build_rows()
    assert len(rows) == 11_382
    assert conflicts == []
    assert suggest_start_channel(doc.fixtures, {"fountain_4ch": prof}, 1, 4) is None
    assert suggest_start_channel(doc.fixtures, {"fountain_4ch": prof}, 90, 4) == 1

    # Add conflicting fixture and verify detection + renumber fix
    added = vm.add_fixtures("fountain_4ch", count=2, universe=1, start_channel=1)
    rows2, conflicts2 = vm.build_rows()
    assert len(rows2) == 11_384
    assert len(conflicts2) >= 2

    plan = compute_renumber_plan(added, {"fountain_4ch": prof}, start_universe=200, start_channel=1)
    assert plan[added[0].id] == (200, 1)
    assert plan[added[1].id] == (200, 5)
    assert vm.renumber_fixtures([a.id for a in added], start_universe=200, start_channel=1) == 2

    # FixtureGroup & LogicalDevice management
    grp_vm = FixtureGroupViewModel(session=session)
    grp = grp_vm.create_group("主池", ["fx_0", "fx_1"])
    assert len(grp_vm.list_groups()) == 1
    assert grp_vm.select_group(grp.id) == ("fx_0", "fx_1")
    dev = grp_vm.create_logical_device("摇摆喷头包", ["fx_0", "fx_1"], kind="package", control_mode="merged")
    assert dev.kind == "package"
    assert len(grp_vm.list_logical_devices()) == 1

    # Direct 512-channel controller
    mixer = _FakeMixer()
    ctrl_vm = ChannelControllerViewModel(mixer=mixer)
    ctrl_vm.set_universe(3)
    ctrl_vm.set_channel(12, 200)
    assert ctrl_vm.get_channel(12) == 200
    assert mixer.layers[(DmxLayerId.TESTER, 3)].channels[11] == 200
    ctrl_vm.release_all()
    assert (DmxLayerId.TESTER, 3) not in mixer.layers


@pytest.mark.unit
def test_network_and_monitor_vm_artnet_sacn_gm_histogram_interlock() -> None:
    doc = ProjectDocument(
        fixtures=(
            FixtureInstance(id="f1", name="F1", universe=1, start_channel=1),
            FixtureInstance(id="f2", name="F2", universe=5, start_channel=1),
        )
    )
    session = _FakeSession(doc)
    mixer = _FakeMixer()
    transport = FakeDmxTransport()
    net_vm = NetworkViewModel(session=session, mixer=mixer, transport=transport)

    assert [r.universe for r in net_vm.routes] == [1, 5]
    assert sacn_multicast_ip(5) == "239.255.0.5"
    assert sacn_multicast_ip(258) == "239.255.1.2"
    assert compute_directed_broadcast("192.168.10.42", 24) == "192.168.10.255"

    net_vm.update_network_config(protocol=DmxProtocol.SACN, output_mode="multicast", sacn_priority=120)
    assert net_vm.routes[1].target_ip == "239.255.0.5"
    assert net_vm.routes[1].port == 5568
    net_vm.set_sntc_preview_clock(True, ip="127.0.0.1", port=8405, fps=60)
    assert net_vm.sntc_enabled is True
    assert net_vm.sntc_target == ("127.0.0.1", 8405, 60)

    net_vm.arm_interlock()
    assert net_vm.interlock_state() == InterlockState.ARMED
    net_vm.trigger_blackout("test")
    assert net_vm.interlock_state() == InterlockState.BLACKOUT
    net_vm.reset_interlock()
    assert net_vm.interlock_state() == InterlockState.ARMED

    # Monitor pre-GM vs post-GM + QLC+ half-up rounding + histogram
    mon_vm = MonitorViewModel(mixer=mixer, session=session)
    buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    buf[0] = 77
    buf[1] = 255
    mixer.virtual_override[1] = bytes(buf)
    mixer.set_grand_master(0.5)
    mon_vm.set_peak_hold_enabled(True)
    mon_vm.set_channel_owners({1: ("programmer", "fader_1")})

    virt = mon_vm.refresh_from_mixer()
    assert virt[0] == 77
    mon_vm.set_snapshot_mode(MonitorSnapshotMode.PHYSICAL_POST_GM)
    phys = mon_vm.active_values()
    assert phys[0] == 39  # floor(77 * 0.5 + 0.5)
    assert phys[1] == 128

    owner = mon_vm.channel_owner_info(1)
    assert owner.virtual_value == 77
    assert owner.physical_value == 39
    assert owner.owner_layer == "programmer"

    hist = compute_level_histogram(phys, bins=16)
    assert sum(hist) == DMX_CHANNELS_PER_UNIVERSE


@pytest.mark.unit
def test_linker_all_40_presets_and_12_selfmap_presets() -> None:
    manifest_path = REPO_ROOT / "golden_baselines" / "feature_ui_parity_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tl = manifest["track_linker_and_modifier_studio"]
    assert len(LINK_PRESETS) == len(tl["builtin_link_presets"]) == 40
    assert len(SELFMAP_PRESETS) == len(tl["builtin_selfmap_presets"]) == 12
    assert len({p.id for p in LINK_PRESETS}) == 40
    assert len({p.id for p in SELFMAP_PRESETS}) == 12

    session = _FakeSession()
    vm = LinkerViewModel(session=session)
    for preset in LINK_PRESETS:
        out = vm.evaluate_link_preview(preset.id, 128.0)
        assert 0.0 <= out <= 255.0
    for sm_preset in SELFMAP_PRESETS:
        outs = vm.evaluate_selfmap_preview(sm_preset.id, [0.0, 128.0, 255.0])
        assert len(outs) == 3
        assert all(0.0 <= v <= 255.0 for v in outs)

    rule = vm.add_link_rule("pump_light_track", group_label="主水池")
    assert len(vm.list_link_rules()) == 1
    assert vm.toggle_link_rule(rule.id, False) is True
    assert vm.list_link_rules()[0].enabled is False
    assert vm.remove_link_rule(rule.id) is True


@pytest.mark.unit
def test_audio_source_bridge_and_freehand_draw_vm() -> None:
    audio = FakeAudioEngine(
        features=AudioFeatures(
            bpm=128.0,
            beat_times=(0.0, 0.46875, 0.9375, 1.40625),
            duration=12.0,
        )
    )
    events = FakeEventBus()
    session = _FakeSession()
    src_vm = AudioSourceViewModel(audio_engine=audio, session=session, events=events)
    src_vm.set_wasapi_loopback(True)
    assert src_vm.mode == AudioSourceMode.WASAPI_LOOPBACK
    assert src_vm.load_audio_file("demo.wav") > 0.0
    feats = src_vm.analyze_beat_this()
    assert feats is not None
    assert src_vm.bpm == 128.0
    assert src_vm.beat_grid is not None
    src_vm.ingest_structure_event(MusicStructureEvent(rms=0.5, peak=0.8, bpm=128.0, section_label="chorus"))
    assert src_vm.section_label == "chorus"

    bridge_vm = AudioBridgeViewModel(session=session)
    bridge_vm.set_domain_enabled("lighting", True)
    r = bridge_vm.add_band_route(band_index=1, target_domain="lighting", gain=1.5)
    t = bridge_vm.add_onset_trigger(instrument="kick", target_domain="pump", action="pulse")
    m = bridge_vm.add_modulation_rule(kind="accent", source="beat_strength", wet=0.8)
    assert len(bridge_vm.list_band_routes("lighting")) == 1
    assert len(bridge_vm.list_onset_triggers("pump")) == 1
    assert len(bridge_vm.list_modulation_rules()) == 1
    assert bridge_vm.remove_band_route(r.route_id) is True
    assert bridge_vm.remove_onset_trigger(t.trigger_id) is True
    assert bridge_vm.remove_modulation_rule(m.id) is True

    draw_vm = AudioModDrawViewModel(session=session)
    draw_vm.begin_stroke(0.0, 0.0)
    draw_vm.extend_stroke(0.5, 0.5)
    draw_vm.extend_stroke(1.0, 1.0)
    pts = draw_vm.end_stroke()
    assert len(pts) >= 2
    assert abs(draw_vm.sample_curve(0.5) - 0.5) < 0.05
    assert draw_vm.undo() is True
    assert draw_vm.redo() is True
    saved = draw_vm.commit_to_document()
    assert saved is not None
    assert saved.enabled is True
    assert (
        len(simplify_curve_points([CurveSamplePoint(0.0, 0.0), CurveSamplePoint(0.5, 0.5), CurveSamplePoint(1.0, 1.0)]))
        == 2
    )


@pytest.mark.unit
def test_ai_vm_pluggable_providers_sha256_policy_and_micro_sculpt(tmp_path: Path) -> None:
    weight = tmp_path / "qwen4.gguf"
    server = tmp_path / "llama-server.exe"
    weight.write_bytes(b"weights")
    server.write_bytes(b"server")
    (tmp_path / "manifest.json").write_text("{}", encoding="utf-8")

    manifest = LocalModelManifest(
        identity="Qwen4-35B-A3B-UD-IQ4_XS",
        label="Qwen4 35B-A3B Vulkan",
        context_tokens=16384,
        server_path=str(server),
        server_sha256=hashlib.sha256(b"server").hexdigest(),
        weight_path=str(weight),
        weight_sha256=hashlib.sha256(b"weights").hexdigest(),
        mtp_enabled=True,
    )
    registry = _FakeAIRegistry([_FakeAIProvider("local_qwen4", manifest), _FakeAIProvider("deepseek")])
    session = _FakeSession()
    undo = _FakeUndo(session)
    ai_vm = AIViewModel(
        ai_registry=registry,
        ai_service=_FakeAIService(manifest),
        session=session,
        undo=undo,
        settings=FakeSettingsStore(),
    )

    ai_vm.set_context_tokens(16384)
    status = ai_vm.refresh_bundle_status(custom_home=str(tmp_path))
    assert status.manifest_present is True
    assert status.weight_sha256_ok is True
    assert status.server_sha256_ok is True
    assert "16K · q8_0" in status.summary

    custom_opt = ai_vm.configure_custom_endpoint("http://localhost:11434/v1", "my-custom-llm", "sk-test")
    assert custom_opt.is_custom is True
    assert any(p.provider_id == "custom_openai" for p in ai_vm.list_providers())

    # Vetoed full-song choreography must be denied
    veto_msg = ai_vm.submit_prompt("auto choreograph whole song", mode_id="full_song_auto_choreography")
    assert veto_msg.tool_audits[0].decision.outcome == PolicyOutcome.DENY

    # Valid vertical-precision prompt + PolicyGate audit + rollback
    ok_msg = ai_vm.submit_prompt("smooth dimmer fade", mode_id="clip_post_refine")
    assert ok_msg.tool_audits[0].decision.outcome == PolicyOutcome.ALLOW
    assert ai_vm.rollback_audit_entry(ok_msg.tool_audits[0].entry_id) is True

    # Micro-sculpt Enter commit vs Esc revert
    ai_vm.begin_micro_sculpt(["fx_1"], "clip_1")
    session.replace_document(session.document, label="temp edit", record_undo=False)
    assert ai_vm.cancel_micro_sculpt() is True
    assert session.document.revision == 0  # reverted to baseline without polluting undo

    ai_vm.begin_micro_sculpt(["fx_1"], "clip_1")
    ai_vm.preview_micro_sculpt("boost 10%")
    assert ai_vm.commit_micro_sculpt() is True
    assert len(session.history) == 1


@pytest.mark.unit
def test_register_panels_and_dialog_catalog_parity() -> None:
    from wubaiji.ui.panels.ai import register_panels as reg_ai
    from wubaiji.ui.panels.audio import register_panels as reg_audio
    from wubaiji.ui.panels.linker import register_panels as reg_linker
    from wubaiji.ui.panels.network import register_panels as reg_network
    from wubaiji.ui.panels.patch import register_panels as reg_patch

    registry = _FakeWorkspaceRegistry()
    reg_patch(registry, None)
    reg_network(registry, None)
    reg_linker(registry, None)
    reg_audio(registry, None)
    reg_ai(registry, None)

    expected_panel_ids = {
        "patch",
        "fixture_groups",
        "channel_controller",
        "network",
        "monitor",
        "processor",
        "audio_mod_draw",
        "audio_mod_editor",
        "ai_chat",
    }
    assert expected_panel_ids.issubset(set(registry.panels.keys()))
    for pid in expected_panel_ids:
        entry = registry.panels[pid]
        assert isinstance(entry, IPanelDescriptor)
        assert entry.descriptor.panel_id == pid

    # Dialog catalog + 51 legacy QDialog parity coverage
    assert {
        "task_progress",
        "video_export",
        "settings",
        "codec_import",
        "codec_export",
        "environment_3d",
        "safety_interlock",
        "hydraulic_network",
        "fixture_profile",
        "about_licenses",
    }.issubset(set(DIALOG_REGISTRY.keys()))
    manifest = json.loads(
        (REPO_ROOT / "golden_baselines" / "feature_ui_parity_manifest.json").read_text(encoding="utf-8")
    )
    manifest_dialogs = {d["class_name"] for d in manifest["menus_toolbars_shortcuts_dialogs"]["live_dialogs"]}
    assert manifest_dialogs == set(LEGACY_DIALOG_DISPOSITION.keys())
