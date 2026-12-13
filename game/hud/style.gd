extends RefCounted
## Shared screen-space paint and typography for the performance HUD.

const IVORY := Color(1.0, 0.988, 0.969)
const INK := Color(0.137, 0.122, 0.102)
const ORANGE := Color(0.949, 0.463, 0.141)
const COPPER := Color(0.913, 0.669, 0.427)


static func display_type(body: Font) -> Font:
    # System serifs are optional. The shipped OFL face covers unavailable glyphs.
    var serif := SystemFont.new()
    serif.font_names = PackedStringArray(["Source Han Serif SC", "Noto Serif CJK SC", "SimSun", "Songti SC"])
    serif.allow_system_fallback = false
    serif.fallbacks = [body]
    var title := FontVariation.new()
    title.base_font = serif
    title.variation_embolden = 0.93
    return title


static func latin_type(body: Font) -> Font:
    var latin := SystemFont.new()
    latin.font_names = PackedStringArray(["Segoe UI", "Helvetica Neue", "Noto Sans"])
    latin.fallbacks = [body]
    return latin
