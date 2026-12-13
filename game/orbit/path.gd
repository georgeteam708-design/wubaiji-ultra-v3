extends RefCounted
## One closed, inclined space curve, measured in metres. The near, lower arc
## passes the camera, while the distant branch rises behind the foreground.
static func center(t: float) -> Vector3:
    var s := sin(t)
    var c := cos(t)
    var x := 25.3 * s
    var y := -0.6 + 17.0 * (1.0 - c) - (15.0 + 5.4 * c) * s * s
    return Vector3(x, y + 0.06 * x, -30.0 - 45.0 * (1.0 - c))
