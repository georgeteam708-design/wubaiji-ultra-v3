# Commercial Governance Gates & SSOT Reference

Authoritative quick-reference extracted from `tools/quality/check_commercial_gates.py`, `tools/quality/ast_redundancy.py`, `tools/quality/visual_metrics.py`, and `tools/quality/check_commit_msg.py`.

---

## 1. Complete 17-Gate Matrix (`check_commercial_gates --all`)

| # | Category | Gate ID | Threshold / Enforcement |
| :---: | :--- | :--- | :--- |
| 1 | `static` | `ssot_symbols` | Exactly 1 canonical definition for 11 SSOT symbols; `<= 1` `build_qtads_stylesheet`; 0 banned palettes |
| 2 | `static` | `no_inline_qss_and_scattered_hex` | 0 inline `.setStyleSheet()` outside `ui/theme/` (max 3 `# gate:dynamic-qss`); 0 `#RRGGBB` outside `tokens.py` |
| 3 | `static` | `qss_role_coverage` | 100% of `role="..."` props in `src/wubaiji/ui/` matched by `[role="..."]` in `ui/theme/stylesheet.py` |
| 4 | `static` | `ast_function_clones` | 0 cross-module normalized AST function clones `>= 30` statements |
| 5 | `static` | `isolation_and_security` | 0 illegal cross-panel imports, 0 private `getattr`/`setattr`, 0 global mutable singletons, 0 `eval`/`exec`/`pickle`/`shell=True` |
| 6 | `static` | `loc_and_complexity` | `<= 1,500` LOC global; `<= 900` LOC in `ui/{panels,shell,widgets,dialogs}/`; McCabe `C901 <= 20` |
| 7 | `visual-static` | `brand_icon_sha256` | `app.ico` SHA-256 starts with `ef496a967d8b3f9e`; 7/7 `ultra-*.png` locked; PyInstaller spec bound; dark `f99daf1e` absent |
| 8 | `static` | `import_linter_dag` | `lint-imports` 3/3 contracts (`5-layer DAG`, `No Qt in L0-L3.5`, `Panel Independence`) |
| 9 | `static` | `deptry_hygiene` | `deptry src` reports 0 unused/missing runtime dependencies |
| 10 | `rust` | `rust_fmt` | `cargo fmt --all -- --check` inside `crates/` |
| 11 | `rust` | `rust_clippy` | `cargo clippy --all-targets --all-features -- -D warnings` |
| 12 | `rust` | `rust_test` | `cargo test --all-targets` |
| 13 | `rust` | `rust_deny` | `cargo deny check` (`crates/deny.toml` — zero GPL/AGPL crates or advisories) |
| 14 | `gui` | `gui_visual_governance` | `QT_QPA_PLATFORM=windows`: `test_commercial_governance_gates.py -m gui` (titlebar `L>=200`, canvas `L>=190` / dark `<3.5%`, icon `L>=145`, docks `>=200x110`, 0 overlap/truncation, 3D/Minimal content, v2 scorecard) |
| 15 | `release` | `brand_icon_sha256` | Release-pass verification of locked light `app.ico` + PNGs + PyInstaller spec |
| 16 | `release` | `release_compliance_files` | `LICENSES.md`, `LGPL-CORRESPONDING-SOURCE-OFFER.md`, `packaging/wubaiji_ultra.spec` present |
| 17 | `release` | `release_bundle_hygiene` | When `dist/雾白纪ULTRA_v*_plain/雾白纪ULTRA` exists: `MAX_PATH <= 240`, zero `.pdb`/`.bak`/GPL/bloat |

*(Plus CI/hook gates: `ruff check .`, `ruff format --check .`, `pyright`, `mypy --strict` on L0–L2, and `tools/quality/check_commit_msg.py` Conventional Commits 1.0.0.)*

---

## 2. Canonical SSOT Symbol Ownership Map

| Symbol | Kind | Canonical Module (`src/wubaiji/...`) |
| :--- | :--- | :--- |
| `CANVAS_PAPER_TOKENS` | `const` | `ui/theme/tokens.py` |
| `RHINE_PALETTE` | `const` | `ui/theme/tokens.py` |
| `build_master_stylesheet` | `func` | `ui/theme/stylesheet.py` |
| `build_qtads_stylesheet` (`<= 1`) | `func` | `ui/theme/stylesheet.py` |
| `SecondOrderDynamics` | `class` | `plugins/engines/spatial_motion.py` or `domain/math.py` |
| `FORMATION_GENERATORS` | `const` | `plugins/engines/spatial_motion.py` |
| `SLIDE_ALL_PRESET_NAMES` | `const` | `plugins/matrix/slide_models.py` |
| `PIXEL_MODES` | `const` | `plugins/matrix/pixel_modes.py` |
| `LINK_PRESETS` | `const` | `plugins/engines/track_linker.py` |
| `SELFMAP_PRESETS` | `const` | `plugins/engines/self_map.py` |
| `STRICT_FUNCTION_NAMES` | `const` | `domain/effects.py` |
| `RESOLUTION_PRESETS` | `const` | `infrastructure/video/pyav_exporter.py` |

