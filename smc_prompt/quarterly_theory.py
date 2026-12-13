"""Facade kompatibilitas Quarterly Theory yang mere-ekspor tiga sub-domain kohesif.

Implementasi dipecah berdasarkan domainnya:
- ``smc_prompt.qt_clock``: konversi zona waktu, jadwal preset, dan status siklus waktu.
- ``smc_prompt.qt_context``: ekstraksi True Opens, range sesi, likuiditas kunci, & format blok.
- ``smc_prompt.ssmt_detector``: deteksi Sequential SMT (Normal/Hidden) & Cracks lanjutan.
"""

from __future__ import annotations

from .qt_clock import (
    PRESET_QT_SCHEDULES,
    NextPresetSlot,
    PresetScheduleSlot,
    PresetScheduleSpec,
    QTLevel,
    QTQuarter,
    QuarterlyAssessment,
    QuarterlySnapshot,
    describe_qt_moment,
    evaluate_qt_timing,
    find_next_preset_slot,
    format_alternative_presets_label,
    format_next_preset_slot,
    format_preset_schedule_local,
    format_qt_cli_custom_info,
    format_qt_cli_info,
    format_qt_cli_warning,
    format_qt_schedule_report,
    format_qt_status_line,
    infer_preset_from_intervals,
    resolve_local_timezone,
    suggest_alternative_presets,
)
from .qt_context import (
    ALL_OPEN_DEFS,
    CORE_OPEN_DEFS,
    EXTENDED_OPEN_DEFS,
    AsiaQ1Range,
    KeyLiquidityPair,
    QuarterlyPriceContext,
    TrueOpenLevel,
    _format_sweep_status,
    classify_asia_q1_barometer,
    extract_qt_price_context,
    format_qt_context_block,
    interval_minutes,
)
from .ssmt_detector import (
    SSMTResult,
    detect_advanced_smt_cracks,
    detect_sequential_smt,
    quarter_bucket_key,
)

__all__ = [
    "ALL_OPEN_DEFS",
    "AsiaQ1Range",
    "CORE_OPEN_DEFS",
    "EXTENDED_OPEN_DEFS",
    "KeyLiquidityPair",
    "NextPresetSlot",
    "PRESET_QT_SCHEDULES",
    "PresetScheduleSlot",
    "PresetScheduleSpec",
    "QTLevel",
    "QTQuarter",
    "QuarterlyAssessment",
    "QuarterlyPriceContext",
    "QuarterlySnapshot",
    "SSMTResult",
    "TrueOpenLevel",
    "_format_sweep_status",
    "classify_asia_q1_barometer",
    "describe_qt_moment",
    "detect_advanced_smt_cracks",
    "detect_sequential_smt",
    "evaluate_qt_timing",
    "extract_qt_price_context",
    "find_next_preset_slot",
    "format_alternative_presets_label",
    "format_next_preset_slot",
    "format_preset_schedule_local",
    "format_qt_cli_custom_info",
    "format_qt_cli_info",
    "format_qt_cli_warning",
    "format_qt_context_block",
    "format_qt_schedule_report",
    "format_qt_status_line",
    "infer_preset_from_intervals",
    "interval_minutes",
    "quarter_bucket_key",
    "resolve_local_timezone",
    "suggest_alternative_presets",
]
