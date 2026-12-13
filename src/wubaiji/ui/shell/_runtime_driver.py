"""40Hz (25ms) MainWindow runtime driver & DX12 `CmdConfigureScene` synchronizer.

Keeps `main_window.py` lean (`<= 900` LOC) while wiring:
1. 25ms (40Hz) `QTimer` stepping `ctx.playback.step_tick(dt_s)` when playing,
   flushing live DMX via `ctx.mixer.flush_to_hardware()`, and pushing active
   mixed universe frames & programme clock to `ctx.render3d`.
2. Automatic `CmdConfigureScene` submission via `Wb3dWireCodec.encode_cmd_configure_scene`
   on project open / `patch_rev` change / DX12 native bridge activation.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event
from typing import Any, Final

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal, Slot

from wubaiji.application.commands import get_document_tracks
from wubaiji.domain.dmx import DmxUniverseFrame
from wubaiji.domain.enums import PlaybackState, RenderBackendKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost
from wubaiji.infrastructure.scene_rig import build_scene_rig
from wubaiji.infrastructure.scene_snapshot import SceneSnapshotSync
from wubaiji.infrastructure.world_environments import apply_world, restore_world
from wubaiji.infrastructure.world_maps import world_key

_LOG = logging.getLogger(__name__)

DRIVER_INTERVAL_MS: Final[int] = 25  # 40Hz show-control cadence
MIN_DT_S: Final[float] = 1e-4
MAX_DT_S: Final[float] = 0.1
MAX_DOMAIN_UNIVERSES: Final[int] = 96
DEFAULT_SCENE_TOKEN: Final[str] = "main"
_INLINE_FIXTURES: Final[int] = 32


@dataclass(frozen=True, slots=True)
class _SceneRequest:
    document: ProjectDocument
    token: str
    generation: int
    domain: tuple[int, ...]
    project: str | None
    configure: bool
    snapshot: SceneSnapshotSync | None
    refresh: bool
    cancelled: Event = field(default_factory=Event)

    def send(self, submit: Callable[[bytes], object], payload: bytes) -> bool:
        if self.cancelled.is_set() or (self.configure and not _send_scene(submit, payload)):
            return False
        if self.snapshot is None:
            return True

        def guarded(packet: bytes) -> object:
            return False if self.cancelled.is_set() else submit(packet)

        try:
            self.snapshot.push(
                self.document,
                project_file=self.project,
                token=self.token,
                command_id=self.generation,
                submit=guarded,
                configured=self.configure,
                force=self.refresh,
            )
            return True
        except (ValueError, RuntimeError, OSError, TypeError, ArithmeticError, LookupError):
            if not self.cancelled.is_set():
                _LOG.exception("3D object upload failed at generation %d", self.generation)
            return False

    def encode(self) -> bytes | None:
        if not self.configure:
            return b""
        try:
            fixtures, models = build_scene_rig(self.document)
            return Wb3dWireCodec.encode_cmd_configure_scene(
                token=self.token,
                document_revision=max(0, self.document.revision),
                generation=self.generation,
                domain_universes=self.domain,
                fixtures=fixtures,
                rig_models_json=models,
                command_id=self.generation,
            )
        except (RuntimeError, ValueError, OSError, LookupError, TypeError, ArithmeticError):
            # A malformed preview must release the queue and leave live playback running.
            _LOG.exception("Could not build 3D scene generation %d", self.generation)
            return None


def _send_scene(submit: Callable[[bytes], object], payload: bytes) -> bool:
    try:
        return submit(payload) is not False
    except (RuntimeError, ValueError, OSError):
        _LOG.warning("Skipping CmdConfigureScene push on unavailable render host", exc_info=True)
        return False


class _SceneEvents(QObject):
    """Outlive the window while a worker or a session notification still holds a reference."""

    document_changed = Signal(object)
    completed = Signal(int, object, bool)

    def __init__(self) -> None:
        super().__init__()
        self.closed = False
        self.building: _SceneRequest | None = None
        self.queued: _SceneRequest | None = None
        self.unsubscribe: Callable[[], Any] | None = None

    def forward_document(self, doc: ProjectDocument) -> None:
        if not self.closed:
            self.document_changed.emit(doc)

    @Slot()
    def close(self) -> None:
        self.closed = True
        if self.building is not None:
            self.building.cancelled.set()
        self.queued = None
        if self.unsubscribe is not None:
            try:
                self.unsubscribe()
            except (RuntimeError, ValueError, KeyError):
                _LOG.debug("Ignoring session unsubscribe during runtime driver stop", exc_info=True)
            self.unsubscribe = None

    @Slot()
    def owner_destroyed(self) -> None:
        self.close()
        # Qt disconnects the completion slot when it destroys the driver.
        self.building = None


class _BuildScene(QRunnable):
    """Serialize native uploads off the GUI thread. Other hosts keep their thread affinity."""

    def __init__(self, request: _SceneRequest, events: _SceneEvents, native: Dx12Render3DHost | None) -> None:
        super().__init__()
        self.request = request
        self.events = events
        self.native = native

    def run(self) -> None:
        payload = None
        sent = False
        try:
            if self.request.cancelled.is_set():
                return
            payload = self.request.encode()
            if self.native is not None and payload is not None:
                if not self.request.cancelled.is_set():
                    sent = self.request.send(self.native.submit_command_fb, payload)
                payload = None
        finally:
            self.events.completed.emit(self.request.generation, payload, sent)


def compute_scene_domain_universes(document: ProjectDocument) -> tuple[int, ...]:
    """Compute sorted unique 1-based DMX universes referenced by `document` (capped at 96)."""
    universes: set[int] = set()
    for fx in document.fixtures:
        u = int(fx.universe)
        if 1 <= u <= 63999:
            universes.add(u)
    for raw_u in document.network_config.output_universes:
        u = int(raw_u)
        if 1 <= u <= 63999:
            universes.add(u)
    for track in get_document_tracks(document):
        for raw_u in track.universes:
            u = int(raw_u)
            if 1 <= u <= 63999:
                universes.add(u)
        for clip in track.clips:
            for raw_u in clip.clip_universes:
                u = int(raw_u)
                if 1 <= u <= 63999:
                    universes.add(u)
    if not universes:
        return (1,)
    return tuple(sorted(universes)[:MAX_DOMAIN_UNIVERSES])


class MainWindowRuntimeDriver(QObject):
    """40Hz playback/DMX/3D runtime driver & scene-config synchronizer owned by `MainWindow`."""

    scene_notice = Signal(str)
    world_changing = Signal()
    world_changed = Signal(str)
    stage_drained = Signal()

    def __init__(
        self,
        ctx: Any,
        *,
        scene_token: str = DEFAULT_SCENE_TOKEN,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._scene_token: str = str(scene_token or DEFAULT_SCENE_TOKEN)
        self._in_tick: bool = False
        self._last_tick_mono_s: float = time.monotonic()
        self._scene_generation: int = 0
        self._stage_detached = False
        self._objects = SceneSnapshotSync()
        self._sources: tuple[object, object, str] | None = None
        self._world: str = ""
        self._baseline: dict[str, Any] | None = None
        self._last_issues: tuple[str, ...] = ()
        self._scene_events = _SceneEvents()
        self._scene_events.completed.connect(self._scene_completed)
        self._scene_events.document_changed.connect(self._on_document_changed)
        self.destroyed.connect(self._scene_events.owner_destroyed)
        self._render_tick: int = 0
        self._render_seq: int = 0
        self._clock_dirty: bool = True
        self._last_scene_sig: tuple[Any, ...] | None = None
        self._domain_universes: tuple[int, ...] = (1,)
        self._last_pushed_sig: tuple[tuple[int, int, bytes], ...] = ()

        session = getattr(ctx, "session", None)
        if session is not None and hasattr(session, "subscribe_changes"):
            unsub = session.subscribe_changes(self._scene_events.forward_document)
            if callable(unsub):
                self._scene_events.unsubscribe = unsub

        self.sync_scene(force=True)

        self._timer = QTimer(self)
        self._timer.setInterval(DRIVER_INTERVAL_MS)
        self._timer.timeout.connect(self.tick)
        self._timer.start()

    @property
    def is_running(self) -> bool:
        return not self._scene_events.closed and self._timer.isActive()

    @property
    def interval_ms(self) -> int:
        return self._timer.interval()

    @property
    def scene_generation(self) -> int:
        return self._scene_generation

    @property
    def scene_pending(self) -> bool:
        return self._scene_events.building is not None or self._scene_events.queued is not None

    @property
    def domain_universes(self) -> tuple[int, ...]:
        return self._domain_universes

    def mark_clock_dirty(self) -> None:
        """Flag programme clock for push on the next driver tick."""
        self._clock_dirty = True

    def _active_document(self) -> ProjectDocument | None:
        session = getattr(self._ctx, "session", None)
        if session is None:
            return None
        doc = getattr(session, "document", None)
        return doc if isinstance(doc, ProjectDocument) else None

    def _scene_signature(self, doc: ProjectDocument, domain: tuple[int, ...]) -> tuple[Any, ...]:
        session = getattr(self._ctx, "session", None)
        file_path = str(getattr(session, "file_path", "") or "") if session is not None else ""
        prog = doc.active_program()
        prog_id = prog.id if prog is not None else doc.metadata.current_program_id
        env = doc.substores.engine3d_state
        # Unrelated edits share the immutable collections. Middle fixture changes and
        # calibrated poses can both change independently of patch_rev.
        return (
            file_path,
            doc.patch_rev,
            domain,
            prog_id,
            doc.fixtures,
            doc.fixture_profiles,
            env.owned_positions,
            env.owned_orientations,
            env.extra.get("whole_rigs"),
        )

    @Slot(object)
    def _on_document_changed(self, doc: ProjectDocument) -> None:
        if self._scene_events.closed:
            return
        self._clock_dirty = True
        # A queued notification can arrive after a newer GUI edit.
        if doc is self._active_document():
            self.sync_scene(document=doc)

    def suspend_stage(self) -> None:
        """Yield the viewport to the orrery after the last in-flight native submit."""
        self._stage_detached = True
        self._scene_events.queued = None
        if self._scene_events.building is not None:
            self._scene_events.building.cancelled.set()

    def resume_stage(self) -> None:
        """Rebuild from the current document even when its revision did not change."""
        if self._stage_detached:
            self._stage_detached = False
            self.sync_scene(force=True)

    def sync_scene_now(self) -> bool:
        """Request a fresh scene after DX12 native bridge activation."""
        if self._stage_detached and not self._scene_events.closed:
            if not self.scene_pending:
                self.stage_drained.emit()
            return False
        return self.sync_scene(force=True)

    def sync_scene(self, *, document: ProjectDocument | None = None, force: bool = False) -> bool:
        """Push `CmdConfigureScene` FlatBuffer to `ctx.render3d` when scene/patch/bridge changes."""
        if self._stage_detached or self._scene_events.closed:
            return False
        doc = document if document is not None else self._active_document()
        if doc is None:
            return False
        render3d = getattr(self._ctx, "render3d", None)
        # The lazy native host accepts but discards commands until the viewport attaches.
        if isinstance(render3d, Dx12Render3DHost) and render3d.backend_kind == RenderBackendKind.HEADLESS_NULL:
            return False
        domain = compute_scene_domain_universes(doc)
        self._domain_universes = domain
        sig = self._scene_signature(doc, domain)
        env = doc.substores.engine3d_state
        assets, lights = env.scene_assets, env.virtual_fill_points
        world = world_key(doc)
        changed = (
            self._sources is None
            or assets is not self._sources[0]
            or lights is not self._sources[1]
            or world != self._sources[2]
        )
        configure = force or sig != self._last_scene_sig
        if not configure and not changed:
            return False

        if render3d is None or not getattr(render3d, "is_ready", False):
            return False
        submit_fn = getattr(render3d, "submit_command_fb", None) or getattr(render3d, "submit_command", None)
        if not callable(submit_fn):
            return False

        previous = self._scene_events.queued or self._scene_events.building
        if previous is not None:
            configure = configure or previous.configure
            force = force or previous.refresh
        project = str(getattr(self._ctx.session, "file_path", "") or "") or None
        sync = self._objects if world or assets or lights or (self._sources and any(self._sources)) else None
        if previous is not None and previous.snapshot is not None:
            sync = self._objects
        self._sources = (assets, lights, world)
        self._last_scene_sig = sig
        self._scene_generation += 1
        request = _SceneRequest(doc, self._scene_token, self._scene_generation, domain, project, configure, sync, force)
        if self._scene_events.building is not None:
            self._scene_events.building.cancelled.set()
            self._scene_events.queued = request
            return True
        return self._start_scene(request)

    def _start_scene(self, request: _SceneRequest) -> bool:
        host = self._ctx.render3d
        native = host if isinstance(host, Dx12Render3DHost) else None
        # Even one device may cause a cold mesh load and native LOD generation.
        # Empty clears and small thread-affine test hosts can still run inline.
        count = len(request.document.fixtures)
        if request.snapshot is None and (not count or (native is None and count <= _INLINE_FIXTURES)):
            return self._finish_scene(request, request.encode(), sent=False)
        self._scene_events.building = request
        QThreadPool.globalInstance().start(_BuildScene(request, self._scene_events, native))
        return True

    @Slot(int, object, bool)
    def _scene_completed(self, generation: int, payload: bytes | None, sent: bool) -> None:
        request, self._scene_events.building = self._scene_events.building, None
        queued, self._scene_events.queued = self._scene_events.queued, None
        if self._scene_events.closed:
            return
        if self._stage_detached:
            self.stage_drained.emit()
        elif queued is not None:
            self._start_scene(queued)
        elif generation == self._scene_generation and request is not None:
            self._finish_scene(request, payload, sent=sent)

    def _finish_scene(self, request: _SceneRequest, payload: bytes | None, *, sent: bool) -> bool:
        render3d = getattr(self._ctx, "render3d", None)
        if not getattr(render3d, "is_ready", False):
            self._last_scene_sig = None
            return False
        if not sent:
            submit = getattr(render3d, "submit_command_fb", None) or getattr(render3d, "submit_command", None)
            if payload is None or not callable(submit) or not request.send(submit, payload):
                self._last_scene_sig = self._sources = None
                self.scene_notice.emit("三维场景同步失败。请检查模型路径与渲染引擎。")
                return False
        issues = self._objects.issues
        if issues and issues != self._last_issues:
            self.scene_notice.emit(f"{len(issues)} 个三维对象无法显示，请在对象树检查或重新链接。")
            _LOG.warning("3D object diagnostics %s", issues[:8])
        self._last_issues = issues
        self._apply_map(render3d, request)

        self._last_pushed_sig = ()
        self._clock_dirty = True
        doc = self._active_document()
        if doc is not None:
            self._push_clock_snapshot(render3d, doc)
        return True

    def _apply_map(self, host: Any, request: _SceneRequest) -> None:
        world = world_key(request.document)
        if (self._world == world and not request.refresh) or not hasattr(host, "set_environment_state"):
            return
        try:
            # Release the preview before a new map snapshots or replaces the environment.
            self.world_changing.emit()
            if world:
                previous = apply_world(host, world)
                if self._baseline is None:
                    self._baseline = previous
            elif self._baseline is not None:
                restore_world(host, self._baseline)
                self._baseline = None
            self._world = world
            self.world_changed.emit(world)
        except (RuntimeError, ValueError, OSError, KeyError, TypeError):
            _LOG.warning("World lighting unavailable", exc_info=True)
            self.scene_notice.emit("地图光照未载入，请检查三维引擎。")

    def _push_clock_snapshot(self, render3d: Any, doc: ProjectDocument) -> None:
        publish_clock = getattr(render3d, "publish_programme_clock", None)
        if not callable(publish_clock):
            return
        playback = getattr(self._ctx, "playback", None)
        telem = playback.telemetry() if (playback is not None and hasattr(playback, "telemetry")) else None
        pos_s = float(getattr(telem, "position_s", 0.0) or 0.0) if telem is not None else 0.0
        playing = bool(telem is not None and getattr(telem, "state", None) == PlaybackState.PLAYING)
        prog = doc.active_program()
        prog_id = prog.id if prog is not None else doc.metadata.current_program_id
        try:
            publish_clock(
                self._scene_token,
                prog_id,
                max(1, int(doc.revision)),
                round(max(0.0, pos_s) * 1_000_000.0),
                playing=playing,
            )
            self._clock_dirty = False
        except (RuntimeError, ValueError, OSError):
            _LOG.debug("Skipping programme clock push on render host", exc_info=True)

    def _collect_mixed_frames(
        self,
        mixer: Any,
        playback_frames: dict[int, DmxUniverseFrame],
    ) -> list[DmxUniverseFrame]:
        universes = sorted(set(self._domain_universes) | set(playback_frames.keys()))
        frames: list[DmxUniverseFrame] = []
        phys_fn = getattr(mixer, "physical_snapshot", None) if mixer is not None else None
        virt_fn = getattr(mixer, "snapshot_universe", None) if mixer is not None else None
        for uni in universes:
            snap = phys_fn(uni) if callable(phys_fn) else None
            if snap is None and callable(virt_fn):
                snap = virt_fn(uni)
            if isinstance(snap, DmxUniverseFrame):
                frames.append(snap)
            elif uni in playback_frames:
                frames.append(playback_frames[uni])
        return frames

    def _push_live_to_render3d(
        self,
        *,
        mixer: Any,
        playback_frames: dict[int, DmxUniverseFrame],
        flushed: int,
        playing: bool,
        telemetry: Any,
    ) -> None:
        render3d = getattr(self._ctx, "render3d", None)
        if render3d is None or not getattr(render3d, "is_ready", False):
            return

        if self._stage_detached or self.scene_pending or self._last_scene_sig is None:
            return
        frames = self._collect_mixed_frames(mixer, playback_frames)
        sig = tuple((f.universe, f.revision, f.channels) for f in frames)
        should_push_dmx = bool(frames) and (playing or flushed > 0 or sig != self._last_pushed_sig)
        if should_push_dmx:
            push_fn = getattr(render3d, "push_dmx_universes", None)
            if callable(push_fn):
                self._render_tick += 1
                self._render_seq += 1
                pos_s = float(getattr(telemetry, "position_s", 0.0) or 0.0) if telemetry is not None else 0.0
                tick_idx = int(getattr(telemetry, "tick_index", self._render_tick) or self._render_tick)
                seq_idx = max(self._render_seq, int(getattr(telemetry, "sequence", 0) or 0))
                try:
                    push_fn(
                        self._scene_token,
                        tuple(frames),
                        tick=tick_idx,
                        sequence=seq_idx,
                        seconds=pos_s,
                        authored_seconds=pos_s,
                        playing=playing,
                        is_cut=False,
                    )
                    self._last_pushed_sig = sig
                except (RuntimeError, ValueError, OSError):
                    _LOG.debug("Skipping live DMX push to render host", exc_info=True)

        if playing or self._clock_dirty:
            doc = self._active_document()
            if doc is not None:
                self._push_clock_snapshot(render3d, doc)

    def tick(self, *, dt_s: float | None = None) -> None:
        """Advance playback (when playing), flush mixer DMX, and push live state to 3D."""
        if self._scene_events.closed or self._in_tick:
            return
        self._in_tick = True
        try:
            now_s = time.monotonic()
            raw_dt = (now_s - self._last_tick_mono_s) if dt_s is None else float(dt_s)
            self._last_tick_mono_s = now_s
            clamped_dt = max(MIN_DT_S, min(MAX_DT_S, raw_dt))

            playback = getattr(self._ctx, "playback", None)
            telemetry = playback.telemetry() if (playback is not None and hasattr(playback, "telemetry")) else None
            playing = bool(telemetry is not None and getattr(telemetry, "state", None) == PlaybackState.PLAYING)

            playback_frames: dict[int, DmxUniverseFrame] = {}
            if playing and playback is not None and hasattr(playback, "step_tick"):
                try:
                    stepped = playback.step_tick(clamped_dt)
                    if isinstance(stepped, dict):
                        playback_frames = stepped
                    telemetry = playback.telemetry()
                    playing = bool(telemetry is not None and getattr(telemetry, "state", None) == PlaybackState.PLAYING)
                except (RuntimeError, ValueError, OSError):
                    _LOG.debug("Playback step_tick skipped in runtime driver", exc_info=True)

            mixer = getattr(self._ctx, "mixer", None)
            flushed = 0
            if mixer is not None and hasattr(mixer, "flush_to_hardware"):
                try:
                    flushed = int(mixer.flush_to_hardware() or 0)
                except (RuntimeError, ValueError, OSError):
                    _LOG.debug("Mixer flush_to_hardware skipped in runtime driver", exc_info=True)

            self._push_live_to_render3d(
                mixer=mixer,
                playback_frames=playback_frames,
                flushed=flushed,
                playing=playing,
                telemetry=telemetry,
            )
        finally:
            self._in_tick = False

    def stop(self) -> None:
        """Idempotently stop the 40Hz timer and unsubscribe from `ctx.session`."""
        if self._scene_events.closed:
            return
        self._scene_events.close()
        self._last_scene_sig = None
        self._timer.stop()


__all__ = [
    "DEFAULT_SCENE_TOKEN",
    "DRIVER_INTERVAL_MS",
    "MAX_DT_S",
    "MIN_DT_S",
    "MainWindowRuntimeDriver",
    "compute_scene_domain_universes",
]
