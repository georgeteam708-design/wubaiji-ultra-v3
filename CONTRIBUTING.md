# Contributing to 雾白纪 ULTRA

Thank you for your interest in contributing to **雾白纪 ULTRA**! The codebase uses automated architectural, type, style, and visual checks so pull requests stay easy to review and safe for real-time DMX hardware output.

---

## 1. Branching & Pull Requests

- **`main` is protected:** Fork the repository or create a short-lived feature branch, then open a pull request targeting `main`.
- **Branch naming:**
  - `feat/<scope>-<short-topic>` — new features or plugins
  - `fix/<scope>-<short-topic>` — bug fixes
  - `refactor/<scope>-<short-topic>` — structural changes without behavior change
  - `docs/<topic>` / `chore/<topic>` — documentation, CI, or maintenance

---

## 2. Commit Messages (Conventional Commits 1.0.0)

Commit messages and PR titles follow **Conventional Commits 1.0.0**, validated by `tools/quality/check_commit_msg.py` and CI:

```text
<type>(<scope>)!: <imperative description (3-100 chars, no trailing period)>
```

- **Allowed types:** `feat`, `fix`, `refactor`, `perf`, `docs`, `style`, `test`, `build`, `ci`, `chore`, `revert`
- **Examples:**
  - `feat(dmx): add sACN priority clamp in Rust mixer`
  - `fix(timeline): preserve explicit precharge_lead_ms=0.0`
  - `refactor(ui/topview): extract shared canvas grid helper`

---

## 3. Development Workflow

1. **Check local environment:**
   ```powershell
   .venv\Scripts\python.exe -m tools.debug.diag_doctor
   ```
2. **Scaffold new extension points (preferred over copy-pasting existing modules):**
   ```powershell
   .venv\Scripts\python.exe -m tools.scaffold <panel|effect|codec|track|ai-provider> <snake_name>
   ```
3. **Respect architectural boundaries:**
   - Keep `domain/`, `ports/`, `application/`, `infrastructure/`, `plugins/`, `ui/theme/tokens.py`, and `viewmodel*.py` free of Qt imports.
   - Do not import across sibling UI panels (move shared widgets to `ui/widgets/`).
   - Keep styling centralized in `ui/theme/tokens.py` and `ui/theme/stylesheet.py` via semantic `role` properties rather than inline `.setStyleSheet()` or hardcoded hex colors.
   - Keep files concise (`<= 1,500` LOC globally, `<= 900` LOC in `ui/`, `C901 <= 20`).
4. **Test locally:**
   - Write headless unit tests using `tests/harness.py::ScenarioHarness`.
   - Preview individual panels with `$env:QT_QPA_PLATFORM = "windows"; .venv\Scripts\python.exe -m tools.debug.panel_sandbox <panel_id>`.
5. **Run verification before opening a PR:**
   ```powershell
   .venv\Scripts\ruff.exe format --check .
   .venv\Scripts\ruff.exe check .
   .venv\Scripts\pyright.exe
   .venv\Scripts\mypy.exe --strict src/wubaiji/domain src/wubaiji/ports src/wubaiji/application
   .venv\Scripts\lint-imports.exe
   .venv\Scripts\deptry.exe src
   $env:QT_QPA_PLATFORM = "windows"
   .venv\Scripts\python.exe -m tools.quality.check_commercial_gates --static --rust --gui
   .venv\Scripts\pytest.exe -q
   ```

---

## 4. Pull Request Checklist

- [ ] Code adheres to the 5-layer DAG and panel isolation rules (`lint-imports`).
- [ ] All static, Rust, unit, and (when UI is touched) Windows visible GUI checks pass with zero warnings.
- [ ] Only MIT / BSD / Apache-2.0 / LGPL-compatible dependencies are introduced (no GPL/AGPL).
- [ ] No third-party copyrighted assets, local absolute paths, or secrets are included (`tests/unit/test_oss_hygiene.py`).
- [ ] If using AI coding assistants, see [`AGENTS.md`](AGENTS.md) for project conventions.