Banned symbols/files: `TIMELINE_PALETTE`, `MINIMAL_PALETTE`, `ui/widgets/_palette.py`.

---

## 3. Error-Code-to-Fix Lookup Table

| Rule ID | Cause | Deterministic Fix |
| :--- | :--- | :--- |
| `SSOT-DUP` / `SSOT-MISPLACED` / `SSOT-MISSING` | Canonical SSOT symbol missing, moved, or duplicated | Define once in canonical module above and import it |
| `SSOT-BANNED-FILE` / `SSOT-BANNED-PALETTE` | Legacy `TIMELINE_PALETTE`/`MINIMAL_PALETTE`/`_palette.py` present | Delete legacy palette and import from `wubaiji.ui.theme.tokens` |
| `NO-INLINE-QSS` / `NO-INLINE-QSS-BUDGET` | `.setStyleSheet(...)` outside `ui/theme/` or `> 3` `# gate:dynamic-qss` | Call `set_widget_semantic_props(w, role=...)` and style in `stylesheet.py` |
| `NO-DARK-CANVAS-HEX` / `NO-SCATTERED-HEX` | Raw `#RRGGBB` or banned dark canvas hex in `ui/` | Use `CANVAS_PAPER_TOKENS` / `RHINE_PALETTE` from `ui/theme/tokens.py` |
| `QSS-ROLE-MISSING` | `role="foo"` set in Python without `[role="foo"]` in `stylesheet.py` | Add `[role="foo"]` rule to `ui/theme/stylesheet.py` or reuse an existing role |
| `AST-CLONE` | Normalized function `>= 30` AST statements duplicated across modules | Extract and import a shared helper |
| `NO-CROSS-PANEL-IMPORT` | Illegal `ui.panels.A -> ui.panels.B` import | Move shared code to `ui/widgets/` or communicate via `EventBus` |
| `NO-PRIV-REFLECTION` | `getattr`/`setattr(..., "_priv")` across objects | Expose a public method/property or typed `Protocol` |
| `NO-GLOBAL-SINGLETON` | Mutable module-level dict/list/set or `*_instance = None` | Inject state via `ApplicationContext` / constructor or freeze as `Final` |
| `NO-UNSAFE-PICKLE` / `NO-EVAL-EXEC` / `NO-SHELL-TRUE` | `pickle`, `eval()`, `exec()`, or `shell=True` detected | Use `msgspec`/`orjson`, `ast_evaluator`, and `shell=False` argv lists |
| `LOC-MAX-1500` / `LOC-UI-MAX-900` / `COMPLEXITY-C901` | File exceeds 1,500 (or UI 900) LOC, or function `C901 > 20` | Split cohesive private submodules/helpers |
| `ARCH-DAG` / `DEPS-HYGIENE` | `lint-imports` or `deptry src` failure | Fix layer/panel import direction or declare/remove dependency in `pyproject.toml` |
| `BRAND-ICON-*` / `SPEC-*` | `app.ico` / `ultra-*.png` hash mismatch, dark icon stray, or spec missing | Restore v2 light `app.ico` (`ef496a967d8b3f9e...`) and bind in `wubaiji_ultra.spec` |
| `GUI-*` | Crushed dock (`<200x110`), overlapping toolbar, truncated tab, dark canvas | Fix layout constraints / `tokens.py` colors and re-run `QT_QPA_PLATFORM=windows` |
| `RUST-*` | `cargo fmt`, `clippy -D warnings`, `cargo test`, or `cargo deny` failed | Fix formatting/lints/tests/licenses inside `crates/` |
| `RELEASE-*` | Missing license/spec doc or bundle hygiene failure (`MAX_PATH`, `.pdb`, GPL) | Restore `LICENSES.md`/`LGPL-CORRESPONDING-SOURCE-OFFER.md` or clean `wubaiji_ultra.spec` |
| `COMMIT-MSG` | Non-conforming commit message / PR title / WIP subject | Use `<type>(<scope>): <imperative description>` (3–100 chars, no period) |
