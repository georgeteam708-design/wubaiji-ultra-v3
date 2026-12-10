# Patent-reference device assets — authored reconstruction

These are five **different normalized reference mechanisms**, not one generic head.
They are new meshes reconstructed from viewed patent figures and their component definitions.
They are **not manufacturer CAD, dimensional surveys, calibrated control maps, engineering designs, or evidence of safe operating pressure**.

| Directory | Distinct structure | Motion/material requirements |
|---|---|---|
| `cn204220380u_fig1_fig2_fan` | vertical inlet → T/extension/standing U → rotating elbow → terminal tube/fan | three rigid joints; spring/cables require separate deformers |
| `us4852801a_fig6_single_airburst` | tall hollow storage cylinder, reducing outlet, bottom flap, air inlet | passive refill flap; no aiming motors |
| `us4852801a_fig12_multipore_airburst` | shallow perforated chamber, water-containing supply tube, clear bottom, one lamp below | fixed body; clear plate/lens need a transmission-aware material path |
| `cn214717848u_axial_deflector_vario` | fixed nozzle, shaft/frustum, guides, motor/crank/rod inside enclosure | slider-crank closure; do not rotate the fixed nozzle |
| `us6250570b1_dual_supply_swirl_vario` | axial inlet, flow straightener, annular plenum, tangential channels, reducing exit | no moving internal parts; two separate hydraulic inputs |

## Binary/kinematic contract

Each `*.bin` is expanded triangles, little-endian float32, 48 bytes per vertex:
`position.xyz, normal.xyz, sRGB.rgb, metallic, roughness, legacy_group_zero`.
Positions are in one common neutral bind space, +Y up. The final float is always zero;
it is **not** a new device articulation ID. Use the exhaustive, nonoverlapping ranges
in `*.parts.json` to assign node IDs. Node IDs are contiguous and parent graphs acyclic.
`axis_bind` and `pivot_bind` are in that same common space, including the terminal fan roll axis.
For ordinary revolute nodes, `delta = parent_delta * T(pivot) * R(axis,q) * T(-pivot)`.
An outlet's direction and position belong to its named node and are transformed by its delta.

Unsupported `endpoint_twist_reference`, `endpoint_blend_reference`, `slider_crank_slider`,
or `slider_crank_rod` nodes must be held neutral with an explicit diagnostic, or the articulated
request rejected. They must never be silently treated as ordinary rigid revolute joints.
Unknown numerical limits are null. A missing limit is not unlimited rotation.

Optical roles live on part ranges. In particular, a static opaque preview of the multipore bottom
plate/lamp lens is **not implemented glass/transmission**. The mesh already contains those parts;
a renderer must honor their material role or explicitly label its fallback.

## Parameters and generation

`model.json` is the **evidence snapshot**, not an implemented live parameter editor.
The reviewed, self-contained offline recipe is `generation/generate.py` with
`generation/reviewed_primitives.py`. It uses installed trusted NumPy only; it imports no
recovered script or downloaded binary. Run `python -I generation/generate.py` to regenerate.
Edit normalized dimension values in the recipe, then regenerate; do not edit only the snapshot
and assume vertices changed. Key dimensions are listed in the manifest. Additional small
fastener/cable/fillet dimensions remain editable normalized literals in the recipe, not measurements.
A runtime parameter editor and host control-channel binding are separate integration work.

The `high`, `medium`, `far` recipes preserve each mechanism and open outlet bores. Far lowers
cylinder/curve/bevel tessellation and omits small fasteners/cable ties, not entire mechanisms.
These are display LOD choices, **not measured RTX 4080 Laptop or Radeon 780M frame-rate claims**.
Use screen-space LOD, batching and measured device budgets; never put every fixture in high LOD.

## Verification scope

Private QA used actual C++/OpenGL EGL rasterization, including a real depth shadow pass.
No Python renderer or image synthesis was used. Private source-page side-by-sides and diagnostic
cutaways are not distributed here. `asset_validation.json` validates all 15 meshes, SHA256,
finite/unit normals, triangle winding, exhaustive part ranges and node topology.
This does not prove complete host integration, active flexible cable simulation, physically correct
transmission/water, manufacturer dimensional accuracy, or target-GPU performance.

See `sources_and_rights.md` and `fan_part_coverage.md`.
