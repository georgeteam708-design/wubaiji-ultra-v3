# Security Policy

## Supported Versions

| Version | Supported | Notes |
| :--- | :--- | :--- |
| `3.0.x` | Yes | Current supported release |
| `< 3.0.0` | No | Legacy release (unsupported) |

---

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities, physical DMX hardware safety bypasses, or expression sandbox escapes.

Instead:
1. Open a private GitHub Security Advisory (or contact the repository maintainers directly via CODEOWNERS).
2. Include a minimal reproduction (`ScenarioHarness` test, malformed showfile/codec input, or expression string), affected component (`crates/`, `native/`, `src/wubaiji/`), and observed impact.
3. Maintainers target an initial acknowledgement within **48 hours** and a verified patch + regression test before public disclosure.

---

## Security & Physical Safety Boundaries

雾白纪 ULTRA controls physical DMX-512 / Art-Net 4 / sACN E1.31 / BEYOND stage, fountain, pump, and servo hardware. The following boundaries are hard-enforced by automated AST and contract gates:

### 1. Physical DMX Hardware Safety
- **Single Output Boundary (`IDmxTransport`):** Only `infrastructure/dmx/` may open network sockets; UI, plugins, and application services cannot bypass the output pipeline.
- **6-State `SafetyInterlock`:** Output passes through `DISARMED -> ARMED -> WARNING -> SOFT_LIMIT -> HARD_STOP -> BLACKOUT` before transmission.
- **Explicit Zero-Value Safety:** `precharge_lead_ms=0.0` and `light_tracking_max_brightness=0` are never coalesced with truthy defaults (`or 1000.0` / `or 255`), preventing unintended pump precharge or full-brightness light surges.

### 2. Expression & Program AST Sandbox (`ast_evaluator.py` & Rust `wubaiji_expr`)
- **Zero Dynamic Code Execution:** Python `eval()`, `exec()`, `compile()`, `pickle.load(s)`, and `subprocess(..., shell=True)` are forbidden across `src/wubaiji/` and blocked by `isolation_and_security` gates.
- **Strict Pure-AST Whitelist:** `StrictExpression`, `EffectProgramV3`, and `ClipPostProgram` validate every AST node against `STRICT_ALLOWED_NODES`, `STRICT_FUNCTION_NAMES`, bounded depth (`<= 16`), node budget (`<= 256`), exponent cap (`<= 8`), literal cap (`<= 1e6`), and finite-output guarantees (rejecting `NaN`/`Inf`).

### 3. Untrusted Showfiles & Codecs
- `.dmxt`, `.depence`, `.dfix`, `.mvr`, `.gdtf`, `.otio`, `.qfpyro.json`, and `.ddsf` codecs validate inputs headlessly in `src/wubaiji/infrastructure/codecs/` with bounded sizes and zero path-traversal or XML-entity execution.
