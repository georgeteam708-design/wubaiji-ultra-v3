"""Pure headless Matrix Slideshow & Pixel Engine ViewModel (ZERO Qt imports)."""

from __future__ import annotations

import math
import random
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import msgspec

from wubaiji.application.commands import get_document_tracks, with_document_tracks
from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    ZERO_UNIVERSE_BYTES,
    DmxFrame,
    DmxMixRequest,
)
from wubaiji.domain.enums import DmxLayerId, MixMode, TrackKind
from wubaiji.domain.fixtures import FixtureInstance
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipMetadata, ClipTiming, Track
from wubaiji.plugins.matrix import (
    PIXEL_MODES,
    SLIDE_ALL_PRESET_NAMES,
    SLIDE_PLAY_MODES,
    SLIDE_PRESET_FAMILIES,
    SLIDE_SUPPORTED_CHANNELS,
    SLIDE_TRANSITION_MODES,
)
from wubaiji.ports.registries import EffectEvalContext

from ._slide_kernels import (
    SLIDE_FAMILY_GENERATORS,
    evaluate_transition,
    generate_builtin_slide,
    register_slide_family,
)

MatrixSourceMode = Literal["slide", "pixel", "media"]
MediaInputKind = Literal["none", "image", "screen_capture", "video"]


@dataclass(frozen=True, slots=True)
class MatrixCell:
    """Mapped fixture cell inside the 2D Matrix grid."""

    fixture_id: str
    gx: float  # normalized [0..1]
    gy: float  # normalized [0..1]
    col: int
    row: int
    wing_index: int = 0
    level: float = 0.0
    rgb: tuple[int, int, int] = (255, 255, 255)


@dataclass(frozen=True, slots=True)
class MatrixSlideStep:
    """Single slide step in the Matrix Slideshow playlist."""

    slide_id: str
    name: str
    levels: tuple[float, ...]
    hold_s: float = 1.0
    transition_s: float = 0.35
    transition_mode: str = "fade"
    on_value: int = 255
    off_value: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.slide_id,
            "name": self.name,
            "levels": list(self.levels),
            "hold_s": self.hold_s,
            "transition_s": self.transition_s,
            "transition_mode": self.transition_mode,
            "on_value": self.on_value,
            "off_value": self.off_value,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> MatrixSlideStep:
        return cls(
            slide_id=str(raw.get("id") or f"slide_{uuid.uuid4().hex[:8]}"),
            name=str(raw.get("name", "Slide") or "Slide"),
            levels=tuple(float(v) for v in (raw.get("levels") or ())),
            hold_s=max(0.05, float(raw.get("hold_s", 1.0))),
            transition_s=max(0.0, float(raw.get("transition_s", 0.35))),
            transition_mode=str(raw.get("transition_mode", "fade") or "fade"),
            on_value=max(0, min(255, int(raw.get("on_value", 255)))),
            off_value=max(0, min(255, int(raw.get("off_value", 0)))),
        )


@dataclass(frozen=True, slots=True)
class PixelModeParams:
    """Editable parameters for the 51 Matrix Pixel modes."""

    speed: float = 1.0
    density: float = 0.5
    threshold: float = 0.25
    amplitude: float = 1.0
    wave_width: float = 0.35
    wave_twist: float = 0.0
    symmetry_mix: float = 0.5
    invert: bool = False
    audio_reactive: bool = False
    bar_dir: str = "bottom_up"
    color_rgb: tuple[int, int, int] = (255, 255, 255)


@dataclass(frozen=True, slots=True)
class MediaInputConfig:
    """Image / video / screen-capture input sampling parameters."""

    kind: MediaInputKind = "none"
    source_path: str = ""
    region_x: int = 0
    region_y: int = 0
    region_w: int = 640
    region_h: int = 360
    capture_fps: float = 30.0
    brightness: float = 0.0
    contrast: float = 1.0
    gamma: float = 1.0
    threshold_lo: float = 0.0
    threshold_hi: float = 1.0
    smooth: float = 0.15
    invert: bool = False


