# Wubaiji ULTRA v3 — Commercial Engineering Governance Charter

**Status:** Mandatory & Machine-Enforced (`tools/quality/`, `tests/e2e/test_commercial_governance_gates.py`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml`)  
**Policy:** Every architectural, visual, anti-redundancy, complexity, security, and licensing invariant is enforced automatically in local hooks and CI — never left to manual review.

---

## 1. Enforced Gate Matrix & Exact Thresholds

| Pillar | Gate ID / Tool | Hard Enforced Threshold | Rationale |
| :--- | :--- | :--- | :--- |
| **Clean Architecture DAG** | `lint-imports` (`pyproject.toml`) | Strict 5-layer DAG (`ui` → `plugins \| infrastructure` → `application` → `ports` → `domain`); ZERO Qt in L0–L3; strict `ui.panels.*` independence (only `minimal -> {timeline,programmer,dispatch}` and `joystick -> programmer` allowed) | Prevents monolith coupling, guarantees headless Tier-1 testing, keeps real-time DMX/3D engines decoupled from Qt. |
| **Single Source of Truth (SSOT)** | `ssot_symbols` (`ast_redundancy.py`) | Exactly `1` defining module in `src/wubaiji/` for `CANVAS_PAPER_TOKENS`, `RHINE_PALETTE`, `SecondOrderDynamics`, `SLIDE_ALL_PRESET_NAMES`, `PIXEL_MODES`, `FORMATION_GENERATORS`, `LINK_PRESETS`, `SELFMAP_PRESETS`, `STRICT_FUNCTION_NAMES`, `RESOLUTION_PRESETS`, `build_master_stylesheet`; `<= 1` for `build_qtads_stylesheet`; `0` banned parallel palettes (`TIMELINE_PALETTE`, `MINIMAL_PALETTE`, `ui/widgets/_palette.py`) | Eliminates silent drift between plugin catalogs, AI grammars, and UI ViewModels (~3,000+ LOC saved). |
| **Visual Token & QSS Purity** | `no_inline_qss_and_scattered_hex` | `0` `.setStyleSheet(` calls outside `ui/theme/` (except `dock_host.py` calling `build_qtads_stylesheet()` or explicit `# gate:dynamic-qss`, max `3` repo-wide); `0` hardcoded `#RRGGBB` literals / banned dark canvas hexes outside `ui/theme/tokens.py` | Prevents dark-canvas regressions (`#151820`/`#181B21`) and inline QSS cascade conflicts. |
| **100% Semantic QSS Coverage** | `qss_role_coverage` | `100%` of `setProperty("role", "...")` and `set_widget_semantic_props(..., role="...")` in `src/wubaiji/ui/` MUST match a `[role="..."]` selector in `ui/theme/stylesheet.py` | Eliminates dead/unstyled UI chrome (`0` orphan semantic roles). |
| **Normalized AST Clone Cap** | `ast_function_clones` | `0` exact normalized cross-module function clones with `>= 30` AST statements (plus advisory tracking of same-name `>= 10`-stmt clones) | Blocks copy-paste drift across ViewModels, engines, and panels. |
| **Isolation & Security AST** | `isolation_and_security` | `0` illegal cross-panel imports; `0` private `getattr`/`setattr(..., "_priv")`; `0` mutable module-level singletons; `0` `eval`/`exec`/`pickle.load(s)`/`shell=True`; `0` bare `except:` / silent `except Exception: pass` | Prevents hidden coupling, untestable globals, and code-execution vulnerabilities. |
| **File Size & Complexity** | `loc_and_complexity` + `ruff C901` | `<= 1,500 LOC` hard ceiling for ALL files; `<= 900 LOC` for UI view/panel/shell/widget/dialog files; McCabe cyclomatic complexity `C901 <= 20` | Forces modular decomposition and keeps modules comprehensible for humans and AI assistants. |
| **Static Typing & Deps** | `pyright`, `mypy --strict`, `deptry src` | `0` errors in `pyright` (strict on `domain`, `ports`, `application`); `0` `mypy --strict` errors on L0–L2; `0` unused/undeclared runtime dependencies | Catches contract mismatches before runtime and keeps bundles lean. |
| **Brand Icon SHA-256 Lock** | `brand_icon_sha256` (`visual_metrics.py`) | `resources/icons/app.ico` SHA-256 prefix `ef496a967d8b3f9e` (full v2 light digest); legacy dark `f99daf1e` banned repo-wide; all 7 `ultra-{16..256}.png` locked; `packaging/wubaiji_ultra.spec` bound to `app.ico` | Prevents legacy dark icon regressions in EXE, taskbar, and splash screen. |
| **Visible Windows Visual Parity** | `test_commercial_governance_gates.py -m gui` | `QT_QPA_PLATFORM=windows` (never `offscreen`): Window icon opaque luma `>= 145`; Titlebar strip median luma `>= 200`; 2D canvases median luma `>= 190` & dark px `< 3.5%`; every visible dock `w >= 200`, `h >= 110`; `0` overlapping toolbar buttons; `0` truncated dock tab titles; `Scene3DLibrary >= 10` cards w/ thumbnails; `Scene3DObjects >= 3` items; Minimal Mode mounts real `Timeline` + `SceneVault` + `UnifiedStudio`/`Programmer` + `minimalTimelineWheel`; emits v2 oracle SSIM/MAD scorecard | Machine-verifies rendered pixels and live Qt layouts against the frozen v2.0.0 Warm-Ivory visual oracle. |
| **Rust & Release Hygiene** | `--rust`, `--release` | `cargo fmt --check`, `cargo clippy -D warnings`, `cargo test`, `cargo deny check` (zero GPL/AGPL); `LICENSES.md` + `LGPL-CORRESPONDING-SOURCE-OFFER.md` + `run_bundle_hygiene_gate` (`MAX_PATH <= 240`, zero `.pdb`/`.bak`/GPL/bloat) | Protects commercial LGPL/MIT/Apache compliance and reproducible Windows shipping. |

---

## 2. Actionable Failure Format (Human & Lightweight-AI Friendly)

Every failure emitted by `tools/quality/check_commercial_gates.py` uses a single deterministic line format:

```text
[RULE_ID] path/to/file.py:42 -> Exact 1-line fix instruction (concise diagnostic context)
```

Example:

```text
[NO-DARK-CANVAS-HEX] src/wubaiji/ui/panels/route/graph_canvas.py:13 -> Replace with Warm-Ivory CANVAS_PAPER_TOKENS/RHINE_PALETTE lookup from wubaiji.ui.theme.tokens. (Banned dark-canvas hex `#151922` in UI module)
```

---

## 3. Standard Developer & CI Commands (PowerShell 5.1)

```powershell
# 1. Full static governance suite + JSON scorecard (reports/commercial_governance_scorecard.json)
.venv\Scripts\python.exe -m tools.quality.check_commercial_gates --static

# 2. Fast AST/SSOT/QSS/Icon/LOC check (<2s, ideal during edit loops)
.venv\Scripts\python.exe -m tools.quality.check_commercial_gates --static --fast --no-scorecard

# 3. Rust + Static + Release compliance
.venv\Scripts\python.exe -m tools.quality.check_commercial_gates --static --rust --release

# 4. Real visible Windows desktop visual parity gate (REQUIRED for UI changes)
$env:QT_QPA_PLATFORM = "windows"
.venv\Scripts\pytest.exe tests/e2e/test_commercial_governance_gates.py -m gui -v

# 5. Full CI static parity locally
.venv\Scripts\ruff.exe check .
.venv\Scripts\pyright.exe
.venv\Scripts\lint-imports.exe
.venv\Scripts\deptry.exe src
.venv\Scripts\pytest.exe -m "unit or contract"
```

---

## 4. Scorecard Artifact (`reports/commercial_governance_scorecard.json`)

Every run (unless `--no-scorecard`) writes `reports/commercial_governance_scorecard.json` containing:
- `overall_passed` boolean and aggregate gate/finding counts
- Per-gate metrics (`symbol_counts`, `files_with_hex`, `missing_roles`, `oversized_ui`, `c901_count`, `app_ico_sha256`)
- Full actionable `findings` array
- `v2_visual_parity_deltas`: side-by-side `SSIM`, `MAD (RGB)`, `mean_luma`, `dark_ratio`, and `titlebar_luma` vs `reports/v2_screenshots/v2_*.png` for all 6 canonical workspaces.

---

## 5. Exception & Ratchet Policy

- **Zero blanket ignores:** Never disable `C901`, `BLE001`, `S110`, `E722`, or `import-linter` globally.
- **Bounded dynamic QSS:** At most `3` repo-wide `# gate:dynamic-qss` comments are permitted across `src/wubaiji/` for truly data-driven runtime styles; all static/state styling belongs in `src/wubaiji/ui/theme/stylesheet.py`.
- **Complexity ratchet:** Current hard cap is `C901 <= 20` and UI file cap `<= 900 LOC`. New modules MUST target `C901 <= 12` and `<= 500 LOC`.
