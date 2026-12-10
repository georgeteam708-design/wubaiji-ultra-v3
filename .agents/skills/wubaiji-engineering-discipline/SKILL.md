---
name: wubaiji-engineering-discipline
description: >-
  Enforces commercial-grade engineering discipline, 5-layer Clean Architecture,
  anti-redundancy SSOT rules, Warm-Ivory UI parity, isolated debugging/scaffolding,
  Conventional Commits, and automated CI quality gates for 雾白纪 ULTRA v3 (05-重构-v3-clean).
  MUST be activated before any code edit, feature addition, bug fix, refactor,
  UI tweak, packaging change, or git commit in 05-重构-v3-clean.
---

# Wubaiji ULTRA v3 — Engineering Discipline Runbook

**Repo Root:** `05-重构-v3-clean` | **Python:** `.venv\Scripts\python.exe` (3.13) | **Shell:** PowerShell 5.1 (`;` not `&&`)

---

## 1. Proactive Discipline Reminder Protocol

1. **Before any edit in `05-重构-v3-clean`:** Confirm this skill is active, identify the exact target layer (`L0`–`L4`, `crates/`, `native/`, `tools/`, `tests/`), and treat **every change as Open-Source-First (MIT public repository)**!
2. **Warn the user immediately** if any request or plan risks violating a commercial or open-source gate:
   - Inline `.setStyleSheet()` or hardcoded `#RRGGBB` outside `src/wubaiji/ui/theme/`
   - Dark canvas backgrounds (`#151820` / `#181B21`) instead of Warm-Ivory (`L >= 190`, dark px `< 3.5%`)
   - GPL/AGPL dependencies (`PyQt6`, `PyQt6-WebEngine`, `numba`, `llvmlite`, `pandas`, `pygame`)
   - Third-party copyrighted offline docs/assets, hardcoded local paths (`C:\Users\...`, `D:\...`), personal emails, or API secrets (`scan_oss_leak_findings()` / `tests/unit/test_oss_hygiene.py`)
   - Tracking proprietary Intel XeSS 3 SDK files in Git (`resources/engine3d/xess3/` & `native/wubaiji_engine3d/third_party/xess3/` MUST stay `.gitignore`d for OSS while kept intact locally for default local runs & official local builds; C++ must always compile cleanly with both `WUBAIJI_HAS_XESS3_SDK=1` and `=0`)
   - Duplicating any of the 11 SSOT symbols or copy-pasting functions `>= 30` AST statements
   - Skipping tests, bypassing `.git/hooks/{pre-commit,commit-msg,post-commit}`, or using `QT_QPA_PLATFORM=offscreen` for UI checks
   - Modifying anything inside the read-only reference tree `01-源码-worktree/`

---

## 2. Non-Negotiable Engineering Red Lines

1. **Strict 5-Layer DAG & Horizontal Panel Isolation (`lint-imports` 3/3 contracts):**
   - DAG: `ui` -> `plugins | infrastructure` -> `application` -> `ports` -> `domain`
   - **Zero Qt** in `domain/`, `ports/`, `application/`, `infrastructure/`, `plugins/`, `ui/theme/tokens.py`, and `viewmodel*.py`.
   - **20-panel isolation:** Sibling panel imports forbidden (only `minimal -> {timeline,programmer,dispatch}` and `joystick -> programmer` allowed); move shared UI to `ui/widgets/`.
2. **Size & Complexity Caps:**
   - Global hard cap: `<= 1,500` LOC per `.py` file.
   - UI cap (`ui/panels/`, `ui/shell/`, `ui/widgets/`, `ui/dialogs/`): `<= 900` LOC per `.py` file.
   - McCabe complexity: `C901 <= 20` (target `<= 12` for new code).
   - Cross-module AST clones: `0` normalized clones `>= 30` statements.
