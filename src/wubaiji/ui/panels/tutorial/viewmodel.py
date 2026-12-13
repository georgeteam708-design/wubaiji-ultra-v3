"""Pure headless ViewModel for the offline `tutorial` panel (ZERO Qt, ZERO QtWebEngine)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from html import escape, unescape
from pathlib import Path

from wubaiji.ui.theme.icons import resolve_repo_root
from wubaiji.ui.theme.tokens import CANVAS_PAPER_TOKENS, RHINE_PALETTE


@dataclass(frozen=True, slots=True)
class TutorialDocumentEntry:
    """Single offline HTML tutorial or built-in Chinese quick-reference chapter."""

    doc_id: str
    title: str
    category: str
    path: Path | None = None
    html_content: str = ""
    summary: str = ""
    anchors: tuple[str, ...] = ()


_CHAPTER = re.compile(r"""<section\s+class=["']chapter["']\s+id=["']([^"']+)["'][^>]*>""", re.IGNORECASE)
_TITLE = re.compile(r"<h2\b[^>]*>(.*?)</h2>", re.IGNORECASE | re.DOTALL)
_ANCHOR = re.compile(r"""\sid=["']([^"']+)["']""")


@lru_cache(maxsize=2)
def _read_manual(path: Path, _modified: int, _size: int) -> tuple[TutorialDocumentEntry, ...]:
    """Split only at the bundled document's top-level chapter markers.

    Keep the cover, nested sections, footer and every byte of chapter markup in
    order. The cache holds immutable strings, never a document tied to Qt's GUI.
    """
    source = path.read_text(encoding="utf-8-sig")
    chapters = tuple(_CHAPTER.finditer(source))
    stops = [match.start() for match in chapters] + [len(source)]
    front = source[: stops[0]]
    entries = [
        TutorialDocumentEntry(
            doc_id="user_manual",
            title="雾白纪 ULTRA 用户手册（完整离线版）",
            category="核心手册",
            path=path,
            html_content=front,
            summary="完整中文用户手册（离线 HTML，可直接在面板或系统浏览器中查阅）",
            anchors=tuple(_ANCHOR.findall(front)),
        )
    ]
    for i, marker in enumerate(chapters):
        body = source[stops[i] : stops[i + 1]]
        heading = _TITLE.search(body)
        name = unescape(re.sub("<[^>]+>", "", heading[1])).strip() if heading else marker[1]
        entries.append(
            TutorialDocumentEntry(
                doc_id=f"chapter:{marker[1]}",
                title=name,
                category="手册章节",
                path=path,
                html_content=body,
                anchors=tuple(_ANCHOR.findall(body)),
            )
        )
    return tuple(entries)


def _render_card_html(title: str, category: str, lead: str, sections: tuple[tuple[str, tuple[str, ...]], ...]) -> str:
    """Render a crisp Warm-Ivory HTML reference card using canonical theme tokens."""
    bg = CANVAS_PAPER_TOKENS["card"]
    border = CANVAS_PAPER_TOKENS["grid_minor"]
    ink = RHINE_PALETTE["ink"]
    muted = RHINE_PALETTE["muted"]
    accent = RHINE_PALETTE["accent"]
    tint = CANVAS_PAPER_TOKENS["bed_topview"]

    parts: list[str] = [
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'></head>",
        (
            f'<body style=\'background:{bg};color:{ink};font-family:"Microsoft YaHei UI",sans-serif;'
            "margin:14px;line-height:1.65;'>"
        ),
        (
            f"<div style='display:inline-block;padding:2px 8px;border-radius:4px;"
            f"background:{tint};border:1px solid {border};color:{accent};font-size:12px;font-weight:600;'>"
            f"{escape(category)}</div>"
        ),
        f"<h2 style='margin:8px 0 6px 0;color:{ink};'>{escape(title)}</h2>",
        f"<p style='color:{muted};margin:0 0 12px 0;'>{escape(lead)}</p>",
    ]
    for heading, bullets in sections:
        parts.append(
            f"<div style='background:{tint};border:1px solid {border};border-radius:6px;"
            "padding:10px 12px;margin-bottom:10px;'>"
        )
        parts.append(f"<h3 style='margin:0 0 6px 0;font-size:14px;color:{ink};'>{escape(heading)}</h3>")
        parts.append("<ul style='margin:0;padding-left:18px;'>")
        for item in bullets:
            parts.append(f"<li style='margin:3px 0;'>{escape(item)}</li>")
        parts.append("</ul></div>")
    parts.append("</body></html>")
    return "".join(parts)


_BUILTIN_CHAPTER_SPECS: tuple[tuple[str, str, str, str, tuple[tuple[str, tuple[str, ...]], ...]], ...] = (
    (
        "guide:workspaces",
        "快速上手：六大工作区与极简模式",
        "工作区导航",
        "3D建造、编曲、控制、划船机、四分屏与极简模式切换指南",
        (
            (
                "五大经典工作区（Ctrl+Shift+1 ~ 5）",
                (
                    "3D 建造 (construction)：舞台设备选型、属性微调与实时 DX12 视口预览。",
                    "编曲与时间线 (arrangement)：多态音轨/DMX 时间线、编程器与节目管理。",
                    "控制接入与输出 (control)：Art-Net 4 / sACN / BEYOND SNTC 配接与网络监视。",
                    "平面编排舞台 (oarsmen)：>= 92% 视口占比的划船机编排与路径协同舞台。",
                    "四分屏全能 (quad)：三维视口、TopView 俯视图、时间线与编程器四象限协同。",
                ),
            ),
            (
                "极简模式（Ctrl+Shift+M）与 FLIP 过渡",
                (
                    "一键切换至「统一效果创作台 / 效果存储台 / 极简时间线」三联工作区。",
                    "顶部保留唯一工作区栏 Main_Work_Areas，面板切换通过菜单「面板(&P)」按需展开。",
                ),
            ),
        ),
    ),
    (
        "guide:stage_3d",
        "3D 舞台引擎：三模式渲染与相机操控",
        "三维仿真",
        "DX12 三大视觉模式、喷泉水幕粒子、相机交互与离线视频导出",
        (
            (
                "三大视觉模式与软油画滤镜",
                (
                    "3A 幻想 (Mode 0)：物理大气散射、体积光束、实时水面反射与海洋频谱。",
                    "2D 平面 (Mode 1)：高对比度舞台施工与水型走位俯视校验。",
                    "原神卡通 (Mode 2)：风格化赛璐璐着色与可选柔和 Kuwahara 笔触。",
                ),
            ),
            (
                "视口相机与独立 3D 进程",
                (
                    "围绕光标指向点旋转、朝向光标缩放、平移光标锚点锁定，并自动回写工程相机状态。",
                    "支持通过 `--fountain3d` 启动独立 NNG Named Pipe 3D 视口，或导出 720p–4K 24–120fps 离线渲染视频。",
                ),
            ),
        ),
    ),
    (
        "guide:dmx_mixer",
        "15 层 DMX 混音与编程器工作流",
        "编排核心",
        "BASE / SHAPE / CLIP 15 层混合顺序、88 字段 Clip 与 O(变更) 撤销",
        (
            (
                "15 层精确混合优先级",
                (
                    "BASE (0..3, LTP 升序)：推子 (fader) → 编程器 (programmer) → 测试台 (tester) → 关联器 (linker)。",
                    "SHAPE (4..11)：效果预设、自动效果、矩阵幻灯片、音频矩阵、音频调制、摇杆、Clip 轨迹、ML 实验。",
                    "CLIP (12..14, 覆写)：Clip 回放 → Clip 预览 → 时间线主输出。",
                ),
            ),
            (
                "效果库与零损耗持久化",
                (
                    "内置 1,060 个效果预设、427 个矩阵幻灯片预设、51 种像素模式与 40 个关联器预设。",
                    "所有编辑通过不可变 ProjectDocument 提交，支持亚毫秒级结构共享撤回/重做与原子保存。",
                ),
            ),
        ),
    ),
    (
        "guide:spatial_oarsmen",
        "空间编排、划船机与路径动画",
        "空间动效",
        "9 种队形生成器、二阶弹簧动力学与 RouteAnimator 路径编排",
        (
            (
                "划船机平面舞台与队形生成",
                (
                    "支持 9 种几何队形生成器（线阵、圆环、网格、螺旋、弧扇等）与 120Hz 空间姿态同步。",
                    "SecondOrderDynamics(f=3.2, z=0.88, r=0.15) 提供顺滑物理阻尼与零跳变目标追踪。",
                ),
            ),
            (
                "RouteAnimator 与 TopView 俯视联动",
                ("在 TopView 俯视图与路径编排面板中直接绘制样条轨迹，实时映射到设备云台与水泵通道。",),
            ),
        ),
    ),
    (
        "guide:network_safety",
        "网络输出协议与 6 态安全联锁",
        "硬件播控",
        "Art-Net 4 / sACN E1.31 / BEYOND SNTC UDP 8405 与水泵/火效安全联锁",
        (
            (
                "统一硬件输出边界 (IDmxTransport)",
                (
                    (
                        "15 层混音 → XY 物理坐标系变换 → 监视快照 → Grand Master → 输出平滑 → "
                        "6 态安全联锁 → 通道过滤 → 硬件发包。"
                    ),
                    "支持 Art-Net 4（默认端口 6454）、sACN E1.31、Pangolin BEYOND SNTC（UDP 8405）及虚拟回环测试。",
                ),
            ),
            (
                "紧急 Blackout 与 6 态安全联锁",
                ("任意时刻可通过状态栏或「网络 ▸ 紧急 Blackout」瞬时切断实时输出并校验水泵/压头联锁状态。",),
            ),
        ),
    ),
    (
        "guide:codecs_ai",
        "多格式工程互通、AI 编排与 FastMCP",
        "生态扩展",
        ".dmxt / .depence / MVR / GDTF / OTIO / CSV 配接表与 55 个 MCP 工具",
        (
            (
                "无损格式编解码器",
                (
                    (
                        "完整支持 .dmxt (v1/v2/v3)、.depence / .dfix、MVR 1.6 & GDTF 1.2、"
                        "OpenTimelineIO (.otio) 及配接表 CSV。"
                    ),
                    "支持预充能 lead_ms=0.0 与灯效跟踪 max_brightness=0 等显式零值精确保留。",
                ),
            ),
            (
                "AI 助手与内嵌 FastMCP 服务",
                (
                    "支持本地 llama.cpp（受限文法校验）与云端 OpenAI 兼容模型，所有改动均经策略护栏审查。",
                    "通过 `--mcp` 启动 55 个内嵌 FastMCP 工具与 `qascade://application` 只读上下文资源。",
                ),
            ),
        ),
    ),
)


class TutorialViewModel:
    """Indexes `assets/tutorial/用户手册.html` and original built-in Chinese reference chapters."""

    def __init__(self, *, repo_root: Path | None = None) -> None:
        self._repo_root = repo_root if repo_root is not None else resolve_repo_root()
        self._entries: tuple[TutorialDocumentEntry, ...] = self._scan_docs()

    def _scan_docs(self) -> tuple[TutorialDocumentEntry, ...]:
        items: list[TutorialDocumentEntry] = []
        manual = self.manual_path()
        pages: tuple[TutorialDocumentEntry, ...] = ()
        if manual:
            try:
                info = manual.stat()
                pages = _read_manual(manual, info.st_mtime_ns, info.st_size)
            except (OSError, UnicodeError):
                # Preserve the built-in chapters even on an incomplete installation.
                pages = ()
        items.extend(pages[:1])
        for doc_id, title, category, summary, sections in _BUILTIN_CHAPTER_SPECS:
            items.append(
                TutorialDocumentEntry(
                    doc_id=doc_id,
                    title=title,
                    category=category,
                    path=None,
                    html_content=_render_card_html(title, category, summary, sections),
                    summary=summary,
                )
            )
        items.extend(pages[1:])
        return tuple(items)

    def manual_path(self) -> Path | None:
        """Return the resolved path to `assets/tutorial/用户手册.html` if present."""
        manual = self._repo_root / "assets" / "tutorial" / "用户手册.html"
        return manual if manual.is_file() else None

    def list_entries(self, query: str = "") -> tuple[TutorialDocumentEntry, ...]:
        q = query.strip().lower()
        if not q:
            return self._entries
        return tuple(
            e
            for e in self._entries
            if q in e.title.lower() or q in e.doc_id.lower() or q in e.category.lower() or q in e.summary.lower()
        )

    def default_entry(self) -> TutorialDocumentEntry | None:
        return self._entries[0] if self._entries else None
