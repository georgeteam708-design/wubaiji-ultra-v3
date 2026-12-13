"""Pure headless ViewModel for 3D Stage Objects, Library & Properties panels (ZERO Qt)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

import msgspec

from wubaiji.application.commands import get_document_tracks
from wubaiji.domain.enums import TrackKind, Visual3DMode
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile, resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.scene_snapshot import import_model

from ._selection import scene_selection
from .catalog import (
    AUXILIARY_BY_KEY,
    AUXILIARY_COMPONENTS,
    FAMILY_ICON_MAP,
    FAMILY_LABELS,
    FAMILY_SHELF_MAP,
    AuxiliaryComponentCard,
    Scene3DDeviceCard,
    load_builtin_device_cards,
)
from .transforms import Scene3DTransformView, apply_transform, read_transform
from .world_builder import UnknownProfileError, WorldBuilder, library_profiles, plan_addresses

LIGHTING_SOURCES: Final[tuple[tuple[str, str], ...]] = (
    ("legacy_compat", "旧版兼容"),
    ("physical_sky", "物理天空 HDR"),
    ("night_stage", "夜间舞台暗场"),
)

QUALITY_PRESETS: Final[tuple[tuple[str, str], ...]] = (
    ("manual", "手动"),
    ("fast", "极速预览"),
    ("balanced", "平衡画质"),
    ("cinematic", "影视精渲"),
)

OBJECT_FILTER_CATEGORIES: Final[tuple[tuple[str, str], ...]] = (
    ("all", "所有对象"),
    ("environment", "环境与水面"),
    ("fixture", "喷泉与灯具"),
    ("camera", "机位与运镜"),
    ("visual", "投影与特效"),
    ("group", "设备组与样条"),
)

_VISUAL_TRACK_LABELS: Final[dict[TrackKind, tuple[str, str]]] = {
    TrackKind.CAMERA: ("3D 摄像头轨", "camera"),
    TrackKind.CAMERA_SWITCHER: ("切机位轨", "camera"),
    TrackKind.VIDEO: ("视频投影轨", "visual"),
    TrackKind.LASER_PREVIEW: ("激光预览轨", "visual"),
    TrackKind.FIREWORK: ("烟火燃放轨", "visual"),
    TrackKind.DRONE: ("无人机编队轨", "visual"),
}


@dataclass(frozen=True, slots=True)
class Scene3DObjectRow:
    """Flattened 3D hierarchy entry for environment, fixtures, groups, splines & visual assets."""

    item_id: str
    kind: str  # environment | water | camera | fixture | group | spline | asset | visual_track
    label: str
    detail: str
    selected: bool = False
    type_label: str = ""
    visible: bool = True
    locked: bool = False
    icon_name: str = "cube"
    filter_group: str = "fixture"
    is_model: bool = False


@dataclass(frozen=True, slots=True)
class Scene3DEnvironmentView:
    """Structured Warm-Ivory scene, lighting, quality & water settings projection."""

    lighting_source: str = "legacy_compat"
    quality_preset: str = "manual"
    max_width_px: int = 4096
    max_height_px: int = 4096
    refresh_hz: int = 120
    solar_hour: float = 10.5
    water_y_m: float = -0.02
    hdr_preview: bool = True
    visual_mode: Visual3DMode = Visual3DMode.FANTASY_AAA
    soft_kuwahara: bool = False
    cloud_cover: float = 0.45
    clouds_enabled: bool = True
    cloud_coverage_bias: float = 0.0
    cloud_altitude_km: float = 1.4
    wave_scale: float = 1.0
    aerial: bool = True
    aerial_distance_m: float = 4200.0
    reflection_enabled: bool = True


class Scene3DViewModel:
    """Headless ViewModel backing `scene3d_objects`, `scene3d_library`, and `scene3d_properties`."""

    def __init__(self, ctx: Any = None) -> None:
        self._ctx = ctx
        self._session = getattr(ctx, "session", None)
        self._selection = scene_selection(ctx)
        self._effects = getattr(ctx, "effects", None)
        self._render3d = getattr(ctx, "render3d", None) or getattr(ctx, "render_3d", None)
        self._hidden_ids = self._selection.hidden
        self._locked_ids = self._selection.locked
        self._listeners: list[tuple[Callable[[], None], bool | None]] = []
        self._unsubs = [self._selection.subscribe(self._notify)]

    def close(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    def dispose(self) -> None:
        self.close()

    def subscribe(self, fn: Callable[[], None]) -> Callable[[], None]:
        return self._listen(fn, None)

    def subscribe_selection(self, fn: Callable[[], None]) -> Callable[[], None]:
        return self._listen(fn, True)

    def subscribe_hierarchy(self, fn: Callable[[], None]) -> Callable[[], None]:
        return self._listen(fn, False)

    def _listen(self, fn: Callable[[], None], selection: bool | None) -> Callable[[], None]:
        entry = (fn, selection)
        self._listeners.append(entry)

        def _unsub() -> None:
            if entry in self._listeners:
                self._listeners.remove(entry)

        return _unsub

    def _notify(self, selection: bool = False) -> None:
        for fn, kind in tuple(self._listeners):
            if kind is None or kind == selection:
                fn()

    def _doc(self) -> ProjectDocument:
        if self._session is not None and hasattr(self._session, "document"):
            doc = self._session.document
            if isinstance(doc, ProjectDocument):
                return doc
        return ProjectDocument()

    def _replace_doc(self, new_doc: ProjectDocument, *, label: str, bump_patch_rev: bool = False) -> None:
        if self._session is not None and hasattr(self._session, "replace_document"):
            self._session.replace_document(
                new_doc,
                label=label,
                record_undo=True,
                bump_patch_rev=bump_patch_rev,
            )
        else:
            self._notify()

    def selected_fixture_ids(self) -> tuple[str, ...]:
        return self._selection.fixtures

    def select_fixtures(self, fixture_ids: Sequence[str]) -> None:
        self._selection.select(fixture_ids, fixtures=True)

    def selected_asset_ids(self) -> tuple[str, ...]:
        return self._selection.assets

    def select_assets(self, asset_ids: Sequence[str]) -> None:
        self._selection.select(asset_ids)

    @property
    def active_item_id(self) -> str:
        ids = self._selection.fixtures or self._selection.assets
        return ids[0] if ids else self._selection.item

    def set_active_item(self, item_id: str) -> None:
        env = self._doc().substores.engine3d_state
        if item_id and any(
            r.get("id") == item_id for rows in (env.scene_assets, env.virtual_fill_points) for r in rows
        ):
            self.select_assets((item_id,))
        else:
            self._selection.select((), item=item_id)

    def toggle_visibility(self, item_id: str) -> bool:
        self.toggle_items((item_id,), lock=False)
        return item_id not in self._hidden_ids

    def toggle_lock(self, item_id: str) -> bool:
        self.toggle_items((item_id,), lock=True)
        return item_id in self._locked_ids

    def toggle_items(self, ids: Sequence[str], *, lock: bool) -> None:
        """Publish one hierarchy/inspector refresh for the entire selection."""
        if not ids:
            return
        flags = self._locked_ids if lock else self._hidden_ids
        flags.symmetric_difference_update(ids)
        self._selection.notify()

    # ── 1. Scene 3D Objects Hierarchy (Always Populated with Default Scene) ──

    def _default_scene_rows(self, doc: ProjectDocument) -> list[Scene3DObjectRow]:
        env = doc.substores.engine3d_state
        cam_fov = getattr(env.camera_rig, "fov_deg", 45.0)
        return [
            Scene3DObjectRow(
                item_id="env:scene_quality",
                kind="environment",
                label="场景 / 画质",
                type_label="环境设置",
                detail="世界环境 · 渲染与照明",
                selected=self.active_item_id == "env:scene_quality",
                visible="env:scene_quality" not in self._hidden_ids,
                locked="env:scene_quality" in self._locked_ids,
                icon_name="sun",
                filter_group="environment",
            ),
            Scene3DObjectRow(
                item_id="env:weather",
                kind="environment",
                label="天气与大气",
                type_label="环境设置",
                detail=f"太阳时 {env.solar_hour:.1f}h · {'HDR' if env.hdr_preview else 'SDR'}",
                selected=self.active_item_id == "env:weather",
                visible="env:weather" not in self._hidden_ids,
                locked="env:weather" in self._locked_ids,
                icon_name="cloud",
                filter_group="environment",
            ),
            Scene3DObjectRow(
                item_id="env:water_pool",
                kind="water",
                label="默认水面",
                type_label="水面",
                detail=f"水池与水面 · Y={env.water_y:.2f}m",
                selected=self.active_item_id == "env:water_pool",
                visible="env:water_pool" not in self._hidden_ids,
                locked="env:water_pool" in self._locked_ids,
                icon_name="droplet",
                filter_group="environment",
            ),
            Scene3DObjectRow(
                item_id="env:main_camera",
                kind="camera",
                label="主摄像机",
                type_label="机位",
                detail=f"FOV {float(cam_fov):.0f}° · 自由编辑视角",
                selected=self.active_item_id == "env:main_camera",
                visible="env:main_camera" not in self._hidden_ids,
                locked="env:main_camera" in self._locked_ids,
                icon_name="camera",
                filter_group="camera",
            ),
        ]

    def _dynamic_scene_rows(self, doc: ProjectDocument) -> list[Scene3DObjectRow]:
        selected = set(self.selected_fixture_ids())
        assets = set(self.selected_asset_ids())
        env = doc.substores.engine3d_state
        families = {profile.id: profile.family for profile in reversed(doc.fixture_profiles)}
        rows: list[Scene3DObjectRow] = []
        for fx in doc.fixtures:
            x, y, z = resolve_fixture_position_m(fx, env.owned_positions)
            detail = f"U{fx.universe}.{fx.start_channel} ({x:.2f}, {y:.2f}, {z:.2f})m"
            fam = families.get(fx.def_id, "")
            rows.append(
                Scene3DObjectRow(
                    item_id=fx.id,
                    kind="fixture",
                    label=fx.name,
                    type_label=FAMILY_LABELS.get(fam, "喷泉设备"),
                    detail=detail,
                    selected=fx.id in selected,
                    visible=fx.id not in self._hidden_ids,
                    locked=fx.id in self._locked_ids,
                    icon_name=FAMILY_ICON_MAP.get(fam, "droplet"),
                    filter_group="fixture",
                )
            )

        for asset in env.scene_assets:
            aid = str(asset.get("id", ""))
            if not aid:
                continue
            comp_key = str(asset.get("component", "scene_model"))
            spec = AUXILIARY_BY_KEY.get(comp_key)
            grp = "camera" if comp_key in ("camera", "camera_switcher") else "visual"
            rows.append(
                Scene3DObjectRow(
                    item_id=aid,
                    kind="asset",
                    label=str(asset.get("name") or (spec.label if spec else comp_key)),
                    type_label=spec.badge if spec else "组件",
                    detail=spec.category_label if spec else "场景组件",
                    selected=aid in assets,
                    visible=aid not in self._hidden_ids,
                    locked=aid in self._locked_ids or bool(asset.get("locked")) or comp_key == "landscape",
                    icon_name=spec.icon_name if spec else "cube",
                    filter_group=grp,
                    is_model=comp_key == "scene_model",
                )
            )

        for fill in env.virtual_fill_points:
            fid = str(fill.get("id", ""))
            if fid:
                rows.append(
                    Scene3DObjectRow(
                        item_id=fid,
                        kind="asset",
                        label=str(fill.get("name", "虚拟补光点")),
                        type_label="补光",
                        detail="氛围补光点",
                        selected=fid in assets,
                        visible=fid not in self._hidden_ids,
                        locked=fid in self._locked_ids or bool(fill.get("locked")),
                        icon_name="bulb",
                        filter_group="visual",
                    )
                )

        for grp in doc.fixture_groups:
            rows.append(
                Scene3DObjectRow(
                    item_id=grp.id,
                    kind="group",
                    label=grp.name,
                    type_label="设备组",
                    detail=f"{len(grp.fixture_ids)} 台设备",
                    visible=grp.id not in self._hidden_ids,
                    locked=grp.id in self._locked_ids,
                    icon_name="folders",
                    filter_group="group",
                )
            )
        for sp in doc.splines:
            rows.append(
                Scene3DObjectRow(
                    item_id=sp.id,
                    kind="spline",
                    label=sp.name,
                    type_label="空间样条",
                    detail=f"{len(sp.points)} 控制点",
                    visible=sp.id not in self._hidden_ids,
                    locked=sp.id in self._locked_ids,
                    icon_name="route",
                    filter_group="group",
                )
            )
        for tr in get_document_tracks(doc):
            if tr.kind in _VISUAL_TRACK_LABELS:
                type_lbl, fgroup = _VISUAL_TRACK_LABELS[tr.kind]
                rows.append(
                    Scene3DObjectRow(
                        item_id=f"track:{tr.id}",
                        kind="visual_track",
                        label=tr.name,
                        type_label=type_lbl,
                        detail=f"{len(tr.clips)} 个视觉片段",
                        visible=f"track:{tr.id}" not in self._hidden_ids,
                        locked=f"track:{tr.id}" in self._locked_ids,
                        icon_name="video" if fgroup == "visual" else "camera",
                        filter_group=fgroup,
                    )
                )
        return rows

    def list_hierarchy_rows(self, query: str = "", *, category: str = "all") -> tuple[Scene3DObjectRow, ...]:
        q = query.strip().lower()
        cat = str(category or "all").strip().lower()
        doc = self._doc()
        all_rows = [*self._default_scene_rows(doc), *self._dynamic_scene_rows(doc)]
        out: list[Scene3DObjectRow] = []
        for row in all_rows:
            if cat != "all" and row.filter_group != cat:
                continue
            if q and q not in row.label.lower() and q not in row.type_label.lower() and q not in row.item_id.lower():
                continue
            out.append(row)
        return tuple(out)

    # ── 2. Scene 3D Component & Profile Library ──────────────────────────────

    def list_device_cards(
        self,
        query: str = "",
        *,
        shelf: str = "all",
        family: str = "all",
    ) -> tuple[Scene3DDeviceCard, ...]:
        q = query.strip().lower()
        sh = str(shelf or "all").strip().lower()
        fam = str(family or "all").strip().lower()
        cards: list[Scene3DDeviceCard] = list(load_builtin_device_cards())
        existing_ids = {c.card_id for c in cards}

        for prof in self.list_library_profiles():
            if prof.id in existing_ids:
                continue
            existing_ids.add(prof.id)
            pfam = prof.family or "two_axis_jet"
            cards.append(
                Scene3DDeviceCard(
                    card_id=prof.id,
                    name=prof.name,
                    family_id=pfam,
                    family_label=FAMILY_LABELS.get(pfam, pfam or "自定义设备"),
                    shelf_category=FAMILY_SHELF_MAP.get(pfam, "nozzle"),
                    channel_count=prof.effective_channel_count(),
                    channels=prof.channels or ("dimmer",),
                    model_id="",
                    thumbnail_path="",
                    status_badge="工程",
                    icon_name=FAMILY_ICON_MAP.get(pfam, "package"),
                    description=f"工程设备定义 · {prof.effective_channel_count()} 通道",
                )
            )

        out: list[Scene3DDeviceCard] = []
        for card in cards:
            if sh != "all" and card.shelf_category != sh:
                continue
            if fam != "all" and card.family_id != fam:
                continue
            if (
                q
                and q not in card.name.lower()
                and q not in card.family_label.lower()
                and q not in card.card_id.lower()
            ):
                continue
            out.append(card)
        return tuple(out)

    def list_component_cards(
        self,
        query: str = "",
        *,
        category: str = "all",
        shelf: str = "all",
    ) -> tuple[AuxiliaryComponentCard, ...]:
        q = query.strip().lower()
        cat = str(category or "all").strip().lower()
        sh = str(shelf or "all").strip().lower()
        out: list[AuxiliaryComponentCard] = []
        for card in AUXILIARY_COMPONENTS:
            if cat != "all" and card.category_id != cat:
                continue
            if sh != "all" and card.shelf_category != sh:
                continue
            if q and q not in card.label.lower() and q not in card.badge.lower() and q not in card.tooltip.lower():
                continue
            out.append(card)
        return tuple(out)

    def list_library_profiles(self, query: str = "") -> tuple[FixtureProfile, ...]:
        q = query.strip().lower()
        merged = library_profiles(self._doc(), self._effects)
        if not q:
            return merged
        return tuple(p for p in merged if q in p.name.lower() or q in p.id.lower() or q in p.family.lower())

    def add_fixture_profile(self, profile: FixtureProfile) -> None:
        doc = self._doc()
        existing = tuple(p for p in doc.fixture_profiles if p.id != profile.id)
        new_doc = msgspec.structs.replace(doc, fixture_profiles=(*existing, profile))
        self._replace_doc(new_doc, label=f"添加设备类型: {profile.name}", bump_patch_rev=True)

    def suggest_next_dmx_address(self, channel_count: int = 8, universe: int = 1) -> tuple[int, int]:
        return plan_addresses(self._doc(), channel_count, universe=universe)[0]

    def spawn_fixture_from_profile(
        self,
        profile_id: str,
        *,
        universe: int | None = None,
        start_channel: int | None = None,
    ) -> FixtureInstance | None:
        if self._session is None:
            return None
        try:
            (inst,) = WorldBuilder(self._ctx).place_fixtures(
                profile_id,
                ((len(self._doc().fixtures) * 1.2, 0.0, 0.0),),
                universe=universe if universe is not None else 1,
                start_channel=start_channel,
            )
        except UnknownProfileError:
            return None
        return inst

    def import_model_file(self, source: str, *, replace_id: str | None = None) -> str | None:
        """Record one local model reference. Geometry loading belongs to the scene runtime."""
        if not source:
            return None
        if self._session is None or not hasattr(self._session, "replace_document"):
            raise RuntimeError("no-project")
        if replace_id in self._locked_ids:
            raise ValueError("uneditable-model")
        doc = self._doc()
        env = doc.substores.engine3d_state
        key = replace_id if replace_id is not None else f"aux_scene_model_{uuid.uuid4().hex}"
        new_doc = import_model(
            doc,
            source=source,
            project_file=self._session.file_path,
            identity=key,
            position=(1.5 * (len(env.scene_assets) + len(env.virtual_fill_points)), 0.0, 0.0),
            replace=replace_id is not None,
        )
        self._replace_doc(new_doc, label="重新链接三维模型" if replace_id is not None else "导入三维模型")
        self.select_assets((key,))
        return key

    def spawn_component_card(self, component_key: str) -> Scene3DObjectRow | None:
        spec = AUXILIARY_BY_KEY.get(str(component_key or ""))
        if spec is None or spec.op == "import_prompt" or self._session is None:
            return None
        env = self._doc().substores.engine3d_state
        x = 1.5 * (len(env.scene_assets) + len(env.virtual_fill_points))
        (aid,) = WorldBuilder(self._ctx).place(spec.key, ((x, 1.2 if spec.key == "camera" else 0.0, 0.0),))
        return next((r for r in self.list_hierarchy_rows() if r.item_id == aid), None)

    def delete_selected_fixtures(self) -> int:
        sel = set(self.selected_fixture_ids())
        if not sel or not sel.isdisjoint(self._locked_ids):
            return 0
        doc = self._doc()
        kept = tuple(fx for fx in doc.fixtures if fx.id not in sel)
        removed = len(doc.fixtures) - len(kept)
        if removed <= 0:
            return 0
        self._replace_doc(
            msgspec.structs.replace(doc, fixtures=kept),
            label=f"删除 {removed} 台三维设备",
            bump_patch_rev=True,
        )
        self.select_fixtures(())
        return removed

    # ── 3. Scene 3D Properties & Environment Settings ────────────────────────

    def active_transform(self) -> Scene3DTransformView | None:
        ids = self.selected_fixture_ids()
        return read_transform(
            self._doc(), ids or self.selected_asset_ids(), fixtures=bool(ids), locked_ids=self._locked_ids
        )

    def update_selected_transform(
        self, x_m: float, y_m: float, z_m: float, *, rotation_deg: tuple[float, float, float] | None = None
    ) -> bool:
        doc = self._doc()
        pose = self.active_transform()
        if pose is None or pose.locked:
            return False
        ids = self.selected_fixture_ids()
        changed = apply_transform(
            doc,
            ids or self.selected_asset_ids(),
            (x_m, y_m, z_m),
            rotation_deg,
            fixtures=bool(ids),
            locked_ids=self._locked_ids,
        )
        if changed is doc or self._doc() is not doc:
            return False
        self._replace_doc(changed, label=f"调整三维位置与角度 × {pose.count}")
        return True

    def environment_settings(self) -> Scene3DEnvironmentView:
        env = self._doc().substores.engine3d_state
        lp = env.lighting_policy
        art = env.environment_art
        return Scene3DEnvironmentView(
            lighting_source=str(lp.get("source", "legacy_compat")),
            quality_preset=str(art.get("quality_preset", "manual")),
            max_width_px=int(art.get("max_width_px", 4096)),
            max_height_px=int(art.get("max_height_px", 4096)),
            refresh_hz=int(art.get("refresh_hz", 120)),
            solar_hour=float(env.solar_hour),
            water_y_m=float(env.water_y),
            hdr_preview=bool(env.hdr_preview),
            visual_mode=env.visual_mode,
            soft_kuwahara=bool(env.soft_kuwahara),
            cloud_cover=float(art.get("cloud_cover", 0.45)),
            clouds_enabled=bool(art.get("clouds_enabled", True)),
            cloud_coverage_bias=float(art.get("cloud_coverage_bias", 0.0)),
            cloud_altitude_km=float(art.get("cloud_altitude_km", 1.4)),
            wave_scale=float(art.get("wave_scale", 1.0)),
            aerial=bool(art.get("aerial", True)),
            aerial_distance_m=float(art.get("aerial_distance_m", 4200.0)),
            reflection_enabled=bool(art.get("water_reflection", True)),
        )

    def _push_environment_to_host(self, env: Any, *, instant: bool = False) -> None:
        if self._render3d is None or not getattr(self._render3d, "is_ready", False):
            return
        set_env = getattr(self._render3d, "set_environment_state", None)
        if not callable(set_env):
            return
        art = env.environment_art
        lp = env.lighting_policy
        art_payload: dict[str, Any] = {
            "cloud_coverage_bias": float(art.get("cloud_coverage_bias", 0.0)),
            "cloud_altitude_km": float(art.get("cloud_altitude_km", 1.4)),
            "wave_scale": float(art.get("wave_scale", 1.0)),
            "aerial": bool(art.get("aerial", True)),
            "aerial_distance_m": float(art.get("aerial_distance_m", 4200.0)),
        }
        set_env(
            visual_mode=env.visual_mode,
            soft_kuwahara=bool(env.soft_kuwahara),
            solar_hour=float(env.solar_hour),
            water_y=float(env.water_y),
            hdr_preview=bool(env.hdr_preview),
            cloud_cover=float(art.get("cloud_cover", 0.45)),
            clouds_enabled=bool(art.get("clouds_enabled", True)),
            reflection_enabled=bool(art.get("water_reflection", True)),
            lighting_source=str(lp.get("source", "legacy_compat")),
            art=art_payload,
            instant=instant,
        )

    def sync_environment_to_host(self, *, instant: bool = False) -> None:
        """Push current document environment & Look v2 settings to the live 3D render host."""
        self._push_environment_to_host(self._doc().substores.engine3d_state, instant=instant)

    @staticmethod
    def _merge_art_updates(
        art: dict[str, Any],
        *,
        quality_preset: str | None,
        max_width_px: int | None,
        max_height_px: int | None,
        refresh_hz: int | None,
        cloud_cover: float | None,
        clouds_enabled: bool | None,
        cloud_coverage_bias: float | None,
        cloud_altitude_km: float | None,
        wave_scale: float | None,
        aerial: bool | None,
        aerial_distance_m: float | None,
        reflection_enabled: bool | None,
    ) -> None:
        if quality_preset is not None:
            art["quality_preset"] = str(quality_preset)
        if max_width_px is not None:
            art["max_width_px"] = max(640, min(8192, int(max_width_px)))
        if max_height_px is not None:
            art["max_height_px"] = max(360, min(8192, int(max_height_px)))
        if refresh_hz is not None:
            art["refresh_hz"] = max(24, min(240, int(refresh_hz)))
        if cloud_cover is not None:
            art["cloud_cover"] = max(0.0, min(1.0, float(cloud_cover)))
        if clouds_enabled is not None:
            art["clouds_enabled"] = bool(clouds_enabled)
        if cloud_coverage_bias is not None:
            art["cloud_coverage_bias"] = max(-0.3, min(0.3, float(cloud_coverage_bias)))
        if cloud_altitude_km is not None:
            art["cloud_altitude_km"] = max(0.6, min(4.0, float(cloud_altitude_km)))
        if wave_scale is not None:
            art["wave_scale"] = max(0.25, min(3.0, float(wave_scale)))
        if aerial is not None:
            art["aerial"] = bool(aerial)
        if aerial_distance_m is not None:
            art["aerial_distance_m"] = max(300.0, min(20000.0, float(aerial_distance_m)))
        if reflection_enabled is not None:
            art["water_reflection"] = bool(reflection_enabled)

    def update_environment_settings(
        self,
        *,
        lighting_source: str | None = None,
        quality_preset: str | None = None,
        max_width_px: int | None = None,
        max_height_px: int | None = None,
        refresh_hz: int | None = None,
        solar_hour: float | None = None,
        water_y_m: float | None = None,
        hdr_preview: bool | None = None,
        cloud_cover: float | None = None,
        clouds_enabled: bool | None = None,
        cloud_coverage_bias: float | None = None,
        cloud_altitude_km: float | None = None,
        wave_scale: float | None = None,
        aerial: bool | None = None,
        aerial_distance_m: float | None = None,
        reflection_enabled: bool | None = None,
    ) -> None:
        doc = self._doc()
        env = doc.substores.engine3d_state
        lp = dict(env.lighting_policy)
        art = dict(env.environment_art)
        if lighting_source is not None:
            lp["source"] = str(lighting_source)
        self._merge_art_updates(
            art,
            quality_preset=quality_preset,
            max_width_px=max_width_px,
            max_height_px=max_height_px,
            refresh_hz=refresh_hz,
            cloud_cover=cloud_cover,
            clouds_enabled=clouds_enabled,
            cloud_coverage_bias=cloud_coverage_bias,
            cloud_altitude_km=cloud_altitude_km,
            wave_scale=wave_scale,
            aerial=aerial,
            aerial_distance_m=aerial_distance_m,
            reflection_enabled=reflection_enabled,
        )
        new_env = msgspec.structs.replace(
            env,
            lighting_policy=lp,
            environment_art=art,
            solar_hour=env.solar_hour if solar_hour is None else max(0.0, min(24.0, float(solar_hour))),
            water_y=env.water_y if water_y_m is None else max(-10.0, min(10.0, float(water_y_m))),
            hdr_preview=env.hdr_preview if hdr_preview is None else bool(hdr_preview),
        )
        new_sub = msgspec.structs.replace(doc.substores, engine3d_state=new_env)
        self._replace_doc(msgspec.structs.replace(doc, substores=new_sub), label="更新三维场景与画质设置")
        self._push_environment_to_host(new_env, instant=False)

    def visual_mode(self) -> tuple[Visual3DMode, bool]:
        env3d = self._doc().substores.engine3d_state
        return env3d.visual_mode, bool(env3d.soft_kuwahara)

    def set_visual_mode(self, mode: Visual3DMode, *, soft_kuwahara: bool) -> None:
        doc = self._doc()
        env3d = doc.substores.engine3d_state
        new_env = msgspec.structs.replace(env3d, visual_mode=mode, soft_kuwahara=bool(soft_kuwahara))
        new_sub = msgspec.structs.replace(doc.substores, engine3d_state=new_env)
        self._replace_doc(msgspec.structs.replace(doc, substores=new_sub), label="切换三维渲染模式")
        if self._render3d is not None and getattr(self._render3d, "is_ready", False):
            self._render3d.set_visual_mode(mode, soft_kuwahara=bool(soft_kuwahara))


__all__ = [
    "LIGHTING_SOURCES",
    "OBJECT_FILTER_CATEGORIES",
    "QUALITY_PRESETS",
    "AuxiliaryComponentCard",
    "Scene3DDeviceCard",
    "Scene3DEnvironmentView",
    "Scene3DObjectRow",
    "Scene3DTransformView",
    "Scene3DViewModel",
]