3. **Single Source of Truth (SSOT) & Theme Integrity:**
   - Exactly 1 canonical definition for all 11 SSOT symbols (`CANVAS_PAPER_TOKENS`, `RHINE_PALETTE`, `SecondOrderDynamics`, `SLIDE_ALL_PRESET_NAMES`, `PIXEL_MODES`, `FORMATION_GENERATORS`, `LINK_PRESETS`, `SELFMAP_PRESETS`, `STRICT_FUNCTION_NAMES`, `RESOLUTION_PRESETS`, `build_master_stylesheet`), `<= 1` `build_qtads_stylesheet`.
   - `0` inline `.setStyleSheet()` outside `ui/theme/` (max 3 `# gate:dynamic-qss` allowlist); `0` scattered `#RRGGBB` outside `tokens.py`; `100%` `[role="..."]` selector coverage in `ui/theme/stylesheet.py`.
   - Locked light brand icon `resources/icons/app.ico` SHA-256 prefix `ef496a967d8b3f9e`.
4. **Safety, Licensing & Code Hygiene:**
   - `0` GPL/AGPL deps (`cargo-deny` + `deptry src`); `0` writes to `01-源码-worktree/`.
   - `0` AI placeholder comments (`unchanged`, `rest of the`, `TODO`), `0` bare `except:`, `0` silent `except Exception: pass`, `0` `eval`/`exec`/`pickle`/`shell=True`, `0` private `getattr(..., "_priv")`, `0` global mutable singletons.

---

## 3. Standard 5-Step Commercial Workflow

1. **Diagnose:** Run `.venv\Scripts\python.exe -m tools.debug.diag_doctor` or isolate a single UI panel via:
   `$env:QT_QPA_PLATFORM = "windows"; .venv\Scripts\python.exe -m tools.debug.panel_sandbox <panel_id>`
2. **Scaffold:** Generate compliant skeletons + `ScenarioHarness` tests for new extension points:
   `.venv\Scripts\python.exe -m tools.scaffold <panel|effect|codec|track|ai-provider> <snake_name>`
3. **Implement & Test:** Code strictly within layer boundaries, preserve explicit zero values (`precharge_lead_ms=0.0`, `light_tracking_max_brightness=0`), and add fast headless `tests/harness.py::ScenarioHarness` unit tests (`pytest -m unit -q`).
4. **Format & Gate:** Run `ruff format`, static/Rust/visible-GUI commercial gates, and `pytest -q` (must exit `0` with `0` warnings).
5. **Atomic Conventional Commit & Remote Sync:** Stage cohesive slices and commit with `<type>(<scope>): <imperative description>` so `.git/hooks/pre-commit`, `.git/hooks/commit-msg`, and `.git/hooks/post-commit` (auto-pushing `main` to `origin`) pass cleanly. Verify `git status --short` is clean AND local `HEAD` matches `origin/main`.

---

## 4. Quick Command Cheat Sheet (PowerShell 5.1)

```powershell
# Format & lint
.venv\Scripts\ruff.exe format .
.venv\Scripts\ruff.exe check .

# Static typing, architecture & dependency hygiene
.venv\Scripts\pyright.exe
.venv\Scripts\mypy.exe --strict src/wubaiji/domain src/wubaiji/ports src/wubaiji/application
.venv\Scripts\lint-imports.exe
.venv\Scripts\deptry.exe src

# Commercial governance gates (fast loop vs full suite)
.venv\Scripts\python.exe -m tools.quality.check_commercial_gates --static --fast --no-scorecard
$env:QT_QPA_PLATFORM = "windows"
.venv\Scripts\python.exe -m tools.quality.check_commercial_gates --static --rust --gui --release

# Full test suite (visible Windows desktop, 0 warnings)
$env:QT_QPA_PLATFORM = "windows"; .venv\Scripts\pytest.exe -q
```

---

## 5. Reference Documentation

- Gate matrix, SSOT symbol ownership & rule-to-fix table: [references/gates-reference.md](./references/gates-reference.md)
- Governance Charter: [ENGINEERING_GOVERNANCE.md](../../../docs/engineering/ENGINEERING_GOVERNANCE.md)
- SDLC & Extension Playbook: [DEVELOPMENT_WORKFLOW.md](../../../docs/engineering/DEVELOPMENT_WORKFLOW.md)
- Architecture Specification: [ARCHITECTURE.md](../../../docs/architecture/ARCHITECTURE.md)
