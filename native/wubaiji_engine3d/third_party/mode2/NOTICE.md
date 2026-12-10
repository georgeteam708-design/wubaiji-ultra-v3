# Mode 2 shader provenance

The DX12 Mode 2 shader ports selected rendering formulas from two MIT-licensed projects.
The upstream license texts ship beside this notice.

- Painted Valley, Patch. [Revision e523a37e6c86df433a960a46702b09776e73a0e2](https://github.com/lucienlmy/painted-valley/tree/e523a37e6c86df433a960a46702b09776e73a0e2).
  `src/lib/frame.js` and `src/lib/glsl.js` inform the tone curve, shaded palette, ink edges, and optional Kuwahara filter.
  `src/valley/clouds.js` informs the smooth union of cloud puffs and clipped cloud bases.
  `src/valley/water.js` informs the stylized water treatment.
- Petalwake, Jacob Miller. [Revision 25443cef0eba802052d9ef24c94ba3c4157b6f2e](https://github.com/jjcm/petalwake/tree/25443cef0eba802052d9ef24c94ba3c4157b6f2e).
  `src/core/pipeline.js` and `src/world/water.js` inform the bloom, shafts, and water optics.
  `src/shaders/common.js`, `src/world/terrain.js`, `src/world/props.js`, and `src/world/clouds.js` inform environmental lighting.

The adaptation uses the native renderer's HLSL, render targets, lights, and scene assets.
