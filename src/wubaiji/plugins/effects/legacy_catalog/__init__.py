"""Modular pluggable catalog of all 1,060 live legacy effect presets (zero Qt, zero singletons)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from wubaiji.plugins.effects.legacy_catalog._audio_true import (
    AudioEffectRuntime,
    AudioEffectState,
    AudioRead,
    build_audio_true_presets,
)
from wubaiji.plugins.effects.legacy_catalog._audit import (
    LIVE_CATEGORY_COUNTS,
    LIVE_PRESET_COUNT,
    RETIRED_PRESET_COUNT,
    RETIRED_PRESET_IDS,
)
from wubaiji.plugins.effects.legacy_catalog._base import (
    EffectFrame,
    EffectPreset,
    LegacyComputeFn,
    LegacyFamilyEffectPlugin,
    ParamSpec,
)
from wubaiji.plugins.effects.legacy_catalog._core_builtins import build_core_builtin_presets
from wubaiji.plugins.effects.legacy_catalog._curated_builder import build_curated_presets
from wubaiji.plugins.effects.legacy_catalog._curated_fam import build_curated_fam_presets
from wubaiji.plugins.effects.legacy_catalog._lattice_patterns import build_lattice_sequence_presets
from wubaiji.plugins.effects.legacy_catalog._matrix_v29 import MatrixV29StateStore, build_matrix_v29_presets
from wubaiji.plugins.effects.legacy_catalog._motor_mech import build_motor_mech_presets
from wubaiji.plugins.effects.legacy_catalog._music_kernels import MusicHistoryState, build_music_presets
from wubaiji.plugins.effects.legacy_catalog._r8_families import build_r8_presets
from wubaiji.plugins.effects.legacy_catalog._v22_v24_v33 import build_v22_v24_v33_presets
from wubaiji.plugins.effects.legacy_catalog._v25_v27_v31 import build_v25_v27_v31_presets
from wubaiji.plugins.effects.legacy_catalog._v26_v28_v30 import build_v26_v28_v30_presets
from wubaiji.plugins.effects.legacy_catalog._v35 import build_v35_presets
from wubaiji.ports.registries import IEffectPlugin, hookimpl


def create_legacy_preset_plugins(
    *,
    matrix_store: MatrixV29StateStore | None = None,
    audio_runtime: AudioEffectRuntime | None = None,
    music_state: MusicHistoryState | None = None,
) -> tuple[LegacyFamilyEffectPlugin, ...]:
    """Create fresh, stateful-per-instance family effect plugins covering all 1,060 live legacy presets."""
    m_store = matrix_store if matrix_store is not None else MatrixV29StateStore()
    a_runtime = audio_runtime if audio_runtime is not None else AudioEffectRuntime()
    m_state = music_state if music_state is not None else MusicHistoryState()

    families: tuple[tuple[str, Callable[[], list[tuple[EffectPreset, LegacyComputeFn]]]], ...] = (
        ("legacy_core", build_core_builtin_presets),
        ("legacy_v22_v24_v33", build_v22_v24_v33_presets),
        ("legacy_lattice_v23", build_lattice_sequence_presets),
        ("legacy_v25_v27_v31", build_v25_v27_v31_presets),
        ("legacy_v26_v28_v30", build_v26_v28_v30_presets),
        ("legacy_matrix_v29", lambda: build_matrix_v29_presets(store=m_store)),
        ("legacy_v35", build_v35_presets),
        ("legacy_curated", build_curated_presets),
        ("legacy_curated_fam", build_curated_fam_presets),
        ("legacy_r8", build_r8_presets),
        ("legacy_motor_mech", build_motor_mech_presets),
        ("legacy_audio_true", build_audio_true_presets),
        ("legacy_music_r189", build_music_presets),
    )

    # Deduplicate by final registration order so no two plugins advertise colliding preset IDs.
    final_winner: dict[str, str] = {}
    built_by_family: dict[str, list[tuple[EffectPreset, LegacyComputeFn]]] = {}
    for fam_id, builder in families:
        items = [(p, fn) for p, fn in builder() if p.id not in RETIRED_PRESET_IDS]
        built_by_family[fam_id] = items
        for p, _fn in items:
            final_winner[p.id] = fam_id

    plugins: list[LegacyFamilyEffectPlugin] = []
    for fam_id, _builder in families:
        owned = [(p, fn) for p, fn in built_by_family[fam_id] if final_winner.get(p.id) == fam_id]
        if owned:
            plugins.append(LegacyFamilyEffectPlugin(fam_id, owned, editions=("std", "lab")))
    del a_runtime, m_state
    return tuple(plugins)


class BuiltinLegacyPresetsPlugin:
    """Pluggy plugin exposing `builtin_legacy_presets` family effect plugins (`wubaiji_register_effects`)."""

    plugin_id: Final[str] = "builtin_legacy_presets"

    def __init__(
        self,
        *,
        matrix_store: MatrixV29StateStore | None = None,
        audio_runtime: AudioEffectRuntime | None = None,
        music_state: MusicHistoryState | None = None,
    ) -> None:
        self._plugins: tuple[IEffectPlugin, ...] = create_legacy_preset_plugins(
            matrix_store=matrix_store,
            audio_runtime=audio_runtime,
            music_state=music_state,
        )

    @hookimpl
    def wubaiji_register_effects(self) -> tuple[IEffectPlugin, ...]:
        """Return all modular legacy effect family plugins."""
        return self._plugins


__all__ = [
    "LIVE_CATEGORY_COUNTS",
    "LIVE_PRESET_COUNT",
    "RETIRED_PRESET_COUNT",
    "RETIRED_PRESET_IDS",
    "AudioEffectRuntime",
    "AudioEffectState",
    "AudioRead",
    "BuiltinLegacyPresetsPlugin",
    "EffectFrame",
    "EffectPreset",
    "LegacyComputeFn",
    "LegacyFamilyEffectPlugin",
    "MatrixV29StateStore",
    "MusicHistoryState",
    "ParamSpec",
    "create_legacy_preset_plugins",
]
