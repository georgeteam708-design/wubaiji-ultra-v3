"""Commercial software engineering governance gates for Wubaiji ULTRA v3."""

from __future__ import annotations

from tools.quality.ast_redundancy import (
    GateFinding,
    GateResult,
    check_ast_function_clones,
    check_isolation_and_security,
    check_loc_and_complexity,
    check_no_inline_qss_and_scattered_hex,
    check_qss_role_coverage,
    check_ssot_symbols,
    format_actionable_findings,
    run_all_ast_gates,
)
from tools.quality.visual_metrics import (
    LuminanceMetrics,
    PairwiseVisualDelta,
    check_brand_icon_assets,
    compare_screenshots_against_v2_oracle,
    compute_luminance,
    compute_ssim_mad_delta,
    evaluate_3d_construction_content,
    evaluate_canvas_luminance,
    evaluate_icon_luminance,
    evaluate_minimal_mode_content,
    evaluate_non_crushed_docks_and_toolbars,
    evaluate_titlebar_luminance,
    write_governance_scorecard,
)

__all__ = [
    "GateFinding",
    "GateResult",
    "LuminanceMetrics",
    "PairwiseVisualDelta",
    "check_ast_function_clones",
    "check_brand_icon_assets",
    "check_isolation_and_security",
    "check_loc_and_complexity",
    "check_no_inline_qss_and_scattered_hex",
    "check_qss_role_coverage",
    "check_ssot_symbols",
    "compare_screenshots_against_v2_oracle",
    "compute_luminance",
    "compute_ssim_mad_delta",
    "evaluate_3d_construction_content",
    "evaluate_canvas_luminance",
    "evaluate_icon_luminance",
    "evaluate_minimal_mode_content",
    "evaluate_non_crushed_docks_and_toolbars",
    "evaluate_titlebar_luminance",
    "format_actionable_findings",
    "run_all_ast_gates",
    "write_governance_scorecard",
]
