# Photogrammetry surface maps

These nine 1024 × 1024 JPEGs are based on [Poly Haven](https://polyhaven.com/license) scans released under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).

| Map set | Applied to |
| --- | --- |
| [Rock Face 03](https://polyhaven.com/a/rock_face_03) | Tide and Ember |
| [Cliff Side](https://polyhaven.com/a/cliff_side) | Cloud and Forest |
| [Rock Face](https://polyhaven.com/a/rock_face) | Aurora |

The Wubaiji Team white-balanced and lightened each diffuse map (`_diff_1k.jpg`) to preserve the authored vertex colours. The OpenGL tangent-space normal map (`_nor_gl_1k.jpg`) is unmodified. Each ARM map (`_arm_1k.jpg`) was recompressed as a JPEG at the original resolution. The red, green and blue channels hold ambient occlusion, roughness and metalness respectively.

To repack from the verified downloads on Windows, put the diffuse and ARM scans in a separate input directory and run `tools/asset_pipeline/pack_terrain.ps1 -Scans <input-directory>`. This step preserves resolution. JPEG encoding may differ across Windows versions. The offline world generator embeds the checked-in JPEGs directly in the GLB. The release SBOM records their embedded SHA-256 hashes. See the [project notices](../../../LICENSES.md) for the individual artists and the separate terms for other assets.

## Original downloads

The SHA-256 values below identify the original 1K JPEG files from the [Poly Haven file catalog](https://polyhaven.com/our-api) before any processing. Only the normal map hashes also identify the local JPEGs.

| File | Original SHA-256 |
| --- | --- |
| `rock_face_03_diff_1k.jpg` | `ea48e0e47ad42c8bd312476178b1248ec66f0eb19156a26a1c222f2a40caaf2d` |
| `rock_face_03_nor_gl_1k.jpg` | `c6423169583f31715cf0636954bad524e806848a5f2861fcea6794275f726ff0` |
| `rock_face_03_arm_1k.jpg` | `a1f8e60eaf4f119071840e36e165d3a9185be62bd3ac7068ab6d886aa639d29f` |
| `cliff_side_diff_1k.jpg` | `5c6858541108fc34e5726ecf4d8d942d6301155c489e7341619260f2909570c5` |
| `cliff_side_nor_gl_1k.jpg` | `28583860810a7d6d8ffddeaaff463408fc580338fd5a92c67b058207e75375a3` |
| `cliff_side_arm_1k.jpg` | `6ec77eadb99d00a0a0e68ae40b09e4cc4931941ada1114e5a4d9dd94e8a046dd` |
| `rock_face_diff_1k.jpg` | `cce4b50517161264bdef196f5e247e328ca3739083cd6044ad3cc54d88cb82e2` |
| `rock_face_nor_gl_1k.jpg` | `e2682e1286c8b6aca7e01ba7b8fe1726cb6606042b9ee70d097aa67470d410ef` |
| `rock_face_arm_1k.jpg` | `3a0fce8658ba2bac6690f68e79630c16e004f1676c1588ef4d54906fc3907616` |
