# Wubaiji ULTRA v3 — Commercial SDLC & Extension Playbook

This playbook defines the end-to-end engineering workflow for adding features, fixing defects, running isolated visual checks, and shipping commercial Windows releases.

---

## 1. Branch, Commit & Pre-Flight Discipline

1. **Pre-flight diagnostics (first time or after toolchain updates):**
   ```powershell
   .venv\Scripts\python.exe -m tools.debug.diag_doctor
   ```
   Verifies Python 3.13, Rust `_wubaiji_core`, C++20 `wubaiji_engine3d.dll` ABI v3, locked light brand icons, runtime assets, Qt6/QtAds, WGPU, audio stack, Art-Net UDP loopback, and git hygiene.
2. **Branch & small-slice commits:**
   - Branch from `main` using descriptive names (`feat/<scope>`, `fix/<scope>`, `refactor/<scope>`).
   - Keep each commit focused on a single cohesive layer or extension point.
   - Install pre-commit hooks once per clone: `uv run pre-commit install`.
   - NEVER commit ad-hoc `_probe_*.py`, `diagnose_*.py`, `.bak*`, or `smoke-evidence/` files.

---

## 2. Adding a New Feature via Pluggy SPI + One-Command Scaffolder

Every new capability enters through one of the **5 typed extension points** without touching unrelated modules:

```powershell
# Generate a 100%-compliant skeleton + headless ScenarioHarness test in one command:
.venv\Scripts\python.exe -m tools.scaffold panel       my_new_panel --title "示例面板"
.venv\Scripts\python.exe -m tools.scaffold effect      my_new_effect
.venv\Scripts\python.exe -m tools.scaffold codec       my_new_format
.venv\Scripts\python.exe -m tools.scaffold track       my_new_track
.venv\Scripts\python.exe -m tools.scaffold ai-provider my_llm_backend
```

### Exact Extension Checklist by Type

| Feature Type | Generated Location | Key Architectural Contract |
| :--- | :--- | :--- |
| **Workspace Panel** | `src/wubaiji/ui/panels/<name>/{__init__,viewmodel,panel}.py` | `viewmodel.py` has **ZERO Qt imports**; `panel.py` has **ZERO `.setStyleSheet()`** and **ZERO `#RRGGBB`** (use `ui/theme/tokens.py`, `ui/theme/painting.py`, `set_widget_semantic_props`, and `ui/widgets/common_chrome.py`). Auto-discovered by `discover_and_register_panels` via `register_simple_panel`. |
| **Effect Plugin** | `src/wubaiji/plugins/effects/<name>_plugin.py` | Implements `IEffectPlugin` + `@hookimpl def wubaiji_register_effects`. Pure CPU/math, zero Qt, deterministic given `EffectEvalContext`. |
| **Format Codec** | `src/wubaiji/infrastructure/codecs/<name>_codec.py` | Implements `IFormatCodec` + `@hookimpl def wubaiji_register_codecs`. Strictly headless (`bytes -> CodecImportResult`, `ProjectDocument -> CodecExportResult`); zero Qt file dialogs. |
| **Timeline Track** | `src/wubaiji/plugins/tracks/<name>_track.py` | Implements `ITrackTypePlugin` + `@hookimpl def wubaiji_register_track_types`. Returns immutable `Track` / validation errors without Qt. |
| **AI Provider** | `src/wubaiji/infrastructure/ai/<name>_provider.py` | Implements `IAIProvider` + `@hookimpl def wubaiji_register_ai_providers`. Use `httpx` / `openai` (never `urllib` or `http.client`). |

---

## 3. Headless Modular Testing with `ScenarioHarness`

Write fast (<100ms), zero-Qt, zero-monkeypatch tests using `tests/harness.py::ScenarioHarness`:

```python
import pytest
from tests.harness import ScenarioHarness
from wubaiji.domain.enums import DmxLayerId


@pytest.mark.unit
def test_programmer_layer_outputs_exact_dmx_frame() -> None:
    with ScenarioHarness() as h:
        h.arm_interlock()
        h.submit_dmx_layer(DmxLayerId.PROGRAMMER, universe=1, channels={1: 255, 2: 128})
        frame = h.flush_dmx(universe=1)
        assert frame[0] == 255
        assert frame[1] == 128
```

Run Tier-1 unit tests instantly:

```powershell
.venv\Scripts\pytest.exe -m unit -q
```

---

## 4. Isolated Single-Panel Visual Debugging (`panel_sandbox`)

Never boot the entire 20-panel `MainWindow` just to iterate on one panel's layout, Warm-Ivory paint styling, or interactive controls. Launch it directly in the **Panel Sandbox ("Storybook for Qt")**:

```powershell
# List all registered panel IDs headlessly
.venv\Scripts\python.exe -m tools.debug.panel_sandbox --list

# Boot one panel visibly on the Windows desktop with Warm-Ivory QSS + Live DMX/Event Telemetry Dock
$env:QT_QPA_PLATFORM = "windows"
.venv\Scripts\python.exe -m tools.debug.panel_sandbox topview

# Load a real showfile into the isolated panel
.venv\Scripts\python.exe -m tools.debug.panel_sandbox timeline --project path/to/show.dmxt

# Headless smoke-boot check (CI/automated verification)
.venv\Scripts\python.exe -m tools.debug.panel_sandbox programmer --check-boot
```

---

## 5. Pre-PR Verification Gate Sequence

Run these commands before opening a PR or handing off work:

```powershell
# 1. Lint + complexity + formatting
.venv\Scripts\ruff.exe check .
.venv\Scripts\ruff.exe format --check .

# 2. Static types & layer contracts
.venv\Scripts\pyright.exe
.venv\Scripts\lint-imports.exe
.venv\Scripts\deptry.exe src

# 3. Commercial governance gates (SSOT, QSS/Hex, Roles, Clones, LOC/C901, Brand Icon)
.venv\Scripts\python.exe -m tools.quality.check_commercial_gates --static

# 4. Unit + Contract + Static E2E tests
.venv\Scripts\pytest.exe -m "unit or contract" -q
.venv\Scripts\pytest.exe tests/e2e/test_static_commercial_audit.py tests/e2e/test_commercial_governance_gates.py -m "e2e and not gui" -q

# 5. For ANY UI/Theme/Shell change: Visible Windows GUI verification
$env:QT_QPA_PLATFORM = "windows"
.venv\Scripts\pytest.exe tests/e2e/test_windows_visible_gui.py tests/e2e/test_commercial_governance_gates.py -m gui -v
```

---

## 6. Commercial Release, SBOM & Signing Pipeline

```powershell
# 1. Verify build prerequisites (_wubaiji_core, wubaiji_engine3d.dll, spec, licenses)
.venv\Scripts\python.exe -m tools.release.build_release --check-only

# 2. Deterministic PyInstaller --onedir --plain freeze + Bundle Hygiene Gate + CycloneDX SBOM + PDB archive
.venv\Scripts\python.exe -m tools.release.build_release

# 3. Optional Authenticode signing & Velopack installer/delta packaging (<10% delta gate)
.venv\Scripts\python.exe -m tools.release.build_release --sign-thumbprint "<SHA1>" --velopack

# 4. Release governance gate verification
.venv\Scripts\python.exe -m tools.quality.check_commercial_gates --release
```
