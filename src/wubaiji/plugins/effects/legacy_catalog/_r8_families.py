"""R8 legacy effect preset family (`cur_r8*`, 48 live presets across 6 sub-families)."""

from __future__ import annotations

import copy

from wubaiji.plugins.effects.legacy_catalog._audit import RETIRED_PRESET_IDS
from wubaiji.plugins.effects.legacy_catalog._base import (
    ALL_CH,
    RGB,
    LegacyComputeFn,
    LegacyFamilyEffectPlugin,
)
from wubaiji.plugins.effects.legacy_catalog._r8_kernels_a import (
    _fx_boomerang,
    _fx_candle,
    _fx_chop,
    _fx_comet,
    _fx_cross,
    _fx_crown,
    _fx_curtain,
    _fx_dualsweep,
    _fx_fanlayers,
    _fx_firefly_field,
    _fx_focus_beam,
    _fx_gallop,
    _fx_meteor,
    _fx_mirror_ripple,
    _fx_noise_flow,
    _fx_pingpong,
    _fx_plasma,
    _fx_polka,
    _fx_relay,
    _fx_rings,
    _fx_snake,
    _fx_surge_breaker,
    _fx_tulip,
    _fx_wind_streaks,
)
from wubaiji.plugins.effects.legacy_catalog._r8_kernels_b import (
    _fx_afterglow,
    _fx_aurora,
    _fx_bandmap,
    _fx_bassdrive,
    _fx_breath,
    _fx_chess,
    _fx_collision,
    _fx_diag,
    _fx_huetour,
    _fx_ioflow,
    _fx_metronome,
    _fx_moire,
    _fx_oilfilm,
    _fx_onsetripple,
    _fx_poles,
    _fx_pulsecluster,
    _fx_quadrant,
    _fx_spectilt,
    _fx_spectral,
    _fx_spiral,
    _fx_tempband,
    _fx_tempbreathe,
    _fx_tide,
    _fx_windmill,
)
from wubaiji.plugins.effects.registry import EffectPreset, ParamSpec

_PUMP = ["pump"]
_MXY = ["motor_x", "motor_y"]


def _speed_spec(speed: float, max_v: float = 8.0) -> ParamSpec:
    return ParamSpec("speed", "速度", "float", speed, 0.0, max_v, 0.05)


def _freq_spec(freq: float) -> ParamSpec:
    return ParamSpec("spatial_freq", "空间频率", "float", freq, 0.0, 12.0, 0.1)


def _sources_spec(sources: int) -> ParamSpec:
    return ParamSpec("sources", "源数", "int", sources, 1, 6, 1)


def _seed_spec() -> ParamSpec:
    return ParamSpec("seed", "随机种子", "int", 0, 0, 9999, 1)


def _lo_spec() -> ParamSpec:
    return ParamSpec("lo", "低值", "int", 0, 0, 255, 1)


def _hi_spec() -> ParamSpec:
    return ParamSpec("hi", "高值", "int", 255, 0, 255, 1)


def _ch_type_spec() -> ParamSpec:
    return ParamSpec("ch_type", "通道类别", "choice", "dimmer", choices=list(ALL_CH))


def _angle_spec() -> ParamSpec:
    return ParamSpec("angle", "幅度", "float", 1.0, 0.0, 1.0, 0.02)


def _center_spec() -> ParamSpec:
    return ParamSpec("center", "中位", "int", 128, 0, 255, 1)


def _decay_spec(decay: float) -> ParamSpec:
    return ParamSpec("decay", "衰减", "float", decay, 0.02, 2.0, 0.02)


def _count_spec(count: int) -> ParamSpec:
    return ParamSpec("count", "数量", "int", count, 1, 8, 1)


def _width_spec(width: float) -> ParamSpec:
    return ParamSpec("width", "宽度", "float", width, 0.02, 1.0, 0.02)


def _sat_spec(sat: float) -> ParamSpec:
    return ParamSpec("saturation", "饱和度", "float", sat, 0.0, 1.0, 0.02)


def _bright_spec(bright: float) -> ParamSpec:
    return ParamSpec("brightness", "亮度", "float", bright, 0.0, 1.0, 0.02)


def _hue_spec(key: str, hue: float) -> ParamSpec:
    return ParamSpec(key, "色相", "float", hue, 0.0, 1.0, 0.01)


