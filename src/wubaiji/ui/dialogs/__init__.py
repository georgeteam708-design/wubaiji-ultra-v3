"""Wubaiji ULTRA v3 commercial-grade dialogs package & DIALOG_REGISTRY."""

from __future__ import annotations

from wubaiji.ui.dialogs.about_licenses_dialog import AboutLicensesDialog
from wubaiji.ui.dialogs.catalog import (
    DIALOG_CATALOG,
    DIALOG_REGISTRY,
    LEGACY_DIALOG_DISPOSITION,
    DialogSpec,
    resolve_dialog_class,
)
from wubaiji.ui.dialogs.environment_3d_dialog import Environment3DDialog
from wubaiji.ui.dialogs.fixture_profile_dialog import FixtureProfileDialog
from wubaiji.ui.dialogs.hydraulic_dialog import HydraulicNetworkDialog
from wubaiji.ui.dialogs.import_export_dialogs import (
    CodecExportDialog,
    CodecImportDialog,
    CodecSummaryDialog,
)
from wubaiji.ui.dialogs.safety_interlock_dialog import SafetyInterlockDialog
from wubaiji.ui.dialogs.settings_dialog import SettingsDialog
from wubaiji.ui.dialogs.task_progress import TaskContext, TaskProgressDialog
from wubaiji.ui.dialogs.video_export import VideoExportConfig, VideoExportDialog

__all__ = [
    "DIALOG_CATALOG",
    "DIALOG_REGISTRY",
    "LEGACY_DIALOG_DISPOSITION",
    "AboutLicensesDialog",
    "CodecExportDialog",
    "CodecImportDialog",
    "CodecSummaryDialog",
    "DialogSpec",
    "Environment3DDialog",
    "FixtureProfileDialog",
    "HydraulicNetworkDialog",
    "SafetyInterlockDialog",
    "SettingsDialog",
    "TaskContext",
    "TaskProgressDialog",
    "VideoExportConfig",
    "VideoExportDialog",
    "resolve_dialog_class",
]
