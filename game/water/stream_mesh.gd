extends RefCounted
## All emitters share instanced meshes of zero-origin quads animated by the GPU.
## UV2 stores (stream family, deterministic phase); UV stores strip coordinates.

static func family(role: String) -> int:
    match role:
        "fan", "film", "waterscreen", "mist_curtain":
            return 1
        "mist":
            return 2
        "airburst":
            return 3
        "curtain":
            return 4
        "vario":
            return 5
        "swirl":
            return 6
        _:
            return 0


enum Pass { ALL, REFLECTED, EYE_ONLY }


static func make(high: bool, count: int, curtain: bool, micro := false, pass_id := Pass.ALL) -> ArrayMesh:
    var surfaces: Array = []
    surfaces.resize(Mesh.ARRAY_MAX)
    var positions := PackedVector3Array()
    var shape := PackedVector2Array()
    var seeds := PackedVector2Array()
    var indices := PackedInt32Array()
    var lanes := (3 if high else 2) if count < 320 else 1
    var segments := (60 if high else 36) if count < 1200 else (28 if high else 18)
    if curtain:
        segments = 70 if high else 36
    elif high and count < 650:
        segments = 100
    var detail := minf(1.0, 96.0 / count)
    # Numeric jets rely on discrete launch cohorts. Keep the whole show
    # within one particle budget even when thousands of anchors are loaded.
    var drops := maxi(28, roundi(minf(1100.0 if high else 240.0, (136000.0 if high else 52000.0) / count)))
    var mists := maxi(12, roundi((78 if high else 32) * detail))
    var contacts := maxi(7, roundi((85 if high else 42) * detail))
    # A pair of extra quads per outlet resolves subpixel forward scattering
    # in the wet air and the glancing specular return from the lamp.
    # Planar reflections already contain the real drops and lamp emissions.
    var counts := [1, 0, 0, 0, 1] if curtain else [lanes, drops, mists, contacts, 1, 1, 0 if high else 1]
    if micro:
        counts = [0, 1080, 0, 115]
    elif high and not curtain and count <= 1400:
        # One volumetric cross-section per launch interval. Shares the
        # emitter transform, cone lighting and material with the narrow core.
        counts.append(1)
    for family in counts.size():
        for seed in counts[family]:
            # Split the existing sequence without renumbering seeds or launch
            # times. The eye gets every particle once. The rippled mirror
            # retains the coherent jet and one in five ballistic samples.
            if pass_id != Pass.ALL:
                var reflected: bool = family == 0 or (family == 1 and seed % 5 == 0)
                if reflected != (pass_id == Pass.REFLECTED):
                    continue
            var steps := segments if family == 0 else mini(54, segments) if family == 7 else 1
            # Opposite endpoint in Z lets the GPU break one ballistic segment
            # at a valve or motor discontinuity without cutting its neighbours.
            for step in steps:
                var offset := positions.size()
                for endpoint in 2:
                    var t := float(step + endpoint) / steps
                    var neighbor := float(step + 1 - endpoint) / steps
                    for side in [-1.0, 1.0]:
                        # Normalized sample interval, independent of the particle budget.
                        positions.append(Vector3(1.0 / counts[family], t, neighbor))
                        shape.append(Vector2(side, t))
                        seeds.append(Vector2(family, float(seed) / counts[family] + (1.0 if micro else 0.0)))
                indices.append_array(PackedInt32Array([offset, offset+1, offset+2, offset+2, offset+1, offset+3]))
    surfaces[Mesh.ARRAY_VERTEX] = positions
    surfaces[Mesh.ARRAY_TEX_UV] = shape
    surfaces[Mesh.ARRAY_TEX_UV2] = seeds
    surfaces[Mesh.ARRAY_INDEX] = indices
    var mesh := ArrayMesh.new()
    mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, surfaces)
    return mesh