def _k_spec(k_lo: float) -> ParamSpec:
    return ParamSpec("k_lo", "低色温", "float", k_lo, 1000.0, 12000.0, 100.0)


def _sens_spec(sens: float) -> ParamSpec:
    return ParamSpec("sensitivity", "灵敏度", "float", sens, 0.05, 1.0, 0.05)


def build_r8_presets() -> list[tuple[EffectPreset, LegacyComputeFn]]:
    defs: list[tuple[str, str, str, str, list[str], str, list[str], list[ParamSpec], LegacyComputeFn]] = [
        (
            "cur_r8_mirror_ripple",
            "水镜涟漪",
            "水景/泵",
            "点源圆波遇岸成镜，波纹往返干涉如镜面回响。",
            _PUMP,
            "🌊",
            ["curated", "r8"],
            [_speed_spec(0.8), _freq_spec(4.0), _sources_spec(2), _seed_spec(), _lo_spec(), _hi_spec()],
            _fx_mirror_ripple,
        ),
        (
            "cur_r8_wind_streaks",
            "水面风纹",
            "水景/泵",
            "阵风贴水掠过，风斑徐移，水面明暗成纹。",
            _PUMP,
            "🍃",
            ["curated", "r8"],
            [_speed_spec(0.5), _sources_spec(3), _seed_spec(), _lo_spec(), _hi_spec()],
            _fx_wind_streaks,
        ),
        (
            "cur_r8_surge_breaker",
            "涌浪拍岸",
            "水景/泵",
            "慢涌渐起、峰成即碎，浪头向岸依次拍落。",
            _PUMP,
            "🌊",
            ["curated", "r8"],
            [_speed_spec(0.5), _freq_spec(2.0), _lo_spec(), _hi_spec()],
            _fx_surge_breaker,
        ),
        (
            "cur_r8_plasma",
            "等离子流彩",
            "通用/高级",
            "四条不可公约正弦相互干涉，有机流动，生生不息。",
            list(ALL_CH),
            "🌈",
            ["curated", "r8"],
            [_ch_type_spec(), _speed_spec(0.6), _freq_spec(3.0), _seed_spec(), _lo_spec(), _hi_spec()],
            _fx_plasma,
        ),
        (
            "cur_r8_noise_flow",
            "噪声流",
            "通用/高级",
            "平滑分形值噪声场缓缓流淌，如云影过野。",
            list(ALL_CH),
            "☁",
            ["curated", "r8"],
            [_ch_type_spec(), _speed_spec(0.8), _freq_spec(3.0), _seed_spec(), _lo_spec(), _hi_spec()],
            _fx_noise_flow,
        ),
        (
            "cur_r8_candle",
            "烛光摇曳",
            "灯光/明暗",
            "焰尖高频抖动叠慢速风摆，明灭如豆，非机械正弦。",
            ["dimmer"],
            "🕯",
            ["curated", "r8"],
            [_ch_type_spec(), _speed_spec(1.0), _seed_spec(), _lo_spec(), _hi_spec()],
            _fx_candle,
        ),
        (
            "cur_r8_firefly_field",
            "萤火虫场",
            "电机/编组",
            "2Hz 频闪叠 12 秒爆发波，双时间尺度，明灭如流萤过野。",
            _MXY,
            "✨",
            ["curated", "r8"],
            [_speed_spec(1.0, 4.0), _angle_spec(), _center_spec(), _seed_spec()],
            _fx_firefly_field,
        ),
        (
            "cur_r8_focus_beam",
            "聚阵焦点",
            "电机/编组",
            "全场指向同一游移焦点，近聚远散，万众一心。",
            _MXY,
            "🎯",
            ["curated", "r8"],
            [_speed_spec(0.5, 4.0), _angle_spec(), _center_spec()],
            _fx_focus_beam,
        ),
        (
            "cur_r8w_polka",
            "波尔卡跳跃",
            "水景/泵",
            "单点水柱沿链依次蹦跳，主跳+轻跳双拍律动，抛物线跳跃轮廓。",
            _PUMP,
            "🦘",
            ["curated", "r8", "water"],
            [_speed_spec(0.8), _width_spec(0.15), _lo_spec(), _hi_spec()],
            _fx_polka,
        ),
        (
            "cur_r8w_tulip",
            "郁金香杯",
            "水景/泵",
            "细茎升立、茎顶绽放成杯、杯形定格后收束，升慢收快的不对称节奏。",
            _PUMP,
            "🌷",
            ["curated", "r8", "water"],
            [_speed_spec(0.4), _width_spec(0.45), _lo_spec(), _hi_spec()],
            _fx_tulip,
        ),
        (
            "cur_r8w_fanlayers",
            "扇形分层",
            "水景/泵",
            "三把不同速度与宽窄的扇子同时扫过，近宽缓远窄疾，叠出纵深分层扇形。",
            _PUMP,
            "🪭",
            ["curated", "r8", "water"],
            [_speed_spec(0.5), _lo_spec(), _hi_spec()],
            _fx_fanlayers,
        ),
        (
            "cur_r8w_curtain",
            "水幕梳",
            "水景/泵",
            "整幅水幕均匀而立，梳齿间隙在幕上滑动，满幕与缺口对比成纹理。",
            _PUMP,
            "🚿",
            ["curated", "r8", "water"],
            [_speed_spec(0.3), _count_spec(6), _width_spec(0.06), _lo_spec(), _hi_spec()],
            _fx_curtain,
        ),
        (
            "cur_r8w_gallop",
            "踏浪",
            "水景/泵",
            "浪头被空间压缩波推挤，峰聚峰散时密时疏，快起慢落如马群踏浪。",
            _PUMP,
            "🐎",
            ["curated", "r8", "water"],
            [_speed_spec(0.6), _freq_spec(3.0), _lo_spec(), _hi_spec()],
            _fx_gallop,
        ),
        (
            "cur_r8w_chop",
            "碎浪",
            "水景/泵",
            "短波长分形噪声锐化，浪尖细碎明亮浪谷深暗，风撕水面的扰动质感。",
            _PUMP,
            "🌊",
            ["curated", "r8", "water"],
            [_speed_spec(1.2), _freq_spec(6.0), _seed_spec(), _lo_spec(), _hi_spec()],
            _fx_chop,
        ),
        (
            "cur_r8w_rings",
            "水圈套水圈",
            "水景/泵",
            "多点源同时向外扩圆环，环环交错互套，套环嵌套的水面生命感。",
            _PUMP,
            "⭕",
            ["curated", "r8", "water"],
            [_speed_spec(0.7), _count_spec(3), _lo_spec(), _hi_spec()],
            _fx_rings,
        ),
        (
            "cur_r8w_crown",
            "皇冠喷头",
            "水景/泵",
            "中央主水柱托起匀速旋转的细水齿圈，柱稳齿旋如缓缓转动的皇冠。",
            _PUMP,
            "👑",
            ["curated", "r8", "water"],
            [_speed_spec(0.5), _count_spec(7), _width_spec(0.3), _lo_spec(), _hi_spec()],
            _fx_crown,
        ),
        (
            "cur_r8s_comet",
            "慧星扫尾",
            "通用/跑灯",
            "亮核在前指数尾迹拖后，运动方向被尾迹写出的经典追逐语汇。",
            list(ALL_CH),
            "☄️",
            ["curated", "r8", "scan"],
            [_ch_type_spec(), _speed_spec(0.6), _decay_spec(0.15), _lo_spec(), _hi_spec()],
            _fx_comet,
        ),
        (
            "cur_r8s_dualsweep",
            "双头对扫",
            "通用/跑灯",
            "两扫头相向穿越，相遇瞬间叠加成光墙后各奔对岸。",
            list(ALL_CH),
            "🔀",
            ["curated", "r8", "scan"],
            [_ch_type_spec(), _speed_spec(0.5), _width_spec(0.08), _lo_spec(), _hi_spec()],
            _fx_dualsweep,
        ),
        (
            "cur_r8s_cross",
            "十字交叉扫",
            "通用/跑灯",
            "两束光同向不可公约速度追越，交叉点漂移且永不重复。",
            list(ALL_CH),
            "❌",
            ["curated", "r8", "scan"],
            [_ch_type_spec(), _speed_spec(0.5), _width_spec(0.05), _lo_spec(), _hi_spec()],
            _fx_cross,
        ),
        (
            "cur_r8s_boomerang",
            "回旋镖",
            "通用/跑灯",
            "光点抛出-减速-折返，折返点自然停顿的三段体感。",
            list(ALL_CH),
            "🪃",
            ["curated", "r8", "scan"],
            [_ch_type_spec(), _speed_spec(0.4), _width_spec(0.05), _lo_spec(), _hi_spec()],
            _fx_boomerang,
        ),
        (
            "cur_r8s_meteor",
            "流星雨",
            "通用/跑灯",
            "多颗流星按 hash 轨迹划过链段，随机感但完全可复现。",
            list(ALL_CH),
            "🌠",
            ["curated", "r8", "scan"],
            [_ch_type_spec(), _speed_spec(1.0), _count_spec(4), _seed_spec(), _lo_spec(), _hi_spec()],
            _fx_meteor,
        ),
        (
            "cur_r8s_snake",
            "蛇形折返",
            "通用/跑灯",
            "蛇头往返游走，尾迹随折返换边，方向感知的尾迹即蛇的游感。",
            list(ALL_CH),
            "🐍",
            ["curated", "r8", "scan"],
            [_ch_type_spec(), _speed_spec(0.5), _decay_spec(0.25), _lo_spec(), _hi_spec()],
            _fx_snake,
        ),
        (
            "cur_r8s_relay",
            "接力跑",
            "通用/跑灯",
            "链分多段接力，棒在段内平方加速，交接瞬间边界闪光。",
            list(ALL_CH),
            "🏃",
            ["curated", "r8", "scan"],
            [_ch_type_spec(), _speed_spec(0.6), _count_spec(4), _lo_spec(), _hi_spec()],
            _fx_relay,
        ),
        (
            "cur_r8s_pingpong",
            "乒乓对弹",
            "通用/跑灯",
            "一重一轻两弹丸两端反弹，相遇点漂移的对撞闪光张力。",
            list(ALL_CH),
            "🏓",
            ["curated", "r8", "scan"],
            [_ch_type_spec(), _speed_spec(0.7), _width_spec(0.05), _lo_spec(), _hi_spec()],
            _fx_pingpong,
        ),
        (
            "cur_r8c_huetour",
            "色相环巡游",
            "灯光/颜色",
            "色相分段巡游，每段在基准色滞留再行进，六大主色依次登场谢幕。",
            list(RGB),
            "🎠",
            ["curated", "r8", "color"],
            [_speed_spec(0.25), _freq_spec(0.6), _sat_spec(1.0), _bright_spec(1.0)],
            _fx_huetour,
        ),
        (
            "cur_r8c_collision",
            "双色碰撞融合",
            "灯光/颜色",
            "两端色域各自推进相遇，交界带交融成第三色，把相遇过程演出来。",
            list(RGB),
            "🎨",
            ["curated", "r8", "color"],
            [_speed_spec(0.4), _hue_spec("hue_a", 0.0), _hue_spec("hue_b", 0.55), _sat_spec(1.0), _bright_spec(1.0)],
            _fx_collision,
        ),
        (
            "cur_r8c_tempband",
            "温度渐变带",
            "灯光/颜色",
            "暖色黑体光带贴冷底巡游，带边软过渡，热源移动的直觉表达。",
            list(RGB),
            "🌡",
            ["curated", "r8", "color"],
            [_speed_spec(0.5), _width_spec(0.12), _bright_spec(1.0)],
            _fx_tempband,
        ),
        (
            "cur_r8c_spectral",
            "分频带色彩",
            "灯光/颜色",
            "链三段映射低/中/高频为红/绿/蓝，亮度随频段能量，能量结构画成色谱。",
            list(RGB),
            "🎚",
            ["curated", "r8", "color"],
            [_speed_spec(0.5), _sat_spec(0.9), _bright_spec(1.0)],
            _fx_spectral,
        ),
        (
            "cur_r8c_aurora",
            "极光色带",
            "灯光/颜色",
            "多条色带被噪声流扰动，飘移中摇曳卷曲，极光幕布的不规则摆动。",
            list(RGB),
            "🌌",
            ["curated", "r8", "color"],
            [_speed_spec(0.3), _freq_spec(3.0), _seed_spec(), _bright_spec(1.0)],
            _fx_aurora,
        ),
        (
            "cur_r8c_oilfilm",
            "油膜干涉",
            "灯光/颜色",
            "色相取自分形噪声时空截面，高饱和虹彩随流漂移的油膜质感。",
            list(RGB),
            "🫧",
            ["curated", "r8", "color"],
            [_speed_spec(0.5), _freq_spec(3.0), _seed_spec(), _bright_spec(1.0)],
            _fx_oilfilm,
        ),
        (
            "cur_r8c_moire",
            "双色串扰",
            "灯光/颜色",
            "两条色相波不可公约速度叠加，拍频干涉产生波节发亮波腹互消。",
            list(RGB),
            "🪢",
            ["curated", "r8", "color"],
            [_speed_spec(0.6), _freq_spec(2.0), _bright_spec(1.0)],
            _fx_moire,
        ),
        (
            "cur_r8c_tempbreathe",
            "色温呼吸",
            "灯光/颜色",
            "色温按不对称呼吸包络升降，呼吸波沿链传播，暖浪依次扫过全场。",
            list(RGB),
            "🌬",
            ["curated", "r8", "color"],
            [_speed_spec(0.5), _k_spec(2200.0), _bright_spec(1.0)],
            _fx_tempbreathe,
        ),
        (
            "cur_r8x_quadrant",
            "象限轮舞",
            "通用/高级",
            "四象限各绕本象限中心转轮，相邻反向，四组节奏独立又互咬。",
            list(ALL_CH),
            "🩰",
            ["curated", "r8", "space"],
            [_ch_type_spec(), _speed_spec(0.7), _lo_spec(), _hi_spec()],
            _fx_quadrant,
        ),
        (
            "cur_r8x_ioflow",
            "内外圈对冲",
            "通用/高级",
            "内圈外圈反向旋转，环界带相位撕扯互消，对冲边界越转越暗。",
            list(ALL_CH),
            "🌀",
            ["curated", "r8", "space"],
            [_ch_type_spec(), _speed_spec(0.6), _lo_spec(), _hi_spec()],
            _fx_ioflow,
        ),
        (
            "cur_r8x_diag",
            "对角张力",
            "通用/高级",
            "两条对角轴交替拉扯亮度场，像被两只手轮流拧动。",
            list(ALL_CH),
            "⚡",
            ["curated", "r8", "space"],
            [_ch_type_spec(), _speed_spec(0.4), _freq_spec(3.0), _lo_spec(), _hi_spec()],
            _fx_diag,
        ),
        (
            "cur_r8x_chess",
            "棋盘翻牌",
            "通用/高级",
            "棋盘格整行翻牌，翻牌波前逐行推进，黑白的仪式感切换。",
            list(ALL_CH),
            "♟",
            ["curated", "r8", "space"],
            [_ch_type_spec(), _speed_spec(0.5), _lo_spec(), _hi_spec()],
            _fx_chess,
        ),
        (
            "cur_r8x_spiral",
            "螺旋内外交替",
            "通用/高级",
            "阿基米德螺线波先向外绽开再向内收拢，一呼一吸全场开合。",
            list(ALL_CH),
            "🐚",
            ["curated", "r8", "space"],
            [_ch_type_spec(), _speed_spec(0.6), _freq_spec(3.0), _lo_spec(), _hi_spec()],
            _fx_spiral,
        ),
        (
            "cur_r8x_poles",
            "两极磁吸",
            "通用/高级",
            "两磁极沿四角轮转，亮场被轮流吸引压暗，吸引与排斥的空间叙事。",
            list(ALL_CH),
            "🧲",
            ["curated", "r8", "space"],
            [_ch_type_spec(), _speed_spec(0.5), _lo_spec(), _hi_spec()],
            _fx_poles,
        ),
        (
            "cur_r8x_windmill",
            "风车四叶",
            "通用/高级",
            "四叶绕心缓旋，叶身随转速轻颤，风推叶片的呼吸感。",
            list(ALL_CH),
            "🎡",
            ["curated", "r8", "space"],
            [_ch_type_spec(), _speed_spec(0.4), _width_spec(0.1), _lo_spec(), _hi_spec()],
            _fx_windmill,
        ),
        (
            "cur_r8x_tide",
            "潮汐分界",
            "通用/高级",
            "明暗分界线沿四方向轮流扫过，界线上水光细碎闪烁的涨退潮叙事。",
            list(ALL_CH),
            "🌗",
            ["curated", "r8", "space"],
            [_ch_type_spec(), _speed_spec(0.4), _seed_spec(), _lo_spec(), _hi_spec()],
            _fx_tide,
        ),
        (
            "cur_r8a_pulsecluster",
            "节拍脉冲群",
            "音频反应",
            "每拍一处亮斑爆发，团心随拍数确定性游走，团簇心跳在链上游牧。",
            list(ALL_CH),
            "💥",
            ["curated", "r8", "audio"],
            [
                _ch_type_spec(),
                _speed_spec(1.0),
                _width_spec(0.12),
                _seed_spec(),
                _decay_spec(0.4),
                _lo_spec(),
                _hi_spec(),
            ],
            _fx_pulsecluster,
        ),
        (
            "cur_r8a_afterglow",
            "起音余辉",
            "音频反应",
            "起音瞬间全链错峰闪亮(hash 微差)，随后 RMS 长余辉衰减，锐与绵并存。",
            list(ALL_CH),
            "💫",
            ["curated", "r8", "audio"],
            [
                _ch_type_spec(),
                _speed_spec(1.0),
                _decay_spec(0.5),
                _sens_spec(0.3),
                _seed_spec(),
                _lo_spec(),
                _hi_spec(),
            ],
            _fx_afterglow,
        ),
        (
            "cur_r8a_bandmap",
            "频谱分带",
            "音频反应",
            "链三段镜像低/中/高频能量，全场亮度分布就是频谱形状。",
            list(ALL_CH),
            "📊",
            ["curated", "r8", "audio"],
            [_ch_type_spec(), _speed_spec(1.0), _lo_spec(), _hi_spec()],
            _fx_bandmap,
        ),
        (
            "cur_r8a_metronome",
            "节拍折返",
            "音频反应",
            "电机如节拍器指针每拍折返，拍点摆幅衰减放大，看得见的节拍器。",
            _MXY,
            "🪞",
            ["curated", "r8", "audio"],
            [_speed_spec(1.0), _angle_spec(), _center_spec(), _decay_spec(0.35)],
            _fx_metronome,
        ),
        (
            "cur_r8a_bassdrive",
            "低频驱动波",
            "音频反应",
            "行进波速度由低频能量实时驱动，低音是水引擎的油门。",
            _PUMP,
            "🐋",
            ["curated", "r8", "audio"],
            [_speed_spec(1.0), _lo_spec(), _hi_spec()],
            _fx_bassdrive,
        ),
        (
            "cur_r8a_breath",
            "呼吸节律",
            "音频反应",
            "全场随拍格同呼吸，吸气渐起呼气渐落，幅度跟随 RMS 的安静律动。",
            list(ALL_CH),
            "🫁",
            ["curated", "r8", "audio"],
            [_ch_type_spec(), _speed_spec(1.0), _lo_spec(), _hi_spec()],
            _fx_breath,
        ),
        (
            "cur_r8a_onsetripple",
            "音落涟漪",
            "音频反应",
            "拍点链中央激出波纹外扩，起音越猛涟漪越亮，石子砸进水里。",
            _PUMP,
            "🪨",
            ["curated", "r8", "audio"],
            [_speed_spec(1.0), _decay_spec(0.5), _lo_spec(), _hi_spec()],
            _fx_onsetripple,
        ),
        (
            "cur_r8a_spectilt",
            "频谱仰角",
            "音频反应",
            "电机随频谱质心俯仰，低音厚重向下高频明亮向上，群体听声俯仰。",
            _MXY,
            "🎻",
            ["curated", "r8", "audio"],
            [_speed_spec(1.0), _angle_spec(), _center_spec()],
            _fx_spectilt,
        ),
    ]
    out: list[tuple[EffectPreset, LegacyComputeFn]] = []
    for pid, name, cat, desc, channels, icon, tags, params, fn in defs:
        if pid in RETIRED_PRESET_IDS:
            continue
        out.append(
            (
                EffectPreset(
                    id=pid,
                    name=name,
                    category=cat,
                    description=desc,
                    target_channels=list(channels),
                    params=copy.deepcopy(params),
                    icon=icon,
                    tags=list(tags),
                ),
                fn,
            )
        )
    return out


def create_r8_plugin() -> LegacyFamilyEffectPlugin:
    return LegacyFamilyEffectPlugin("legacy_r8_families", build_r8_presets())


__all__ = ["build_r8_presets", "create_r8_plugin"]
