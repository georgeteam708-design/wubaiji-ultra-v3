"""Headless matrix slide data models, channel defaults, and canonical 427-preset catalog."""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from wubaiji.plugins.matrix.shaper_lut import (
    GRAY_MAX,
    OUTPUT_SHAPE_DEFAULTS,
    ZONE_MAX,
    normalize_output_shape_dict,
    normalize_state_value,
    normalize_zone_gamma_dict,
    state_level,
)

PLAY_LOOP: Final[str] = "loop"
PLAY_ONCE: Final[str] = "once"
PLAY_PINGPONG: Final[str] = "pingpong"
PLAY_RANDOM: Final[str] = "random"

SLIDE_PLAY_MODES: Final[dict[str, str]] = {
    PLAY_LOOP: "循环",
    PLAY_ONCE: "单次",
    PLAY_PINGPONG: "乒乓",
    PLAY_RANDOM: "随机",
}

TRANS_CUT: Final[str] = "cut"
TRANS_FADE: Final[str] = "fade"
TRANS_SEQ_ON: Final[str] = "seq_on"
TRANS_SEQ_OFF: Final[str] = "seq_off"
TRANS_SEQ_BOTH: Final[str] = "seq_both"
TRANS_WIPE_LR: Final[str] = "wipe_lr"
TRANS_WIPE_RL: Final[str] = "wipe_rl"
TRANS_WIPE_TB: Final[str] = "wipe_tb"
TRANS_WIPE_BT: Final[str] = "wipe_bt"
TRANS_WIPE_OUT: Final[str] = "wipe_out"
TRANS_WIPE_IN: Final[str] = "wipe_in"

SLIDE_TRANSITION_MODES: Final[dict[str, str]] = {
    TRANS_CUT: "立切",
    TRANS_FADE: "淡入淡出",
    TRANS_SEQ_ON: "逐个 ON",
    TRANS_SEQ_OFF: "逐个 OFF",
    TRANS_SEQ_BOTH: "先OFF后ON",
    TRANS_WIPE_LR: "左→右擦除",
    TRANS_WIPE_RL: "右→左擦除",
    TRANS_WIPE_TB: "上→下擦除",
    TRANS_WIPE_BT: "下→上擦除",
    TRANS_WIPE_OUT: "中心→外擦除",
    TRANS_WIPE_IN: "外→中心擦除",
}

CH_PUMP: Final[str] = "pump"
CH_VALVE: Final[str] = "valve"
CH_DIMMER: Final[str] = "dimmer"
SLIDE_SUPPORTED_CHANNELS: Final[tuple[str, ...]] = (CH_PUMP, CH_VALVE, CH_DIMMER)

GRAY_TRAIL_SEQUENCE_ID: Final[str] = "r189_gray_trail"
SOFT_PEAK_SEQUENCE_ID: Final[str] = "r189_soft_peak"
GATHER_RELEASE_SEQUENCE_ID: Final[str] = "r189_gather_release"
ECHO_PHRASE_SEQUENCE_ID: Final[str] = "r189_echo_phrase"
DUAL_CLOCK_ID: Final[str] = "r189_dual_clock"
OVERLAP_WEAVE_ID: Final[str] = "r189_overlap_weave"
EUCLIDEAN_PHRASE_ID: Final[str] = "r189_euclidean_phrase"
DAMPED_BOUNCE_ID: Final[str] = "r189_damped_bounce"

DETAIL_SEQUENCE_IDS: Final[tuple[str, ...]] = (
    GRAY_TRAIL_SEQUENCE_ID,
    SOFT_PEAK_SEQUENCE_ID,
    GATHER_RELEASE_SEQUENCE_ID,
    ECHO_PHRASE_SEQUENCE_ID,
    DUAL_CLOCK_ID,
    OVERLAP_WEAVE_ID,
    EUCLIDEAN_PHRASE_ID,
    DAMPED_BOUNCE_ID,
)

SEQUENCE_OPTION_DEFAULTS: Final[dict[str, float | int]] = {
    "clock_ratio": 2,
    "meter_steps": 16,
    "rhythm_pulses": 5,
    "damping": 0.72,
}


