# Wubaiji ULTRA v3 — AI & Engineer Quickstart (`AGENTS.md`)

**Repo Root:** `05-重构-v3-clean` | **Python:** `.venv\Scripts\python.exe` (3.13) | **Shell:** PowerShell 5.1 (`;` not `&&`)  
**Mandatory Skill & Rule:** Activate [`.agents/skills/wubaiji-engineering-discipline/SKILL.md`](.agents/skills/wubaiji-engineering-discipline/SKILL.md) before ANY edit; see [`CONTRIBUTING.md`](CONTRIBUTING.md) for PR & commit rules.

---

## 1. Where Does X Live?

| Need / Subsystem | Exact Directory | Layer | Qt Allowed? |
| :--- | :--- | :---: | :---: |
| Immutable data models, enums, Clip/Project structs | `src/wubaiji/domain/` | L0 | **NO** |
| Protocols, Pluggy `WubaijiHookSpec`, in-memory test fakes | `src/wubaiji/ports/` | L1 | **NO** |
| Session, CommandBus, Undo, LiveMixer, Playback, AI service | `src/wubaiji/application/` | L2 | **NO** |
| Rust FFI, Art-Net/sACN/BEYOND, Disk Codecs, Audio, Video, MCP | `src/wubaiji/infrastructure/` | L3 | **NO** |
| Builtin Effects, Tracks, Matrix, Spatial/Linker/Route Engines | `src/wubaiji/plugins/` | L3.5 | **NO** |
| Single-source theme tokens (`CANVAS_PAPER_TOKENS`, `RHINE_PALETTE`) & master QSS | `src/wubaiji/ui/theme/` | L4 | `tokens.py`: **NO**; others: YES |
| Shared reusable UI chrome (`PanZoomCanvasWidget`, `SearchFilterBar`, `register_simple_panel`) | `src/wubaiji/ui/widgets/` | L4 | YES |
| MainWindow, ADS DockHost, Toolbars, Win11 Light Chrome, DX12 Viewport | `src/wubaiji/ui/shell/` | L4 | YES |
| 20 isolated workspace panels (`viewmodel.py` zero-Qt + thin `panel.py`) | `src/wubaiji/ui/panels/<id>/` | L4 | `viewmodel*.py`: **NO**; views: YES |
| Rust PyO3 core (`_wubaiji_core`) & C++20 DX12 engine (`wubaiji_engine3d`) | `crates/` & `native/` | Native | N/A |
| Commercial gates, scaffolder, sandbox, doctor, oracle, release builder | `tools/{quality,debug,oracle,release}/`, `tools/scaffold.py` | Dev | Sandbox only |
| Headless test fixture (`ScenarioHarness`) & 4-tier pytest suites | `tests/harness.py`, `tests/{unit,contract,integration,e2e}/` | Test | Only `@pytest.mark.gui` |

---

## 2. The 6 Essential CLI Commands (PowerShell 5.1)

```powershell
# 1. Scaffold a new compliant feature (panel | effect | codec | track | ai-provider)
.venv\Scripts\python.exe -m tools.scaffold panel my_feature --title "新功能"

# 2. Launch ANY single panel isolated with Warm-Ivory QSS + live DMX/Event telemetry
$env:QT_QPA_PLATFORM = "windows"; .venv\Scripts\python.exe -m tools.debug.panel_sandbox topview

# 3. Run full environment & native ABI diagnostics
.venv\Scripts\python.exe -m tools.debug.diag_doctor

# 4. Format & lint (enforced by .git/hooks/pre-commit)
.venv\Scripts\ruff.exe format .; .venv\Scripts\ruff.exe check .

# 5. Run commercial governance gates (prints exact [RULE] file:line -> 1-line fix)
.venv\Scripts\python.exe -m tools.quality.check_commercial_gates --static

# 6. Run fast headless Tier-1 unit tests (ScenarioHarness, zero QApplication)
.venv\Scripts\pytest.exe -m unit -q
```

---

## 3. 10 Non-Negotiable Invariants

1. **Strict 5-Layer DAG:** `ui` -> `plugins | infrastructure` -> `application` -> `ports` -> `domain` (`lint-imports` 3/3 contracts).
2. **Zero Cross-Panel Imports:** Panels never import sibling panels (only `minimal -> {timeline,programmer,dispatch}` and `joystick -> programmer` allowed); move shared UI to `ui/widgets/`.
3. **Zero Qt in L0–L3, `tokens.py`, and `viewmodel*.py`:** Keep all business math and state 100% headless-testable via `ScenarioHarness`.
4. **Zero Inline `.setStyleSheet()` & Zero Scattered `#RRGGBB`:** All colors live in `ui/theme/tokens.py`; all QSS lives in `ui/theme/stylesheet.py`; use `set_widget_semantic_props(w, role=...)`.
5. **100% Warm-Ivory 2D Canvases:** Every 2D canvas inherits `PanZoomCanvasWidget` / `paint_canvas_bed()` (`L >= 190`, dark px `< 3.5%`). Never hardcode dark `#151820`/`#181B21` backgrounds.
6. **100% QSS `role="..."` Coverage:** Every `role` set in `src/wubaiji/ui/` MUST have a `[role="..."]` selector in `ui/theme/stylesheet.py`.
7. **Single Source of Truth (SSOT) & Zero Clones:** Never duplicate the 11 SSOT symbols or copy-paste functions `>= 30` AST statements.
8. **File Size & Complexity Caps:** Global hard cap `<= 1,500 LOC`; UI view/panel/shell cap `<= 900 LOC`; McCabe complexity `C901 <= 20`.
9. **Zero Unsafe / Legacy / Read-Only Violations:** No `PyQt6`, `QGraphicsView`, `eval`/`exec`, `pickle`, `shell=True`, bare `except:`, silent `except Exception: pass`, private `getattr(..., "_priv")`, global mutable singletons, or writes to `01-源码-worktree/`.
10. **Locked Light Brand Icon, Visible Windows GUI & Conventional Commits:** `resources/icons/app.ico` SHA-256 MUST start with `ef496a967d8b3f9e`; run GUI tests with `$env:QT_QPA_PLATFORM = "windows"`; commits MUST pass `.git/hooks/commit-msg` (`tools/quality/check_commit_msg.py`).

---

## 4. 4-Line Bug-Triage Cookbook

1. **Reproduce headlessly first:** Write a 5-line `ScenarioHarness` test in `tests/unit/` asserting the failing DMX frame, document mutation, or event (`pytest -m unit -k <name>`).
2. **Isolate UI bugs in Sandbox:** Run `$env:QT_QPA_PLATFORM = "windows"; .venv\Scripts\python.exe -m tools.debug.panel_sandbox <panel_id>` (or check ABI/assets with `tools.debug.diag_doctor`).
3. **Fix at the canonical layer:** Domain/mixing/codec bugs in L0–L3, layout/painting in L4 using `ui/theme/tokens.py` + `stylesheet.py`, never via cross-panel hacks or inline QSS.
4. **Gate before commit:** Run `ruff format --check .`, `ruff check .`, `pyright`, `lint-imports`, `python -m tools.quality.check_commercial_gates --static`, and (for UI) `QT_QPA_PLATFORM=windows pytest tests/e2e/test_commercial_governance_gates.py -m gui`.
