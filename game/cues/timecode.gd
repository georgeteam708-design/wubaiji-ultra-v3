extends RefCounted
## Round once before splitting to carry 59.9996 into the next minute.

static func format_time(seconds: float) -> String:
    var ms := roundi(maxf(0.0, seconds) * 1000.0)
    return "%02d:%02d.%03d" % [floori(ms / 60000.0), floori(ms / 1000.0) % 60, ms % 1000]


static func parse_time(text: String) -> float:
    var raw := text.strip_edges().replace("：", ":").replace("．", ".").replace(",", ".")
    if raw.is_empty() or raw.length() > 32:
        return -1.0
    var pieces := raw.split(":")
    if pieces.size() > 3:
        return -1.0
    var total := 0.0
    for i in pieces.size():
        var part := pieces[i]
        if part.is_empty() or not part.is_valid_float():
            return -1.0
        for ch in part:
            if ch == "." and i == pieces.size() - 1:
                continue
            if ch < "0" or ch > "9":
                return -1.0
        var number := part.to_float()
        if i > 0 and number >= 60:
            return -1.0
        total = total * 60.0 + number
    return total
