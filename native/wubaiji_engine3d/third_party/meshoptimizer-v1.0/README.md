# meshoptimizer 1.0

Unmodified source from [zeux/meshoptimizer commit 73583c335e541c139821d0de2bf5f12960a04941](https://github.com/zeux/meshoptimizer/tree/73583c335e541c139821d0de2bf5f12960a04941), the revision used by the original Web model LOD. Native fixture and scene model LOD use `meshopt_simplifyWithAttributes` and `meshopt_simplifyScale` from `src/simplifier.cpp`. Imported scene models also use `meshopt_generateShadowIndexBuffer` from `src/indexgenerator.cpp` to share only exactly matching vertices within each primitive before simplification.

The SHA-256 of the upstream `src/indexgenerator.cpp` used here is `4a9c596ad5976ee1cc490306660837cff8fde77c63820a0ca4e5538e6b044306`.

`LICENSE.md` contains the upstream MIT license.
