---
trigger: always_on
description: Enforces 雾白纪 ULTRA v3 commercial engineering discipline, Clean Architecture, Warm-Ivory UI parity, Conventional Commits, and automated gates in 05-重构-v3-clean.
---

# Mandatory Rule: 雾白纪 ULTRA v3 Engineering Discipline

1. **Activate Skill First:** Before ANY code edit, feature addition, bug fix, refactor, UI tweak, packaging change, or git commit in `05-重构-v3-clean`, ALWAYS read and follow `.agents/skills/wubaiji-engineering-discipline/SKILL.md`.
2. **Open-Source-First & XeSS Local Boundary:** Treat ALL development, bug fixes, docs, and commits as public MIT open-source by default — ZERO copyrighted third-party docs/assets, ZERO local paths/secrets/personal emails (`tests/unit/test_oss_hygiene.py`), ZERO GPL/AGPL deps. Keep Intel XeSS 3 (`resources/engine3d/xess3/` & `native/wubaiji_engine3d/third_party/xess3/`) `.gitignore`d from Git while retained locally on disk for local runs and official local releases (`WUBAIJI_HAS_XESS3_SDK=1` local, `=0` OSS/CI).
3. **Proactively Warn on Violations:** Immediately alert the user if any request would introduce inline `.setStyleSheet()`, raw `#RRGGBB`/dark canvases, GPL/AGPL dependencies (`PyQt6`), SSOT duplication, cross-panel coupling, oversized files (`>900` UI LOC / `>1,500` total LOC, `C901 > 20`), or writes inside read-only `01-源码-worktree/`.
4. **Scaffold & Isolate First:** Use `python -m tools.scaffold` for new panels/plugins/codecs/tracks/AI providers, `tools.debug.diag_doctor` for diagnostics, `tools.debug.panel_sandbox` for single-panel UI work, and `ScenarioHarness` for headless unit tests.
5. **Gate Before Claiming Done:** Never claim completion until `ruff format --check .`, `ruff check .`, `pyright`, `lint-imports`, `deptry src`, `python -m tools.quality.check_commercial_gates --static` (plus `--gui` with `$env:QT_QPA_PLATFORM = "windows"` for UI edits), and `pytest -q` pass with 0 warnings.
6. **Conventional Commits & Local↔Remote Sync:** Every commit MUST pass `.git/hooks/{pre-commit,commit-msg}` and auto-sync to `origin` via `.git/hooks/post-commit`; verify local `HEAD == origin/main` after every commit.
