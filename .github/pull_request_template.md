## Summary

<!-- Briefly describe what this pull request changes and why. -->

## Related Issue

- Closes #

## Checklist

- [ ] Commit messages and PR title follow Conventional Commits (`<type>(<scope>): <description>`).
- [ ] `lint-imports`, `ruff check .`, `ruff format --check .`, `pyright`, `mypy --strict` (L0–L2), and `deptry src` pass.
- [ ] `python -m tools.quality.check_commercial_gates --static` and `pytest -q` pass with zero warnings.
- [ ] If UI files were modified, verified on Windows (`QT_QPA_PLATFORM=windows`) with no inline QSS or hardcoded hex colors.
- [ ] No GPL/AGPL dependencies, proprietary binaries, or local paths introduced.
