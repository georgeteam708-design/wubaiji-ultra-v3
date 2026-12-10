"""Dialog catalog registry (`DIALOG_REGISTRY`) indexing every v3 dialog and legacy parity mapping."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class DialogSpec:
    """Catalog metadata entry for a v3 dialog."""

    dialog_id: str
    title: str
    module_path: str
    class_name: str
    category: str
    legacy_aliases: tuple[str, ...] = ()


DIALOG_CATALOG: tuple[DialogSpec, ...] = (
    DialogSpec(
        dialog_id="task_progress",
        title="后台任务进度",
        module_path="wubaiji.ui.dialogs.task_progress",
        class_name="TaskProgressDialog",
        category="core",
    ),
    DialogSpec(
        dialog_id="video_export",
        title="导出三维渲染视频 (Depence R4)",
        module_path="wubaiji.ui.dialogs.video_export",
        class_name="VideoExportDialog",
        category="export",
        legacy_aliases=("DepenceVideoExportDialog",),
    ),
    DialogSpec(
        dialog_id="settings",
        title="应用程序设置",
        module_path="wubaiji.ui.dialogs.settings_dialog",
        class_name="SettingsDialog",
        category="preferences",
        legacy_aliases=(
            "AppSettingsDialog",
            "ShortcutsDialog",
            "DeepSeekChatSettings",
            "AiApiSettingsDialog",
            "McpConnectionDialog",
            "LocalAiConnectionDialog",
        ),
    ),
    DialogSpec(
        dialog_id="codec_import",
        title="格式导入向导",
        module_path="wubaiji.ui.dialogs.import_export_dialogs",
        class_name="CodecImportDialog",
        category="codecs",
        legacy_aliases=("OFLImporterDialog",),
    ),
    DialogSpec(
        dialog_id="codec_export",
        title="格式导出向导",
        module_path="wubaiji.ui.dialogs.import_export_dialogs",
        class_name="CodecExportDialog",
        category="codecs",
    ),
    DialogSpec(
        dialog_id="codec_summary",
        title="导入/导出摘要",
        module_path="wubaiji.ui.dialogs.import_export_dialogs",
        class_name="CodecSummaryDialog",
        category="codecs",
    ),
    DialogSpec(
        dialog_id="environment_3d",
        title="三维环境与 Look v2",
        module_path="wubaiji.ui.dialogs.environment_3d_dialog",
        class_name="Environment3DDialog",
        category="scene3d",
        legacy_aliases=("B390PerformanceDialog",),
    ),
    DialogSpec(
        dialog_id="safety_interlock",
        title="安全互锁规则与状态",
        module_path="wubaiji.ui.dialogs.safety_interlock_dialog",
        class_name="SafetyInterlockDialog",
        category="network_safety",
        legacy_aliases=("FilterEditDialog", "SntcSyncDialog", "BeyondPreviewClockDialog"),
    ),
    DialogSpec(
        dialog_id="hydraulic_network",
        title="水力管网与 ALC 2.0",
        module_path="wubaiji.ui.dialogs.hydraulic_dialog",
        class_name="HydraulicNetworkDialog",
        category="fixtures",
    ),
    DialogSpec(
        dialog_id="fixture_profile",
        title="设备类型编辑器",
        module_path="wubaiji.ui.dialogs.fixture_profile_dialog",
        class_name="FixtureProfileDialog",
        category="patch",
        legacy_aliases=(
            "FixtureDefDialog",
            "_RenumberDialog",
            "CompositeDeviceDialog",
            "FixtureSelectDialog",
            "_GroupEditDialog",
        ),
    ),
    DialogSpec(
        dialog_id="about_licenses",
        title="关于与开源许可 (MIT + LGPL + SBOM)",
        module_path="wubaiji.ui.dialogs.about_licenses_dialog",
        class_name="AboutLicensesDialog",
        category="help",
    ),
)

DIALOG_REGISTRY: dict[str, DialogSpec] = {spec.dialog_id: spec for spec in DIALOG_CATALOG}

# Maps all 51 legacy QDialog names from `feature_ui_parity_manifest.json` to v3 owners
# (either a v3 dialog_id or a unified v3 panel_id/shell component).
LEGACY_DIALOG_DISPOSITION: dict[str, str] = {
    "AppSettingsDialog": "dialog:settings",
    "BeyondPreviewClockDialog": "panel:network",
    "_ClipDraftEditor": "panel:clip_studio",
    "CardParamDialog": "panel:clip_studio",
    "BindClipsDialog": "panel:clip_studio",
    "NoteTextDialog": "panel:clip_studio",
    "MasterTransitionDialog": "panel:clip_studio",
    "CommandPalette": "shell:command_palette",
    "CompositeDeviceDialog": "panel:fixture_groups",
    "DeepSeekChatSettings": "panel:ai_chat",
    "AiEffectGenerateDialog": "panel:ai_chat",
    "AiApiSettingsDialog": "panel:ai_chat",
    "B390PerformanceDialog": "dialog:environment_3d",
    "FixtureSelectDialog": "panel:fixture_groups",
    "_GroupEditDialog": "panel:fixture_groups",
    "DepenceVideoExportDialog": "dialog:video_export",
    "ScreenRegionSelectorDialog": "panel:joystick",
    "ExternalJoystickDialog": "panel:joystick",
    "ExternalJoystickConfigDialog": "panel:joystick",
    "BindingMappingDialog": "panel:joystick",
    "BindingManagerDialog": "panel:joystick",
    "AxisDetectPopup": "panel:joystick",
    "MultiAxisDetectPopup": "panel:joystick",
    "LocalAiConnectionDialog": "panel:ai_chat",
    "FilterEditDialog": "panel:monitor",
    "MatrixFormulaCard": "panel:matrix",
    "McpConnectionDialog": "panel:ai_chat",
    "OFLImporterDialog": "dialog:codec_import",
    "FixtureDefDialog": "dialog:fixture_profile",
    "_RenumberDialog": "panel:patch",
    "PatternEditorDialog": "panel:matrix",
    "PointGridDialog": "panel:topview",
    "PointLayoutEditor": "panel:topview",
    "ChannelPickerDialog": "panel:processor",
    "BatchGenerateDialog": "panel:processor",
    "SubDeviceTypeDialog": "panel:processor",
    "ColorMixEditor": "panel:programmer",
    "_SendToTimelineDialog": "panel:programmer",
    "FixtureSheetDialog": "panel:programmer",
    "AudioModDialog": "panel:route_animator",
    "TrainManagerDialog": "panel:route_animator",
    "ThrottleEnvelopeDialog": "panel:route_animator",
    "LoopSpanDialog": "panel:route_animator",
    "SmoothPreviewDialog": "panel:route_animator",
    "SpeedProfileDialog": "panel:route_animator",
    "ShortcutsDialog": "dialog:settings",
    "SntcSyncDialog": "panel:network",
    "_TimingDialog": "panel:timeline",
    "TimelineSelectionShiftDialog": "panel:timeline",
    "TrackConfigDialog": "panel:timeline",
    "TransitionOptimizerDialog": "panel:timeline",
}


def resolve_dialog_class(dialog_id: str) -> type[Any]:
    """Lazily import and return the QDialog class for `dialog_id`."""
    import importlib

    spec = DIALOG_REGISTRY.get(dialog_id)
    if spec is None:
        raise KeyError(f"Unknown dialog_id: {dialog_id}")
    mod = importlib.import_module(spec.module_path)
    return getattr(mod, spec.class_name)