def normalize_sequence_options(raw: Mapping[str, Any] | None = None) -> dict[str, Any]:
    src = dict(raw) if isinstance(raw, Mapping) else {}
    return {
        "clock_ratio": max(1, min(8, round(float(src.get("clock_ratio", 2) or 2)))),
        "meter_steps": max(2, min(64, round(float(src.get("meter_steps", 16) or 16)))),
        "rhythm_pulses": max(1, min(32, round(float(src.get("rhythm_pulses", 5) or 5)))),
        "damping": max(0.1, min(0.95, float(src.get("damping", 0.72) or 0.72))),
    }


def _safe_int(v: Any, *, default: int = 0, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        out = int(v)
    except (TypeError, ValueError):
        out = default
    if minimum is not None:
        out = max(minimum, out)
    if maximum is not None:
        out = min(maximum, out)
    return out


def _safe_float(v: Any, *, default: float = 0.0, lo: float | None = None, hi: float | None = None) -> float:
    try:
        out = float(v)
    except (TypeError, ValueError):
        out = default
    if lo is not None:
        out = max(lo, out)
    if hi is not None:
        out = min(hi, out)
    return out


@dataclass
class MatrixSlide:
    """Single slide frame recording per-fixture binary or 0..255 grayscale target state."""

    name: str = "帧"
    states: dict[str, int | bool] = field(default_factory=dict)
    hold_time: float = 2.0
    transition_time: float = 0.5
    transition_mode: str = TRANS_CUT
    on_value: int = GRAY_MAX
    off_value: int = 0
    note: str = ""

    def on_count(self) -> int:
        return sum(1 for v in self.states.values() if v)

    def off_count(self) -> int:
        return sum(1 for v in self.states.values() if not v)

    def total_count(self) -> int:
        return len(self.states)

    def get_on_ids(self) -> set[str]:
        return {fid for fid, v in self.states.items() if v}

    def get_off_ids(self) -> set[str]:
        return {fid for fid, v in self.states.items() if not v}

    def state_level(self, fid: str) -> float:
        return float(state_level(self.states.get(fid, 0))) / float(GRAY_MAX)

    def levels(self) -> dict[str, float]:
        return {fid: float(state_level(v)) / float(GRAY_MAX) for fid, v in self.states.items()}

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "states": {k: normalize_state_value(v, grayscale=True) for k, v in self.states.items()},
            "hold_time": self.hold_time,
            "transition_time": self.transition_time,
            "transition_mode": self.transition_mode,
            "on_value": self.on_value,
            "off_value": self.off_value,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> MatrixSlide:
        raw_states = d.get("states") or {}
        return cls(
            name=str(d.get("name", "帧")),
            states={str(k): normalize_state_value(v, grayscale=True) for k, v in raw_states.items()},
            hold_time=float(d.get("hold_time", 2.0)),
            transition_time=float(d.get("transition_time", 0.5)),
            transition_mode=str(d.get("transition_mode", TRANS_CUT)),
            on_value=int(d.get("on_value", GRAY_MAX)),
            off_value=int(d.get("off_value", 0)),
            note=str(d.get("note", "")),
        )

    def clone(self) -> MatrixSlide:
        return copy.deepcopy(self)


@dataclass
class MatrixSlideshowConfig:
    """Headless Matrix Slideshow playback/shaping/gamma/BPM configuration."""

    group_id: str = ""
    group_name: str = "全部设备"
    ch_type: str = CH_PUMP
    play_mode: str = PLAY_LOOP
    global_on_value: int = -1
    global_off_value: int = -1
    output_shape: dict[str, Any] = field(default_factory=lambda: dict(OUTPUT_SHAPE_DEFAULTS))
    channel_profiles: dict[str, Any] = field(default_factory=dict)
    bpm_enabled: bool = False
    bpm: float = 120.0
    bpm_beats: int = 1
    output_gamma: dict[str, Any] = field(
        default_factory=lambda: {"enabled": False, "zone_count": 2, "gammas": [1.0, 1.0]}
    )
    video_source: str = "file"
    camera_device: int = 0
    video_in_point: int = 0
    video_out_point: int = 0
    video_direction: str = "forward"
    video_rate: float = 1.0
    video_warp_corners: list[Any] | None = None
    sample_mask_path: str = ""

    def effective_hold_time(self, frame: MatrixSlide) -> float:
        if self.bpm_enabled and self.bpm > 0.0:
            beat = 60.0 / float(self.bpm)
            return max(0.01, beat * max(1, int(self.bpm_beats)))
        return frame.hold_time

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "group_name": self.group_name,
            "ch_type": self.ch_type,
            "play_mode": self.play_mode,
            "global_on_value": self.global_on_value,
            "global_off_value": self.global_off_value,
            "output_shape": dict(self.output_shape or {}),
            "channel_profiles": dict(self.channel_profiles or {}),
            "bpm_enabled": bool(self.bpm_enabled),
            "bpm": float(self.bpm),
            "bpm_beats": int(self.bpm_beats),
            "output_gamma": dict(self.output_gamma or {}),
            "video_source": str(self.video_source or "file"),
            "camera_device": int(self.camera_device or 0),
            "video_in_point": int(self.video_in_point or 0),
            "video_out_point": int(self.video_out_point or 0),
            "video_direction": str(self.video_direction or "forward"),
            "video_rate": float(self.video_rate or 1.0),
            "video_warp_corners": list(self.video_warp_corners) if self.video_warp_corners else None,
            "sample_mask_path": str(self.sample_mask_path or ""),
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> MatrixSlideshowConfig:
        raw_gamma = d.get("output_gamma")
        if isinstance(raw_gamma, Mapping):
            gammas_dict = normalize_zone_gamma_dict(
                dict(enumerate(raw_gamma.get("gammas", (1.0, 1.0))))
                if isinstance(raw_gamma.get("gammas"), Sequence)
                else raw_gamma,
                zones=ZONE_MAX,
            )
            zcnt = max(1, min(ZONE_MAX, _safe_int(raw_gamma.get("zone_count", 2), default=2)))
            gamma_norm: dict[str, Any] = {
                "enabled": bool(raw_gamma.get("enabled", False)),
                "zone_count": zcnt,
                "gammas": [gammas_dict.get(i, 1.0) for i in range(zcnt)],
            }
        else:
            gamma_norm = {"enabled": False, "zone_count": 2, "gammas": [1.0, 1.0]}
        corners = d.get("video_warp_corners")
        return cls(
            group_id=str(d.get("group_id", "")),
            group_name=str(d.get("group_name", "全部设备")),
            ch_type=str(d.get("ch_type", CH_PUMP)),
            play_mode=str(d.get("play_mode", PLAY_LOOP)),
            global_on_value=_safe_int(d.get("global_on_value", -1), default=-1),
            global_off_value=_safe_int(d.get("global_off_value", -1), default=-1),
            output_shape=normalize_output_shape_dict(d.get("output_shape")),
            channel_profiles=dict(d.get("channel_profiles") or {}),
            bpm_enabled=bool(d.get("bpm_enabled", False)),
            bpm=_safe_float(d.get("bpm", 120.0), default=120.0, lo=1.0, hi=600.0),
            bpm_beats=_safe_int(d.get("bpm_beats", 1), default=1, minimum=1, maximum=64),
            output_gamma=gamma_norm,
            video_source=str(d.get("video_source", "file") or "file"),
            camera_device=_safe_int(d.get("camera_device", 0), minimum=0),
            video_in_point=_safe_int(d.get("video_in_point", 0), minimum=0),
            video_out_point=_safe_int(d.get("video_out_point", 0), minimum=0),
            video_direction=str(d.get("video_direction", "forward") or "forward"),
            video_rate=_safe_float(d.get("video_rate", 1.0), default=1.0, lo=0.1, hi=8.0),
            video_warp_corners=list(corners) if corners else None,
            sample_mask_path=str(d.get("sample_mask_path", "") or ""),
        )


SYMMETRIC_SPACE_PRESETS: Final[tuple[str, ...]] = (
    "空间菱形环波",
    "空间双菱环波",
    "空间方框同心",
    "空间中心绽放",
    "空间嵌套边框",
    "空间旋转菱形",
    "空间十字镜像",
    "空间轴线门控",
    "空间X镜像波",
    "空间Y镜像波",
    "空间对角镜像",
    "空间反对角镜像",
    "空间沙漏对称",
    "空间分裂镜面",
    "空间相位镜面",
    "空间四象限同步",
    "空间四角回声",
    "空间四源干涉",
    "空间多瓣脉冲",
    "空间万花轴线",
    "空间曼陀罗瓣",
    "空间花冠波纹",
    "空间同心十字",
    "空间旋向条纹",
    "空间径向点阵",
    "空间菱形棋盘",
    "空间呼吸砖格",
    "空间旋转网格",
    "空间水平镜像波",
    "空间垂直镜像波",
    "空间双轴推拉",
    "空间内外交替",
    "空间六轴雪花",
    "空间八轴花瓣",
    "空间扇区镜像",
    "空间扇区追逐",
    "空间星芒扩散",
    "空间星芒收缩",
    "空间环形开合",
    "空间环形追逐",
    "空间边缘呼吸",
    "空间中心呼吸",
    "空间左右对拍",
    "空间上下对拍",
    "空间对角对拍",
    "空间棋盘镜像",
    "空间风车四叶",
    "空间风车八叶",
    "空间波纹叠影",
    "空间涟漪交叉",
    "空间窗花开合",
    "空间窗花追逐",
    "空间双心扩散",
    "空间双心收缩",
    "空间边角穿梭",
    "空间对称雨幕",
    "空间对称火花",
    "空间对称阶梯",
    "空间十字扫掠",
    "空间双环呼吸",
)

LATTICE_MORPH_PRESETS: Final[tuple[str, ...]] = (
    "点阵倒V变三角",
    "点阵三角裂变",
    "点阵方块堆叠",
    "点阵阶梯漂移",
    "点阵俄罗斯I块",
    "点阵俄罗斯O块",
    "点阵俄罗斯T块",
    "点阵俄罗斯L块",
    "点阵俄罗斯J块",
    "点阵俄罗斯S块",
    "点阵俄罗斯Z块",
    "点阵斜坡堆积",
    "点阵折线行走",
    "点阵城墙起伏",
    "点阵塔形生长",
    "点阵碎片聚合",
    "点阵斜雨拼图",
    "点阵拼块旋转",
    "点阵缺口填充",
    "点阵蛇形拼接",
    "点阵山峰迁移",
    "点阵窗格变形",
    "点阵字形跳变",
    "点阵波块推进",
    "点阵双塔互换",
    "点阵三塔生长",
    "点阵阶梯折返",
    "点阵横条错位",
    "点阵竖条错位",
    "点阵斜条拼接",
    "点阵菱块漂移",
    "点阵十字拼块",
    "点阵圆环像素",
    "点阵边框游走",
    "点阵中心塌陷",
    "点阵中心聚合",
    "点阵棋块翻页",
    "点阵门形开合",
    "点阵桥形延展",
    "点阵箭头变阵",
    "点阵V形翻转",
    "点阵沙漏落点",
    "点阵瀑布堆积",
    "点阵火花归位",
    "点阵分子游走",
    "点阵蜂巢跳格",
    "点阵迷宫推进",
    "点阵锯齿幕布",
    "点阵双蛇交错",
    "点阵波峰堆叠",
    "点阵碎片爆开",
    "点阵碎片收拢",
    "点阵方阵旋页",
    "点阵四角拼图",
    "点阵回字变形",
    "点阵井字变形",
    "点阵雨滴扩散",
    "点阵岛屿漂移",
    "点阵月牙变形",
    "点阵皇冠起伏",
    "点阵城堡轮廓",
    "点阵脉冲拼块",
    "点阵折纸翻转",
    "点阵多米诺",
)

ASYMMETRIC_PPT_PRESETS: Final[tuple[str, ...]] = (
    "非对称斜切推进",
    "非对称单边扫线",
    "非对称右偏追逐",
    "非对称左偏追逐",
    "非对称错位阶梯",
    "非对称断点跑",
    "非对称蛇形缺口",
    "非对称斜门开合",
    "非对称偏心涟漪",
    "非对称边角流动",
    "非对称孤岛闪",
    "非对称交错窗格",
    "非对称折返走廊",
    "非对称斜雨扫",
    "非对称锯齿流",
    "非对称错拍波",
    "非对称跳格追逐",
    "非对称半场推进",
    "非对称偏心放射",
    "非对称偏心收缩",
    "非对称三角切片",
    "非对称斜向百叶",
    "非对称边缘绕行",
    "非对称中心偏移",
    "非对称双速追逐",
    "非对称碎片滑行",
    "非对称黑洞吸入",
    "非对称火花外溅",
    "非对称横向错层",
    "非对称纵向错层",
    "非对称波峰漂移",
    "非对称岛链跑",
    "非对称单翼展开",
    "非对称双翼错开",
    "非对称逆时针门",
    "非对称顺时针门",
    "非对称尾迹拖影",
    "非对称脉冲断续",
    "非对称扇形扫",
    "非对称镜外镜",
)

PARTICLE_PPT_PRESETS: Final[tuple[str, ...]] = (
    "粒子喷射",
    "粒子回落",
    "粒子旋涡",
    "粒子吸附",
    "粒子爆裂",
    "粒子雨滴",
    "粒子火花",
    "粒子彗尾",
    "粒子弹跳",
    "粒子漂移",
    "粒子风场",
    "粒子潮汐",
    "粒子扩散云",
    "粒子聚合云",
    "粒子双涡",
    "粒子星尘",
    "粒子瀑布",
    "粒子喷泉弧",
    "粒子斜抛",
    "粒子回旋镖",
    "粒子磁场线",
    "粒子环绕",
    "粒子边界反弹",
    "粒子中线穿越",
    "粒子随机游走",
    "粒子阶跃跳",
    "粒子光点群",
    "粒子流沙",
    "粒子烟花层",
    "粒子雨幕左右",
    "粒子雨幕上下",
    "粒子双向喷射",
    "粒子脉冲群",
    "粒子星轨",
    "粒子虫洞",
    "粒子散点追逐",
    "粒子涟漪核",
    "粒子重力井",
    "粒子横风",
    "粒子纵风",
)

SHAPE_SEQUENCE_PRESETS: Final[tuple[str, ...]] = (
    "形状圆到方",
    "形状方到菱",
    "形状三角展开",
    "形状十字收缩",
    "形状星芒旋转",
    "形状环形开口",
    "形状月牙漂移",
    "形状沙漏翻转",
    "形状箭头推进",
    "形状箭头回退",
    "形状门框开合",
    "形状窗格翻页",
    "形状皇冠起伏",
    "形状心形脉冲",
    "形状八瓣花",
    "形状四叶风车",
    "形状六边波",
    "形状井字裂变",
    "形状回字扩散",
    "形状S形游走",
    "形状Z形折返",
    "形状V形翻转",
    "形状X形扫",
    "形状双环互换",
    "形状中心空洞",
    "形状边框侵入",
    "形状斜切方块",
    "形状阶梯折叠",
    "形状多边变换",
    "形状波形边界",
    "形状碎片成形",
    "形状成形碎裂",
    "形状岛屿合并",
    "形状桥梁延展",
    "形状迷宫打开",
    "形状双塔升降",
    "形状山峰迁移",
    "形状瀑布轮廓",
    "形状皇冠闪",
    "形状星门",
)

RHYTHM_SEQUENCE_PRESETS: Final[tuple[str, ...]] = (
    "节奏四拍跑",
    "节奏八拍跑",
    "节奏切分闪",
    "节奏反拍闪",
    "节奏重拍全开",
    "节奏弱拍半开",
    "节奏三连追逐",
    "节奏摆动跑",
    "节奏鼓点爆闪",
    "节奏低频脉冲",
    "节奏高频碎闪",
    "节奏停顿推进",
    "节奏快慢交替",
    "节奏一强三弱",
    "节奏二强二弱",
    "节奏问答跑",
    "节奏左右问答",
    "节奏前后问答",
    "节奏中心回应",
    "节奏边缘回应",
    "节奏拍点填充",
    "节奏拍点清空",
    "节奏上升句",
    "节奏下降句",
    "节奏循环句",
    "节奏断奏句",
    "节奏连奏句",
    "节奏同步开合",
    "节奏错拍开合",
    "节奏半场对答",
    "节奏四段对答",
    "节奏分组切片",
    "节奏闪烁尾迹",
    "节奏重音涟漪",
    "节奏静默爆发",
    "节奏渐密",
    "节奏渐疏",
    "节奏三段爆点",
    "节奏环形鼓点",
    "节奏舞台收束",
)

BUILTIN_PRESETS: Final[dict[str, tuple[str, ...]]] = {
    "跑泉类": (
        "正跑",
        "反跑",
        "对跑",
        "增加跑",
        "减少跑",
        "放射跑",
        "收缩跑",
        "跑一次",
        "正跑双",
        "正跑三",
        "反跑双",
        "正跑半",
        "反跑半",
        "对跑合",
        "中心放射",
        "边缘收缩",
        "追逐跑",
        "三点追逐",
        "四点追逐",
    ),
    "波浪类": (
        "波浪跑",
        "双波浪",
        "三波浪",
        "宽波浪",
        "窄波浪",
        "反向波浪",
        "双向波浪",
        "呼吸波浪",
    ),
    "山型/锯齿": (
        "山型跑",
        "锯齿跑",
        "三角跑",
        "双山型",
        "锯齿双",
        "锯齿反",
        "阶梯跑",
        "反阶梯跑",
    ),
    "矩形/旗帜": (
        "矩形正跑",
        "矩形反跑",
        "旗帜跑",
        "向两边旗帜",
        "向中间旗帜",
        "矩形闪",
        "三旗帜",
        "旗帜追逐",
        "旗帜展开",
    ),
    "渐变类": (
        "渐开",
        "渐关",
        "慢升快降",
        "反向渐开",
        "反向渐关",
        "中心渐开",
        "边缘渐开",
        "快升慢降",
        "交替渐变",
    ),
    "间隔类": (
        "间1跑",
        "间2跑",
        "间3跑",
        "间4跑",
        "间隔追逐",
        "间隔渐开",
        "间隔渐关",
    ),
    "开合类": (
        "正开",
        "反开",
        "边开",
        "中开",
        "正关",
        "反关",
        "边关",
        "中关",
        "开合循环",
        "对开对关",
    ),
    "特殊类": (
        "全开全关",
        "奇偶交替",
        "三组轮换",
        "随机闪烁",
        "四组轮换",
        "五组轮换",
        "六组轮换",
        "奇偶追逐",
        "三组追逐",
        "随机闪烁2",
        "随机单点",
        "随机双点",
        "全闪",
        "慢闪",
        "节奏闪",
    ),
    "空间编组": (
        "前后交替",
        "前后追逐",
        "三段轮流",
        "四段轮流",
        "三段追逐",
        "四段追逐",
        "前后渐开",
        "分段闪烁",
        "分段渐亮",
        "分段渐灭",
    ),
    "对称空间": SYMMETRIC_SPACE_PRESETS,
    "点阵变形": LATTICE_MORPH_PRESETS,
    "非对称运动": ASYMMETRIC_PPT_PRESETS,
    "粒子物理": PARTICLE_PPT_PRESETS,
    "形状变形": SHAPE_SEQUENCE_PRESETS,
    "节奏编排": RHYTHM_SEQUENCE_PRESETS,
    "高级序列": (
        *DETAIL_SEQUENCE_IDS,
        "螺旋跑",
        "对角跑",
        "Z字跑",
        "棋盘闪",
        "十字展开",
        "菱形展开",
        "百叶窗",
        "像素雨",
        "涟漪扩散",
        "心跳脉冲",
        "呼吸渐变",
        "随机填充",
        "蛇形跑",
        "双螺旋",
        "星形展开",
        "螺旋反",
        "螺旋宽",
        "对角反",
        "Z字反",
        "螺旋开合",
        "涟漪反",
        "涟漪全",
        "双心跳",
        "呼吸慢",
        "呼吸快",
        "随机呼吸",
        "棋盘追逐",
        "棋盘渐开",
        "棋盘波浪",
        "棋盘闪2",
        "星形收缩",
        "星形闪",
        "双星展开",
        "蛇形双",
        "蛇形宽",
        "双螺旋反",
        "双螺旋宽",
        "随机填充2",
        "随机清除",
        "随机爆炸",
    ),
}

ALL_PRESET_NAMES: Final[tuple[str, ...]] = tuple(name for names in BUILTIN_PRESETS.values() for name in names)
SLIDE_ALL_PRESET_NAMES: Final[tuple[str, ...]] = ALL_PRESET_NAMES

SLIDE_PRESET_FAMILIES: Final[dict[str, tuple[str, ...]]] = {
    "BUILTIN_PRESETS": tuple(sorted(BUILTIN_PRESETS.keys())),
    "EXTENDED_PPT_PRESETS": (
        ASYMMETRIC_PPT_PRESETS + PARTICLE_PPT_PRESETS + SHAPE_SEQUENCE_PRESETS + RHYTHM_SEQUENCE_PRESETS
    ),
    "SPACE_PPT_PRESETS": SYMMETRIC_SPACE_PRESETS,
    "PARTICLE_PPT_PRESETS": PARTICLE_PPT_PRESETS,
    "ASYMMETRIC_PPT_PRESETS": ASYMMETRIC_PPT_PRESETS,
    "LATTICE_MORPH_PRESETS": LATTICE_MORPH_PRESETS,
    "RHYTHM_SEQUENCE_PRESETS": RHYTHM_SEQUENCE_PRESETS,
    "SHAPE_SEQUENCE_PRESETS": SHAPE_SEQUENCE_PRESETS,
    "SYMMETRIC_SPACE_PRESETS": SYMMETRIC_SPACE_PRESETS,
}

BUILTIN_SEQUENCES: Final[dict[str, dict[str, Any]]] = {name: {} for name in ALL_PRESET_NAMES}

__all__ = [
    "ALL_PRESET_NAMES",
    "ASYMMETRIC_PPT_PRESETS",
    "BUILTIN_PRESETS",
    "BUILTIN_SEQUENCES",
    "CH_DIMMER",
    "CH_PUMP",
    "CH_VALVE",
    "DAMPED_BOUNCE_ID",
    "DETAIL_SEQUENCE_IDS",
    "DUAL_CLOCK_ID",
    "ECHO_PHRASE_SEQUENCE_ID",
    "EUCLIDEAN_PHRASE_ID",
    "GATHER_RELEASE_SEQUENCE_ID",
    "GRAY_TRAIL_SEQUENCE_ID",
    "LATTICE_MORPH_PRESETS",
    "OVERLAP_WEAVE_ID",
    "PARTICLE_PPT_PRESETS",
    "PLAY_LOOP",
    "PLAY_ONCE",
    "PLAY_PINGPONG",
    "PLAY_RANDOM",
    "RHYTHM_SEQUENCE_PRESETS",
    "SEQUENCE_OPTION_DEFAULTS",
    "SHAPE_SEQUENCE_PRESETS",
    "SLIDE_ALL_PRESET_NAMES",
    "SLIDE_PLAY_MODES",
    "SLIDE_PRESET_FAMILIES",
    "SLIDE_SUPPORTED_CHANNELS",
    "SLIDE_TRANSITION_MODES",
    "SOFT_PEAK_SEQUENCE_ID",
    "SYMMETRIC_SPACE_PRESETS",
    "TRANS_CUT",
    "TRANS_FADE",
    "TRANS_SEQ_BOTH",
    "TRANS_SEQ_OFF",
    "TRANS_SEQ_ON",
    "TRANS_WIPE_BT",
    "TRANS_WIPE_IN",
    "TRANS_WIPE_LR",
    "TRANS_WIPE_OUT",
    "TRANS_WIPE_RL",
    "TRANS_WIPE_TB",
    "MatrixSlide",
    "MatrixSlideshowConfig",
    "normalize_sequence_options",
]