def _build_slide_preset_index() -> dict[str, tuple[str, int]]:
    index: dict[str, tuple[str, int]] = {}
    for fam, names in SLIDE_PRESET_FAMILIES.items():
        for idx, name in enumerate(names):
            index.setdefault(name, (fam, idx))
    for idx, name in enumerate(SLIDE_ALL_PRESET_NAMES):
        index.setdefault(name, ("EXTENDED_PPT_PRESETS", idx))
    return index


_SLIDE_INDEX: dict[str, tuple[str, int]] = _build_slide_preset_index()
_PIXEL_INDEX: dict[str, dict[str, Any]] = {str(m["id"]): dict(m) for m in PIXEL_MODES}


class MatrixSlideshowViewModel:
    """Headless ViewModel for Matrix Grid Mapper, 427 Slides, 51 Pixel Modes, Media Capture & Mixer Output."""

    def __init__(self, ctx: Any = None) -> None:
        self._ctx = ctx
        self.source_mode: MatrixSourceMode = "slide"
        self.channel_type: str = "dimmer"
        self.play_mode: str = "loop"
        self.fps: float = 40.0
        self.wing_count: int = 1
        self.skip_base_order: bool = False
        self.live_output_enabled: bool = False
        self.playing: bool = False
        self.playhead_s: float = 0.0
        self.brush_level: float = 1.0
        self.active_slide_preset: str = SLIDE_ALL_PRESET_NAMES[0]
        self.active_pixel_mode: str = str(PIXEL_MODES[0]["id"])
        self.pixel_params = PixelModeParams()
        self.media_input = MediaInputConfig()
        self.cells: list[MatrixCell] = []
        self.slides: list[MatrixSlideStep] = []
        self.active_slide_index: int = 0
        self.current_levels: list[float] = []
        self._media_levels: list[float] = []
        self._rng = random.Random(42)
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False
        self.rebuild_grid()
        self._load_state_from_doc()
        self._subscribe_ctx()

    def _subscribe_ctx(self) -> None:
        if self._ctx is None:
            return
        session = getattr(self._ctx, "session", None)
        if session is not None and hasattr(session, "subscribe_changes"):
            unsub = session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def _on_session_changed(self, _doc: ProjectDocument) -> None:
        if self._in_self_commit:
            return
        self.rebuild_grid()
        self._load_state_from_doc()
        self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    def add_listener(self, fn: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(fn)

        def _unsub() -> None:
            if fn in self._listeners:
                self._listeners.remove(fn)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def _document(self) -> ProjectDocument:
        session = getattr(self._ctx, "session", None) if self._ctx is not None else None
        if session is not None and hasattr(session, "document"):
            return session.document
        return ProjectDocument()

    def _load_state_from_doc(self) -> None:
        doc = self._document()
        ms = doc.substores.matrix_slideshow_state
        self.fps = max(1.0, float(ms.fps or 40.0))
        if ms.slides:
            self.slides = [MatrixSlideStep.from_dict(row) for row in ms.slides]
            self.active_slide_index = 0
            if ms.active_slide_id:
                for idx, sl in enumerate(self.slides):
                    if sl.slide_id == ms.active_slide_id:
                        self.active_slide_index = idx
                        break
        else:
            self.slides = []
            self.active_slide_index = 0

    # ── Grid Mapper (Fixture <-> (x, y)) ────────────────────────────────────

    def rebuild_grid(self, *, cols: int | None = None) -> list[MatrixCell]:
        doc = self._document()
        fxs = list(doc.fixtures)
        if not fxs:
            self.cells = []
            self.current_levels = []
            self._notify()
            return self.cells
        if not self.skip_base_order:
            fxs.sort(key=lambda f: (round(f.pos_y / 10.0), f.pos_x, f.id))
        xs = [f.pos_x for f in fxs]
        ys = [f.pos_y for f in fxs]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        span_x = max(1e-6, max_x - min_x)
        span_y = max(1e-6, max_y - min_y)
        n = len(fxs)
        grid_cols = max(1, cols if cols is not None else round(math.sqrt(n)))
        grid_rows = max(1, math.ceil(n / grid_cols))
        wings = max(1, int(self.wing_count))
        cells: list[MatrixCell] = []
        for idx, fx in enumerate(fxs):
            gx = 0.5 if max_x == min_x else (fx.pos_x - min_x) / span_x
            gy = 0.5 if max_y == min_y else (fx.pos_y - min_y) / span_y
            col = min(grid_cols - 1, round(gx * max(0, grid_cols - 1))) if max_x != min_x else (idx % grid_cols)
            row = min(grid_rows - 1, round(gy * max(0, grid_rows - 1))) if max_y != min_y else (idx // grid_cols)
            wing = min(wings - 1, int(gx * wings)) if wings > 1 else 0
            prev = self.current_levels[idx] if idx < len(self.current_levels) else 0.0
            cells.append(
                MatrixCell(
                    fixture_id=fx.id,
                    gx=gx,
                    gy=gy,
                    col=col,
                    row=row,
                    wing_index=wing,
                    level=prev,
                    rgb=self.pixel_params.color_rgb,
                )
            )
        self.cells = cells
        if len(self.current_levels) != len(cells):
            self.current_levels = [0.0] * len(cells)
        self._notify()
        return self.cells

    def cell_for_fixture(self, fixture_id: str) -> MatrixCell | None:
        return next((c for c in self.cells if c.fixture_id == fixture_id), None)

    def fixture_at_grid(self, col: int, row: int) -> MatrixCell | None:
        return next((c for c in self.cells if c.col == col and c.row == row), None)

    def set_cell_level(self, index: int, level: float) -> None:
        if not 0 <= index < len(self.cells):
            return
        v = max(0.0, min(1.0, float(level)))
        self.current_levels[index] = v
        c = self.cells[index]
        self.cells[index] = MatrixCell(
            fixture_id=c.fixture_id,
            gx=c.gx,
            gy=c.gy,
            col=c.col,
            row=c.row,
            wing_index=c.wing_index,
            level=v,
            rgb=c.rgb,
        )
        if self.slides and 0 <= self.active_slide_index < len(self.slides):
            sl = self.slides[self.active_slide_index]
            lvls = list(sl.levels) if len(sl.levels) == len(self.cells) else list(self.current_levels)
            lvls[index] = v
            self.slides[self.active_slide_index] = MatrixSlideStep(
                slide_id=sl.slide_id,
                name=sl.name,
                levels=tuple(lvls),
                hold_s=sl.hold_s,
                transition_s=sl.transition_s,
                transition_mode=sl.transition_mode,
                on_value=sl.on_value,
                off_value=sl.off_value,
            )
        self._sync_mixer_if_live()
        self._notify()

    # ── Dynamic Plugin Dispatch: 427 Slide Presets & 51 Pixel Modes ─────────

    def list_slide_families(self) -> tuple[str, ...]:
        return tuple(SLIDE_PRESET_FAMILIES.keys())

    def list_slide_presets(self, *, family: str = "", query: str = "") -> tuple[str, ...]:
        base_seq = SLIDE_PRESET_FAMILIES.get(family, SLIDE_ALL_PRESET_NAMES) if family else SLIDE_ALL_PRESET_NAMES
        names: list[str] = list(base_seq)
        # Dynamic plugin registry extension if ctx.effects publishes matrix_slide presets
        effects = getattr(self._ctx, "effects", None) if self._ctx is not None else None
        if effects is not None and hasattr(effects, "search_presets"):
            for meta in effects.search_presets(query, kind="matrix_slide"):
                if meta.name not in names:
                    names.append(meta.name)
        q = query.strip().lower()
        if q:
            names = [n for n in names if q in n.lower()]
        return tuple(names)

    def list_pixel_modes(self, *, audio_only: bool | None = None, query: str = "") -> tuple[dict[str, Any], ...]:
        modes = [dict(m) for m in PIXEL_MODES]
        effects = getattr(self._ctx, "effects", None) if self._ctx is not None else None
        if effects is not None and hasattr(effects, "search_presets"):
            for meta in effects.search_presets(query, kind="matrix_pixel"):
                if meta.preset_id not in _PIXEL_INDEX:
                    modes.append(
                        {"id": meta.preset_id, "const": meta.preset_id.upper(), "is_audio": "audio" in meta.tags}
                    )
        if audio_only is not None:
            modes = [m for m in modes if bool(m["is_audio"]) is audio_only]
        q = query.strip().lower()
        if q:
            modes = [m for m in modes if q in str(m["id"]).lower() or q in str(m["const"]).lower()]
        return tuple(modes)

    def generate_slides_from_preset(self, preset_name: str, *, step_count: int = 8) -> list[MatrixSlideStep]:
        """Generate a slide sequence for any of the 427 Slide presets via plugin dispatch."""
        self.active_slide_preset = preset_name
        family, variant = _SLIDE_INDEX.get(preset_name, ("EXTENDED_PPT_PRESETS", 0))
        gen_fn = SLIDE_FAMILY_GENERATORS.get(family, generate_builtin_slide)
        n = max(1, len(self.cells))
        steps = max(2, int(step_count))
        generated: list[MatrixSlideStep] = []
        for s in range(steps):
            phase = s / float(steps)
            lvls = gen_fn(n, phase, variant)
            generated.append(
                MatrixSlideStep(
                    slide_id=f"slide_{uuid.uuid4().hex[:8]}",
                    name=f"{preset_name} #{s + 1}",
                    levels=tuple(max(0.0, min(1.0, float(v))) for v in lvls),
                    hold_s=0.45,
                    transition_s=0.25,
                )
            )
        self.slides = generated
        self.active_slide_index = 0
        self.current_levels = list(generated[0].levels[: len(self.cells)])
        self._apply_levels_to_cells()
        self._sync_mixer_if_live()
        self._notify()
        return generated

    def select_pixel_mode(self, mode_id: str) -> bool:
        if mode_id not in _PIXEL_INDEX:
            effects = getattr(self._ctx, "effects", None) if self._ctx is not None else None
            if effects is None or effects.get_preset(mode_id) is None:
                return False
        self.active_pixel_mode = mode_id
        self.source_mode = "pixel"
        info = _PIXEL_INDEX.get(mode_id, {})
        if "is_audio" in info:
            self.pixel_params = PixelModeParams(
                speed=self.pixel_params.speed,
                density=self.pixel_params.density,
                threshold=self.pixel_params.threshold,
                amplitude=self.pixel_params.amplitude,
                wave_width=self.pixel_params.wave_width,
                wave_twist=self.pixel_params.wave_twist,
                symmetry_mix=self.pixel_params.symmetry_mix,
                invert=self.pixel_params.invert,
                audio_reactive=bool(info["is_audio"]),
                bar_dir=self.pixel_params.bar_dir,
                color_rgb=self.pixel_params.color_rgb,
            )
        self.evaluate_pixel_frame(self.playhead_s)
        return True

    def evaluate_pixel_frame(self, time_s: float, *, audio_bands: Sequence[float] = ()) -> list[float]:
        """Evaluate the active pixel mode via plugin dispatch or pure procedural kernel."""
        n = len(self.cells)
        if n == 0:
            self.current_levels = []
            return []
        effects = getattr(self._ctx, "effects", None) if self._ctx is not None else None
        has_plugin_preset = (
            effects is not None
            and hasattr(effects, "get_preset")
            and effects.get_preset(self.active_pixel_mode) is not None
        )
        if has_plugin_preset and effects is not None:
            # Delegate to registered plugin when present
            fxs = self._document().fixtures
            eval_ctx = EffectEvalContext(
                phase=(time_s * self.pixel_params.speed) % 1.0,
                time_seconds=time_s,
                bpm=self._document().metadata.bpm,
                params={"density": self.pixel_params.density, "threshold": self.pixel_params.threshold},
                audio_bands=tuple(audio_bands),
            )
            plugin = getattr(effects, "get_plugin_for_preset", lambda _id: None)(self.active_pixel_mode)
            if plugin is not None:
                res = plugin.evaluate(self.active_pixel_mode, eval_ctx, fxs)
                lvls = [res.get(c.fixture_id, {}).get(self.channel_type, 0) / 255.0 for c in self.cells]
                self.current_levels = lvls
                self._apply_levels_to_cells()
                self._sync_mixer_if_live()
                return lvls

        # Deterministic pure-Python spatial/audio rasterizer keyed by mode index
        mode_keys = list(_PIXEL_INDEX.keys())
        m_idx = mode_keys.index(self.active_pixel_mode) if self.active_pixel_mode in mode_keys else 0
        is_audio = bool(_PIXEL_INDEX.get(self.active_pixel_mode, {}).get("is_audio", False))
        p = self.pixel_params
        t = time_s * max(0.05, p.speed)
        bands = list(audio_bands) if audio_bands else [0.5 + 0.4 * math.sin(t * 2.0 + k) for k in range(8)]
        lvls: list[float] = []
        for idx, cell in enumerate(self.cells):
            if is_audio:
                b_idx = min(len(bands) - 1, int(cell.gx * len(bands)))
                energy = max(0.0, min(1.0, bands[b_idx] * p.amplitude))
                axis = (1.0 - cell.gy) if p.bar_dir == "bottom_up" else cell.gy
                val = 1.0 if energy >= axis else max(0.0, 1.0 - (axis - energy) * 4.0)
            else:
                freq = 1.0 + (m_idx % 5) * 0.5
                ang = (m_idx % 6) * 0.52
                proj = cell.gx * math.cos(ang) + cell.gy * math.sin(ang)
                wave = 0.5 + 0.5 * math.sin(2.0 * math.pi * (proj * freq - t) + idx * p.wave_twist)
                sym = 0.5 + 0.5 * math.cos(2.0 * math.pi * (math.hypot(cell.gx - 0.5, cell.gy - 0.5) * freq - t))
                val = (1.0 - p.symmetry_mix) * wave + p.symmetry_mix * sym
                if val < p.threshold:
                    val = 0.0
                val = max(0.0, min(1.0, val * p.amplitude))
            if p.invert:
                val = 1.0 - val
            lvls.append(val)
        self.current_levels = lvls
        self._apply_levels_to_cells()
        self._sync_mixer_if_live()
        self._notify()
        return lvls

    # ── Slide Playlist Sequencing & Media Sampling ──────────────────────────

    def notify_changed(self) -> None:
        """Publicly notify subscribed views to repaint or resynchronize."""
        self._notify()

    def select_slide(self, index: int) -> bool:
        """Select slide `index`, project its levels onto cells, sync mixer, and notify views."""
        if not 0 <= index < len(self.slides):
            return False
        self.active_slide_index = index
        sl = self.slides[index]
        n = len(self.cells)
        lvls = list(sl.levels[:n])
        if len(lvls) < n:
            lvls.extend([0.0] * (n - len(lvls)))
        self.current_levels = lvls
        self._apply_levels_to_cells()
        self._sync_mixer_if_live()
        self._notify()
        return True

    def update_slide_timing(
        self,
        index: int,
        *,
        hold_s: float,
        transition_s: float,
        transition_mode: str,
    ) -> bool:
        """Update timing and transition mode for slide `index` and notify listeners."""
        if not 0 <= index < len(self.slides):
            return False
        sl = self.slides[index]
        self.slides[index] = MatrixSlideStep(
            slide_id=sl.slide_id,
            name=sl.name,
            levels=sl.levels,
            hold_s=max(0.05, float(hold_s)),
            transition_s=max(0.0, float(transition_s)),
            transition_mode=transition_mode or "fade",
            on_value=sl.on_value,
            off_value=sl.off_value,
        )
        self._notify()
        return True

    def add_slide(self, name: str = "New Slide", levels: Sequence[float] | None = None) -> MatrixSlideStep:
        n = len(self.cells)
        lvls = tuple(float(v) for v in levels[:n]) if levels is not None else tuple([0.0] * n)
        if len(lvls) < n:
            lvls = lvls + (0.0,) * (n - len(lvls))
        sl = MatrixSlideStep(slide_id=f"slide_{uuid.uuid4().hex[:8]}", name=name, levels=lvls)
        self.slides.append(sl)
        self.active_slide_index = len(self.slides) - 1
        self.current_levels = list(sl.levels)
        self._apply_levels_to_cells()
        self._notify()
        return sl

    def remove_slide(self, index: int) -> None:
        if 0 <= index < len(self.slides):
            self.slides.pop(index)
            if self.slides:
                self.active_slide_index = min(self.active_slide_index, len(self.slides) - 1)
                sl = self.slides[self.active_slide_index]
                n = len(self.cells)
                self.current_levels = list(sl.levels[:n]) + [0.0] * max(0, n - len(sl.levels))
            else:
                self.active_slide_index = 0
                self.current_levels = [0.0] * len(self.cells)
            self._apply_levels_to_cells()
            self._sync_mixer_if_live()
            self._notify()

    def move_slide(self, from_idx: int, to_idx: int) -> None:
        if not (0 <= from_idx < len(self.slides) and 0 <= to_idx < len(self.slides)):
            return
        item = self.slides.pop(from_idx)
        self.slides.insert(to_idx, item)
        self.active_slide_index = to_idx
        self._notify()

    def sample_media_buffer(self, width: int, height: int, rgb_pixels: Sequence[tuple[int, int, int]]) -> list[float]:
        """Sample an external image / screen-capture RGB buffer onto the fixture grid."""
        if width <= 0 or height <= 0 or not rgb_pixels or not self.cells:
            return [0.0] * len(self.cells)
        cfg = self.media_input
        lvls: list[float] = []
        for cell in self.cells:
            px = min(width - 1, max(0, round(cell.gx * (width - 1))))
            py = min(height - 1, max(0, round(cell.gy * (height - 1))))
            r, g, b = rgb_pixels[py * width + px]
            luma = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
            adj = ((luma - 0.5) * cfg.contrast + 0.5) + cfg.brightness
            adj = max(0.0, min(1.0, adj)) ** max(0.1, cfg.gamma)
            if adj < cfg.threshold_lo:
                adj = 0.0
            elif adj > cfg.threshold_hi:
                adj = 1.0
            if cfg.invert:
                adj = 1.0 - adj
            lvls.append(adj)
        self._media_levels = lvls
        self.current_levels = list(lvls)
        self._apply_levels_to_cells()
        self._sync_mixer_if_live()
        self._notify()
        return lvls

    def step(self, dt_s: float, *, audio_bands: Sequence[float] = ()) -> list[float]:
        self.playhead_s += max(0.0, float(dt_s))
        if self.source_mode == "pixel":
            return self.evaluate_pixel_frame(self.playhead_s, audio_bands=audio_bands)
        if self.source_mode == "media":
            return list(self._media_levels or self.current_levels)
        # Slide playlist sequencing
        if not self.slides:
            return list(self.current_levels)
        total_dur = sum(max(0.05, s.hold_s + s.transition_s) for s in self.slides)
        if total_dur <= 0.0:
            return list(self.current_levels)
        t = self.playhead_s
        if self.play_mode == "loop":
            t = t % total_dur
        elif self.play_mode == "pingpong" and total_dur > 0.0:
            cycle = t % (2.0 * total_dur)
            t = cycle if cycle <= total_dur else (2.0 * total_dur - cycle)
        elif self.play_mode == "once":
            t = min(t, total_dur)
        acc = 0.0
        coords = [(c.gx, c.gy) for c in self.cells]
        n = len(self.cells)
        for idx, sl in enumerate(self.slides):
            seg = max(0.05, sl.hold_s + sl.transition_s)
            if t <= acc + seg or idx == len(self.slides) - 1:
                local = max(0.0, t - acc)
                self.active_slide_index = idx
                nxt = self.slides[(idx + 1) % len(self.slides)]
                if local <= sl.hold_s or sl.transition_s <= 0.0:
                    lvls = list(sl.levels[:n])
                else:
                    u = (local - sl.hold_s) / sl.transition_s
                    lvls = evaluate_transition(sl.levels[:n], nxt.levels[:n], u, sl.transition_mode, coords)
                self.current_levels = lvls
                self._apply_levels_to_cells()
                self._sync_mixer_if_live()
                self._notify()
                return lvls
            acc += seg
        return list(self.current_levels)

    def apply_levels_to_cells(self) -> None:
        self._apply_levels_to_cells()

    def _apply_levels_to_cells(self) -> None:
        updated: list[MatrixCell] = []
        for idx, c in enumerate(self.cells):
            lvl = self.current_levels[idx] if idx < len(self.current_levels) else 0.0
            updated.append(
                MatrixCell(
                    fixture_id=c.fixture_id,
                    gx=c.gx,
                    gy=c.gy,
                    col=c.col,
                    row=c.row,
                    wing_index=c.wing_index,
                    level=lvl,
                    rgb=self.pixel_params.color_rgb,
                )
            )
        self.cells = updated

    # ── Live DMX Output via ctx.mixer (`matrix` / `matrix_audio` layers) ────

    def active_mixer_layer(self) -> DmxLayerId:
        if self.source_mode == "pixel" and self.pixel_params.audio_reactive:
            return DmxLayerId.MATRIX_AUDIO
        return DmxLayerId.MATRIX

    def set_live_output(self, enabled: bool) -> None:
        self.live_output_enabled = bool(enabled)
        if not self.live_output_enabled:
            self._clear_mixer_layers()
        else:
            self.push_to_mixer()
        self._notify()

    def _clear_mixer_layers(self) -> None:
        mixer = getattr(self._ctx, "mixer", None) if self._ctx is not None else None
        if mixer is not None and hasattr(mixer, "clear_layer"):
            mixer.clear_layer(DmxLayerId.MATRIX)
            mixer.clear_layer(DmxLayerId.MATRIX_AUDIO)

    def _sync_mixer_if_live(self) -> None:
        if self.live_output_enabled:
            self.push_to_mixer()

    def push_to_mixer(self) -> None:
        mixer = getattr(self._ctx, "mixer", None) if self._ctx is not None else None
        if mixer is None or not hasattr(mixer, "submit_layer"):
            return
        doc = self._document()
        fmap = {fx.id: fx for fx in doc.fixtures}
        profiles = {p.id: p for p in doc.fixture_profiles}
        by_uni_ch: dict[int, bytearray] = {}
        by_uni_mask: dict[int, bytearray] = {}
        for idx, cell in enumerate(self.cells):
            fx = fmap.get(cell.fixture_id)
            if fx is None:
                continue
            lvl = self.current_levels[idx] if idx < len(self.current_levels) else 0.0
            val = max(0, min(255, round(lvl * 255.0)))
            ch_offset = self._channel_offset_for_fixture(fx, profiles)
            addr = fx.start_channel - 1 + ch_offset
            if not 0 <= addr < DMX_CHANNELS_PER_UNIVERSE:
                continue
            buf = by_uni_ch.setdefault(fx.universe, bytearray(ZERO_UNIVERSE_BYTES))
            mask = by_uni_mask.setdefault(fx.universe, bytearray(DMX_CHANNELS_PER_UNIVERSE))
            buf[addr] = val
            mask[addr] = 1

        layer = self.active_mixer_layer()
        inactive = DmxLayerId.MATRIX if layer == DmxLayerId.MATRIX_AUDIO else DmxLayerId.MATRIX_AUDIO
        if hasattr(mixer, "clear_layer"):
            mixer.clear_layer(inactive)
        mix_mode = MixMode.HTP if layer == DmxLayerId.MATRIX_AUDIO else MixMode.DIRECT
        for uni, buf in by_uni_ch.items():
            mixer.submit_layer(
                DmxMixRequest(
                    layer=layer,
                    universe=uni,
                    channels=bytes(buf),
                    active_mask=bytes(by_uni_mask[uni]),
                    mix_mode=mix_mode,
                    source_id="matrix_panel",
                )
            )

    def _channel_offset_for_fixture(self, fx: FixtureInstance, profiles: Mapping[str, Any]) -> int:
        prof = profiles.get(fx.def_id)
        if prof is not None and getattr(prof, "channels", None):
            for idx, ch in enumerate(prof.channels):
                if ch.lower() == self.channel_type.lower():
                    return idx
        return 0

    # ── Bake to Timeline ────────────────────────────────────────────────────

    def bake_to_timeline(
        self,
        *,
        start_time_s: float = 0.0,
        duration_s: float = 4.0,
        track_id: str = "",
    ) -> Clip | None:
        if not self.cells:
            return None
        doc = self._document()
        fmap = {fx.id: fx for fx in doc.fixtures}
        profiles = {p.id: p for p in doc.fixture_profiles}
        rate = max(1.0, float(self.fps))
        dur = max(0.2, float(duration_s))
        n_frames = max(2, round(dur * rate))
        dt = dur / float(n_frames - 1)
        primary_uni = doc.fixtures[0].universe if doc.fixtures else 1
        saved_t = self.playhead_s
        was_live = self.live_output_enabled
        self.live_output_enabled = False
        self.playhead_s = 0.0
        frames: list[DmxFrame] = []
        for f_idx in range(n_frames):
            lvls = self.step(dt if f_idx > 0 else 0.0)
            buf = bytearray(ZERO_UNIVERSE_BYTES)
            for c_idx, cell in enumerate(self.cells):
                fx = fmap.get(cell.fixture_id)
                if fx is None or fx.universe != primary_uni:
                    continue
                addr = fx.start_channel - 1 + self._channel_offset_for_fixture(fx, profiles)
                if 0 <= addr < DMX_CHANNELS_PER_UNIVERSE:
                    v = lvls[c_idx] if c_idx < len(lvls) else 0.0
                    buf[addr] = max(0, min(255, round(v * 255.0)))
            frames.append(DmxFrame(universe=primary_uni, timestamp=f_idx * dt, data=bytes(buf)))
        self.playhead_s = saved_t
        self.live_output_enabled = was_live

        existing_tracks = get_document_tracks(doc)
        target_track = (
            next((t for t in existing_tracks if t.id == track_id), None)
            if track_id
            else next((t for t in existing_tracks if t.kind == TrackKind.DMX), None)
        )
        if target_track is None:
            target_track = Track(id=f"trk_{uuid.uuid4().hex[:8]}", name="Matrix Track", kind=TrackKind.DMX)
            tracks = (*existing_tracks, target_track)
        else:
            tracks = existing_tracks

        label = f"Matrix:{self.active_pixel_mode if self.source_mode == 'pixel' else self.active_slide_preset}"
        clip = Clip(
            id=f"clip_{uuid.uuid4().hex[:8]}",
            track_id=target_track.id,
            frames=tuple(frames),
            clip_universes=(primary_uni,),
            timing=ClipTiming(start_time=float(start_time_s), duration=dur, source_duration=dur),
            metadata=ClipMetadata(label=label),
        )
        new_tracks = tuple(
            msgspec.structs.replace(t, clips=(*t.clips, clip)) if t.id == target_track.id else t for t in tracks
        )
        ms_doc = msgspec.structs.replace(
            doc.substores.matrix_slideshow_state,
            slides=tuple(s.to_dict() for s in self.slides),
            active_slide_id=self.slides[self.active_slide_index].slide_id if self.slides else "",
            audio_mode="reactive" if self.pixel_params.audio_reactive else "none",
            fps=self.fps,
        )
        new_sub = msgspec.structs.replace(doc.substores, matrix_slideshow_state=ms_doc)
        new_doc = msgspec.structs.replace(with_document_tracks(doc, new_tracks), substores=new_sub)
        session = getattr(self._ctx, "session", None) if self._ctx is not None else None
        if session is not None and hasattr(session, "replace_document"):
            self._in_self_commit = True
            try:
                session.replace_document(new_doc, label=f"Bake {label}", record_undo=True)
            finally:
                self._in_self_commit = False
        self._notify()
        return clip


__all__ = [
    "PIXEL_MODES",
    "SLIDE_ALL_PRESET_NAMES",
    "SLIDE_PLAY_MODES",
    "SLIDE_PRESET_FAMILIES",
    "SLIDE_SUPPORTED_CHANNELS",
    "SLIDE_TRANSITION_MODES",
    "MatrixCell",
    "MatrixSlideStep",
    "MatrixSlideshowViewModel",
    "MatrixSourceMode",
    "MediaInputConfig",
    "MediaInputKind",
    "PixelModeParams",
    "evaluate_transition",
    "register_slide_family",
]
