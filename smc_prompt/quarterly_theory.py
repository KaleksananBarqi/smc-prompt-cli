"""Evaluasi waktu, level harga, dan siklus Quarterly Theory (DST-aware).

Modul ini menyediakan evaluasi waktu deterministik berbasis ``zoneinfo`` serta
ekstraksi fakta Quarterly Theory (True Opens, Asia Q1 Range, dan Sequential SMT)
dari deret candle tertutup untuk disuntikkan ke payload prompt LLM.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from decimal import Decimal
from typing import Literal, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import config as cfg
from .models import Candle, FVGDirection, SwingPoint, SwingType
from .ny_session import (
    NY_TZ_NAME,
    is_ny_equity_open_chaos,
    qt_killzone_tag,
    qt_silver_bullet_tag,
)
from .structure_analyzer import (
    compute_level_status_with_age,
    compute_sd_projections,
    detect_fvg,
    detect_mss_events,
    detect_swings,
)

_CRYPTO_PROVIDERS: frozenset[str] = frozenset(
    {
        cfg.PROVIDER_BINANCE,
        cfg.PROVIDER_BITUNIX,
        cfg.PROVIDER_MEXC,
        cfg.PROVIDER_GATE,
    }
)

_ID_TZ_ABBR: dict[str, str] = {
    "Asia/Jakarta": "WIB",
    "Asia/Pontianak": "WIB",
    "Asia/Makassar": "WITA",
    "Asia/Ujung_Pandang": "WITA",
    "Asia/Jayapura": "WIT",
}

QTLevel = Literal["IDEAL", "INFO", "WARN"]
QTQuarter = Literal["Q1", "Q2", "Q3", "Q4"]

_DAY_ABBR: tuple[str, ...] = ("Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min")

_DAILY_QUARTERS: tuple[tuple[QTQuarter, str], ...] = (
    ("Q1", "Asia"),
    ("Q2", "London"),
    ("Q3", "NY AM"),
    ("Q4", "NY PM"),
)

_WEEKLY_QUARTER_LABELS: dict[int, str] = {
    0: "Q1 (Senin)",
    1: "Q2 (Selasa)",
    2: "Q3 (Rabu)",
    3: "Q4 (Kamis)",
    4: "Jumat (Non-Q)",
    5: "Akhir Pekan",
    6: "Akhir Pekan",
}


@dataclass(frozen=True)
class QuarterlySnapshot:
    """Potret siklus Quarterly Theory pada satu titik waktu tertentu."""

    moment_utc: datetime
    ny_time: datetime
    local_time: datetime
    local_tz_name: str
    local_tz_abbr: str
    ny_tz_abbr: str
    season_label: str
    daily_quarter: QTQuarter
    daily_session: str
    cycle_90m_quarter: QTQuarter
    cycle_90m_window_ny: str
    weekly_quarter: str
    shifted_weekday: int
    macro_window: str | None
    is_best_ny_90m: bool
    is_fx_weekend: bool
    silver_bullet_window: str | None = None
    yearly_quarter: QTQuarter = "Q1"
    quarterly_quarter: QTQuarter = "Q1"
    monthly_quarter: str = "Q1"
    micro_quarter: QTQuarter = "Q1"
    is_ny_open_chaos: bool = False

    @property
    def is_friday_qt(self) -> bool:
        """Kembalikan ``True`` apabila waktu NY berada pada hari Jumat QT atau kalender Jumat."""

        return self.shifted_weekday == 4 or self.ny_time.weekday() == 4

    def active_time_guards(self) -> tuple[str, ...]:
        """Kembalikan daftar fakta guard jendela waktu QT yang sedang aktif."""

        guards: list[str] = []
        if self.is_ny_open_chaos:
            guards.append("NY Equity Open Chaos (09:30–10:00 NY)")
        if self.daily_quarter in ("Q2", "Q3") and self.cycle_90m_quarter == "Q1":
            guards.append("90m Q1 Pra-True Open")
        if self.is_friday_qt:
            guards.append("Friday Reversal/Profit-Taking Risk")
        return tuple(guards)


def _describe_silver_bullet_window(ny_dt: datetime) -> str | None:
    tag = qt_silver_bullet_tag(ny_dt)
    if tag == "SB-LDN":
        return "03:00–04:00 NY (London Silver Bullet)"
    if tag == "SB-AM":
        return "10:00–11:00 NY (NY AM Silver Bullet)"
    if tag == "SB-PM":
        return "14:00–15:00 NY (NY PM Silver Bullet)"
    return None


@dataclass(frozen=True)
class PresetScheduleSlot:
    """Satu slot waktu saran Quarterly Theory dalam zona waktu New York."""

    start_hour: int
    start_min: int
    end_hour: int | None = None
    end_min: int | None = None
    weekday: int | None = None  # 0=Senin..6=Minggu di NY; None = harian
    note: str | None = None


@dataclass(frozen=True)
class PresetScheduleSpec:
    """Spesifikasi jadwal saran QT dan ringkasan tujuan untuk satu preset."""

    preset: str
    slots_ny: tuple[PresetScheduleSlot, ...]
    purpose: str


@dataclass(frozen=True)
class NextPresetSlot:
    """Kemunculan slot jadwal preset terdekat berikutnya dalam waktu New York."""

    start_ny: datetime
    end_ny: datetime | None = None
    note: str | None = None


#: Jadwal saran per preset gaya trading berbasis waktu New York (single source of truth).
PRESET_QT_SCHEDULES: dict[str, PresetScheduleSpec] = {
    cfg.PRESET_INTRADAY: PresetScheduleSpec(
        preset=cfg.PRESET_INTRADAY,
        slots_ny=(
            PresetScheduleSlot(0, 1, 1, 31, note="PENDING"),
            PresetScheduleSlot(6, 1, 7, 31, note="Eksekusi"),
        ),
        purpose="1–2x prompt/hari: peta PENDING di awal London, eksekusi setelah sweep menuju target likuiditas utama sesi NY.",
    ),
    cfg.PRESET_SNIPER: PresetScheduleSpec(
        preset=cfg.PRESET_SNIPER,
        slots_ny=(
            PresetScheduleSlot(1, 31),
            PresetScheduleSlot(7, 31),
            PresetScheduleSlot(9, 1),
        ),
        purpose="Pasca True London (01:30), True NY (07:30), & gerbang 09:00–10:30 NY dengan SL ketat.",
    ),
    cfg.PRESET_BALANCED: PresetScheduleSpec(
        preset=cfg.PRESET_BALANCED,
        slots_ny=(
            PresetScheduleSlot(2, 1),
            PresetScheduleSlot(6, 1),
            PresetScheduleSlot(8, 1),
        ),
        purpose="Sinkron Daily Sync 15m (40 candle 15m memuat penuh sesi Asia & London).",
    ),
    cfg.PRESET_SWING: PresetScheduleSpec(
        preset=cfg.PRESET_SWING,
        slots_ny=(
            PresetScheduleSlot(0, 1, weekday=1, note="Weekly Q2"),
            PresetScheduleSlot(0, 1, weekday=2, note="Weekly Q3"),
        ),
        purpose="Fokus ekspansi mingguan pasca True Week Open (Senin 18:00 NY); hindari swing baru Kamis sore/Jumat.",
    ),
    cfg.PRESET_SCALP: PresetScheduleSpec(
        preset=cfg.PRESET_SCALP,
        slots_ny=(
            PresetScheduleSlot(3, 1, 3, 16),
            PresetScheduleSlot(7, 31),
            PresetScheduleSlot(8, 35),
            PresetScheduleSlot(9, 1, 9, 35),
        ),
        purpose="Tangkap sweep 90m Q1/Q2 & konfirmasi 5m di London Q3 / NY 09:00–10:30 NY.",
    ),
}


@dataclass(frozen=True)
class QuarterlyAssessment:
    """Hasil evaluasi kesesuaian waktu Quarterly Theory terhadap preset aktif."""

    snapshot: QuarterlySnapshot
    level: QTLevel
    preset: str
    headline: str
    detail: str
    next_ideal_hint: str
    extra_notes: tuple[str, ...] = ()
    recommended_hours_local: str = ""
    next_slot_hint: str = ""
    alternative_level: QTLevel | None = None
    alternative_presets: tuple[str, ...] = ()


def resolve_local_timezone(
    tz_override: str | None = None,
) -> tuple[ZoneInfo, str, str | None]:
    """Tentukan zona waktu lokal dengan urutan: ``tz_override`` > env > default WIB."""

    raw_override = tz_override.strip() if tz_override else ""
    raw_env = os.environ.get(cfg.ENV_LOCAL_TZ, "").strip()
    candidate = raw_override or raw_env or cfg.DEFAULT_LOCAL_TZ

    try:
        return ZoneInfo(candidate), candidate, None
    except (ZoneInfoNotFoundError, ValueError):
        source_label = "flag --tz" if raw_override else f"env {cfg.ENV_LOCAL_TZ}"
        warning = (
            f"Zona waktu '{candidate}' dari {source_label} tidak dikenal; "
            f"menggunakan default '{cfg.DEFAULT_LOCAL_TZ}' (WIB)."
        )
        return ZoneInfo(cfg.DEFAULT_LOCAL_TZ), cfg.DEFAULT_LOCAL_TZ, warning


def _format_tz_abbr(dt: datetime, tz_name: str) -> str:
    if tz_name in _ID_TZ_ABBR:
        return _ID_TZ_ABBR[tz_name]
    abbr = dt.tzname()
    return abbr if abbr else tz_name


def _format_hm(minutes_of_day: int) -> str:
    m = minutes_of_day % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def _format_window_pair(
    start_ny: datetime,
    end_ny: datetime,
    local_tz: tzinfo | None,
    local_abbr: str,
) -> str:
    """Format rentang waktu dalam zona Lokal dan NY secara bersamaan."""

    start_loc = start_ny.astimezone(local_tz)
    end_loc = end_ny.astimezone(local_tz)
    ny_abbr = start_ny.tzname() or "NY"
    if start_ny.date() != end_ny.date():
        loc_str = (
            f"{_DAY_ABBR[start_loc.weekday()]} {start_loc:%H:%M}–"
            f"{_DAY_ABBR[end_loc.weekday()]} {end_loc:%H:%M} {local_abbr}"
        )
        ny_str = (
            f"{_DAY_ABBR[start_ny.weekday()]} {start_ny:%H:%M}–"
            f"{_DAY_ABBR[end_ny.weekday()]} {end_ny:%H:%M} {ny_abbr}"
        )
        return f"{loc_str} ({ny_str})"
    return (
        f"{start_loc:%H:%M}–{end_loc:%H:%M} {local_abbr} "
        f"({start_ny:%H:%M}–{end_ny:%H:%M} {ny_abbr})"
    )


def _next_ny_window(
    ny_now: datetime,
    start_hour: int,
    start_min: int,
    duration_minutes: int,
) -> tuple[datetime, datetime]:
    """Hitung kemunculan terdekat berikutnya dari suatu jendela waktu NY."""

    ny_tz = ZoneInfo(NY_TZ_NAME)
    candidate_start = datetime.combine(
        ny_now.date(), time(start_hour, start_min), tzinfo=ny_tz
    )
    if candidate_start <= ny_now:
        candidate_start = datetime.combine(
            ny_now.date() + timedelta(days=1),
            time(start_hour, start_min),
            tzinfo=ny_tz,
        )
    candidate_end = candidate_start + timedelta(minutes=duration_minutes)
    return candidate_start, candidate_end


def _next_ny_weekday_window(
    ny_now: datetime,
    target_weekday: int,
    start_hour: int,
    start_min: int,
    duration_hours: int,
) -> tuple[datetime, datetime]:
    """Hitung kemunculan berikutnya pada hari tertentu (0=Senin..6=Minggu) di zona NY."""

    ny_tz = ZoneInfo(NY_TZ_NAME)
    days_ahead = (target_weekday - ny_now.weekday()) % 7
    candidate_start = datetime.combine(
        ny_now.date() + timedelta(days=days_ahead),
        time(start_hour, start_min),
        tzinfo=ny_tz,
    )
    if candidate_start <= ny_now:
        candidate_start = candidate_start + timedelta(days=7)
    return candidate_start, candidate_start + timedelta(hours=duration_hours)


def describe_qt_moment(
    moment_utc: datetime,
    *,
    local_tz: str | None = None,
) -> tuple[QuarterlySnapshot, str | None]:
    """Bangun potret siklus Quarterly Theory (DST-aware) untuk ``moment_utc``."""

    if moment_utc.tzinfo is None:
        utc_dt = moment_utc.replace(tzinfo=timezone.utc)
    else:
        utc_dt = moment_utc.astimezone(timezone.utc)

    ny_tz = ZoneInfo(NY_TZ_NAME)
    local_zone, local_tz_name, tz_warn = resolve_local_timezone(local_tz)

    ny_dt = utc_dt.astimezone(ny_tz)
    local_dt = utc_dt.astimezone(local_zone)

    ny_abbr = ny_dt.tzname() or "EST"
    offset = ny_dt.utcoffset() or timedelta(hours=-5)
    offset_hours = int(offset.total_seconds() // 3600)
    season_label = (
        "Summer (EDT, UTC-4)" if offset_hours == -4 else "Winter (EST, UTC-5)"
    )

    total_min = ny_dt.hour * 60 + ny_dt.minute
    qt_day_min = (total_min - 18 * 60) % 1440
    daily_idx = qt_day_min // 360
    daily_quarter, daily_session = _DAILY_QUARTERS[daily_idx]

    session_min = qt_day_min % 360
    q90_idx = session_min // 90
    cycle_90m_quarter: QTQuarter = f"Q{q90_idx + 1}"  # type: ignore[assignment]

    start_90m = (daily_idx * 360 + q90_idx * 90 + 18 * 60) % 1440
    end_90m = (start_90m + 90) % 1440
    cycle_90m_window_ny = f"{_format_hm(start_90m)}–{_format_hm(end_90m)}"

    # Hari trading QT dimulai 18:00 NY malam sebelumnya
    shifted_dt = ny_dt + timedelta(hours=6)
    shifted_day = shifted_dt.weekday()
    weekly_quarter = _WEEKLY_QUARTER_LABELS[shifted_day]

    # Siklus Yearly, Quarterly, Monthly:
    # - Yearly & Quarterly berbasis Kamis minggu berjalan (konsisten lintas awal/akhir bulan)
    # - Monthly dikunci konsisten pada tanggal Senin (t_mon) agar minggu lintas-bulan & minggu ke-5 tidak salah urut
    t_mon = shifted_dt.date() - timedelta(days=shifted_day)
    t_thu = t_mon + timedelta(days=3)
    yearly_quarter: QTQuarter = f"Q{((t_thu.month - 1) // 3) + 1}"  # type: ignore[assignment]
    quarterly_quarter: QTQuarter = f"Q{((t_thu.month - 1) % 3) + 1}"  # type: ignore[assignment]
    m_week_idx = ((t_mon.day - 1) // 7) + 1
    monthly_quarter = f"Q{m_week_idx}" if m_week_idx <= 4 else "Minggu ke-5 (Non-Q)"

    # Siklus Micro (4 x 22.5 menit = 1350 detik di dalam blok 90 menit)
    ny_sec_of_day = ny_dt.hour * 3600 + ny_dt.minute * 60 + ny_dt.second
    qt_sec_of_day = (ny_sec_of_day - 18 * 3600) % 86400
    sec_in_90m = (qt_sec_of_day % 21600) % 5400
    micro_quarter: QTQuarter = f"Q{(sec_in_90m // 1350) + 1}"  # type: ignore[assignment]

    macro_window: str | None = None
    if 9 * 60 + 45 <= total_min < 10 * 60 + 15:
        macro_window = "09:45–10:15 NY"
    elif 10 * 60 + 45 <= total_min < 11 * 60 + 15:
        macro_window = "10:45–11:15 NY"
    elif 11 * 60 + 45 <= total_min < 12 * 60 + 15:
        macro_window = "11:45–12:15 NY"

    is_best_ny_90m = 9 * 60 <= total_min < 10 * 60 + 30
    silver_bullet_window = _describe_silver_bullet_window(ny_dt)
    is_fx_weekend = _is_fx_weekend_ny(ny_dt)

    snapshot = QuarterlySnapshot(
        moment_utc=utc_dt,
        ny_time=ny_dt,
        local_time=local_dt,
        local_tz_name=local_tz_name,
        local_tz_abbr=_format_tz_abbr(local_dt, local_tz_name),
        ny_tz_abbr=ny_abbr,
        season_label=season_label,
        daily_quarter=daily_quarter,
        daily_session=daily_session,
        cycle_90m_quarter=cycle_90m_quarter,
        cycle_90m_window_ny=cycle_90m_window_ny,
        weekly_quarter=weekly_quarter,
        shifted_weekday=shifted_day,
        macro_window=macro_window,
        is_best_ny_90m=is_best_ny_90m,
        is_fx_weekend=is_fx_weekend,
        silver_bullet_window=silver_bullet_window,
        yearly_quarter=yearly_quarter,
        quarterly_quarter=quarterly_quarter,
        monthly_quarter=monthly_quarter,
        micro_quarter=micro_quarter,
        is_ny_open_chaos=is_ny_equity_open_chaos(ny_dt),
    )
    return snapshot, tz_warn


def _next_intraday_ideal_hint(snap: QuarterlySnapshot, local_zone: tzinfo | None) -> str:
    """Hitung info jendela ideal terdekat untuk preset scalp/sniper/balanced/intraday."""

    ny_now = snap.ny_time
    if snap.daily_quarter == "Q1" or (
        snap.daily_quarter == "Q2" and snap.cycle_90m_quarter == "Q1"
    ):
        s, e = _next_ny_window(ny_now, 1, 30, 270)  # True London 01:30–06:00 NY
        return (
            "True London Open berikutnya: "
            + _format_window_pair(s, e, local_zone, snap.local_tz_abbr)
        )
    if snap.daily_quarter == "Q3" and snap.cycle_90m_quarter == "Q1":
        s, e = _next_ny_window(ny_now, 7, 30, 270)  # True NY 07:30–12:00 NY
        return (
            "True NY Open berikutnya: "
            + _format_window_pair(s, e, local_zone, snap.local_tz_abbr)
        )
    if snap.daily_quarter == "Q2":
        s, e = _next_ny_window(ny_now, 7, 30, 270)
        return (
            "Sesi utama NY berikutnya: "
            + _format_window_pair(s, e, local_zone, snap.local_tz_abbr)
        )
    # Q4 -> arahkan ke True London Open berikutnya (atau True NY Open)
    s, e = _next_ny_window(ny_now, 1, 30, 270)
    return (
        "Jendela aktif berikutnya (True London): "
        + _format_window_pair(s, e, local_zone, snap.local_tz_abbr)
    )


def _is_fx_weekend_ny(ny_dt: datetime) -> bool:
    """Kembalikan ``True`` jika waktu NY berada pada jendela tutup akhir pekan FX/Logam."""

    wd = ny_dt.weekday()
    return (wd == 4 and ny_dt.hour >= 17) or wd == 5 or (wd == 6 and ny_dt.hour < 18)


def _season_anchor_date(ny_dt: datetime) -> date:
    """Pilih tanggal non-transisi DST yang memiliki offset musim identik dengan ``ny_dt``."""

    if ny_dt.weekday() != 6:
        return ny_dt.date()

    ny_tz = ZoneInfo(NY_TZ_NAME)
    next_mon = ny_dt.date() + timedelta(days=1)
    if datetime.combine(next_mon, time(12, 0), tzinfo=ny_tz).utcoffset() == ny_dt.utcoffset():
        return next_mon
    return ny_dt.date() - timedelta(days=1)


def format_alternative_presets_label(alternative_level: QTLevel | None) -> str:
    """Label manusiawi untuk kelompok preset alternatif pada UI Wizard dan CLI."""

    return "IDEAL" if alternative_level == "IDEAL" else "peta PENDING"


def infer_preset_from_intervals(
    htf_interval: str,
    mtf_interval: str,
    ltf_interval: str,
) -> str | None:
    """Deteksi nama preset jika trio interval cocok persis dengan salah satu preset resmi."""

    target = (htf_interval, mtf_interval, ltf_interval)
    for preset_name, intervals in cfg.TIMEFRAME_PRESETS.items():
        if intervals == target:
            return preset_name
    return None


def _slot_datetimes_ny(
    slot: PresetScheduleSlot,
    ref_date: date,
    *,
    offset: int = 0,
) -> tuple[datetime, datetime | None]:
    """Konversi satu slot jadwal NY ke pasangan ``(start_ny, end_ny)`` DST-aware."""

    ny_tz = ZoneInfo(NY_TZ_NAME)
    if slot.weekday is not None:
        monday_ny = ref_date - timedelta(days=ref_date.weekday())
        slot_date = monday_ny + timedelta(days=slot.weekday + offset * 7)
    else:
        slot_date = ref_date + timedelta(days=offset)

    start_ny = datetime.combine(
        slot_date, time(slot.start_hour, slot.start_min), tzinfo=ny_tz
    )
    end_ny: datetime | None = None
    if slot.end_hour is not None and slot.end_min is not None:
        end_ny = datetime.combine(
            slot_date, time(slot.end_hour, slot.end_min), tzinfo=ny_tz
        )
    return start_ny, end_ny


def format_preset_schedule_local(
    preset: str,
    snap: QuarterlySnapshot,
) -> str:
    """Format daftar jam saran suatu preset ke zona waktu lokal & musim aktif."""

    key = preset.strip().lower()
    spec = PRESET_QT_SCHEDULES.get(key)
    if spec is None:
        return ""

    anchor_date = _season_anchor_date(snap.ny_time)
    local_zone = snap.local_time.tzinfo
    parts: list[str] = []
    for slot in spec.slots_ny:
        start_ny, end_ny = _slot_datetimes_ny(slot, anchor_date)
        start_loc = start_ny.astimezone(local_zone)
        day_prefix = f"{_DAY_ABBR[start_loc.weekday()]} " if slot.weekday is not None else ""
        if end_ny is not None:
            end_loc = end_ny.astimezone(local_zone)
            time_str = f"{day_prefix}{start_loc:%H:%M}–{end_loc:%H:%M}"
        else:
            time_str = f"{day_prefix}{start_loc:%H:%M}"
        if slot.note:
            time_str = f"{time_str} ({slot.note})"
        parts.append(time_str)
    return ", ".join(parts)


def find_next_preset_slot(
    preset: str,
    snap: QuarterlySnapshot,
    *,
    provider: str = cfg.PROVIDER_BINANCE,
) -> NextPresetSlot | None:
    """Cari kemunculan slot jadwal terdekat berikutnya setelah ``snap.ny_time``."""

    key = preset.strip().lower()
    spec = PRESET_QT_SCHEDULES.get(key)
    if spec is None:
        return None

    skip_fx_weekend = provider.strip().lower() not in _CRYPTO_PROVIDERS
    candidates: list[NextPresetSlot] = []
    for slot in spec.slots_ny:
        offsets = (0, 1, 2) if slot.weekday is not None else range(0, 5)
        for offset in offsets:
            start_ny, end_ny = _slot_datetimes_ny(slot, snap.ny_time.date(), offset=offset)
            if start_ny <= snap.ny_time:
                continue
            if skip_fx_weekend and _is_fx_weekend_ny(start_ny):
                continue
            candidates.append(NextPresetSlot(start_ny=start_ny, end_ny=end_ny, note=slot.note))
            break

    if not candidates:
        return None
    return min(candidates, key=lambda item: item.start_ny)


def format_next_preset_slot(
    preset: str,
    snap: QuarterlySnapshot,
    *,
    provider: str = cfg.PROVIDER_BINANCE,
) -> str:
    """Format slot terdekat berikutnya untuk preset dalam zona lokal dan NY."""

    nxt = find_next_preset_slot(preset, snap, provider=provider)
    if nxt is None:
        return ""
    local_zone = snap.local_time.tzinfo
    start_loc = nxt.start_ny.astimezone(local_zone)
    ny_abbr = nxt.start_ny.tzname() or snap.ny_tz_abbr
    loc_abbr = _format_tz_abbr(start_loc, snap.local_tz_name)
    spec = PRESET_QT_SCHEDULES.get(preset.strip().lower())
    is_weekly = bool(spec and any(s.weekday is not None for s in spec.slots_ny))

    show_loc_day = is_weekly or start_loc.date() != snap.local_time.date()
    show_ny_day = is_weekly or nxt.start_ny.date() != snap.ny_time.date()
    loc_day = f"{_DAY_ABBR[start_loc.weekday()]} " if show_loc_day else ""
    ny_day = f"{_DAY_ABBR[nxt.start_ny.weekday()]} " if show_ny_day else ""

    if nxt.end_ny is not None:
        end_loc = nxt.end_ny.astimezone(local_zone)
        loc_str = f"{loc_day}{start_loc:%H:%M}–{end_loc:%H:%M} {loc_abbr}"
        ny_str = f"{ny_day}{nxt.start_ny:%H:%M}–{nxt.end_ny:%H:%M} {ny_abbr}"
    else:
        loc_str = f"{loc_day}{start_loc:%H:%M} {loc_abbr}"
        ny_str = f"{ny_day}{nxt.start_ny:%H:%M} {ny_abbr}"

    note_suffix = f" [{nxt.note}]" if nxt.note else ""
    return f"{loc_str} ({ny_str}){note_suffix}"


def suggest_alternative_presets(
    moment_utc: datetime,
    *,
    current_preset: str,
    provider: str = cfg.PROVIDER_BINANCE,
    local_tz: str | None = None,
) -> tuple[QTLevel | None, tuple[str, ...]]:
    """Cari preset alternatif yang statusnya lebih cocok saat ini (prioritas IDEAL > INFO)."""

    current_key = current_preset.strip().lower()
    ideal_list: list[str] = []
    info_list: list[str] = []

    for candidate in cfg.TIMEFRAME_PRESETS:
        if candidate == current_key:
            continue
        ass, _ = evaluate_qt_timing(
            moment_utc,
            preset=candidate,
            provider=provider,
            local_tz=local_tz,
            _include_alternatives=False,
        )
        if ass.level == "IDEAL":
            ideal_list.append(candidate)
        elif ass.level == "INFO":
            info_list.append(candidate)

    if ideal_list:
        return "IDEAL", tuple(ideal_list)
    if info_list:
        return "INFO", tuple(info_list)
    return None, ()


def _enrich_assessment(
    assessment: QuarterlyAssessment,
    moment_utc: datetime,
    *,
    provider: str,
    local_tz: str | None,
    include_alternatives: bool,
) -> QuarterlyAssessment:
    """Lengkapi hasil evaluasi QT dengan jam saran lokal, slot terdekat, dan alternatif."""

    rec_hours = format_preset_schedule_local(assessment.preset, assessment.snapshot)
    next_slot = format_next_preset_slot(
        assessment.preset, assessment.snapshot, provider=provider
    )
    alt_level: QTLevel | None = None
    alt_presets: tuple[str, ...] = ()
    if assessment.level == "WARN" and include_alternatives:
        alt_level, alt_presets = suggest_alternative_presets(
            moment_utc,
            current_preset=assessment.preset,
            provider=provider,
            local_tz=local_tz,
        )
    return replace(
        assessment,
        recommended_hours_local=rec_hours,
        next_slot_hint=next_slot,
        alternative_level=alt_level,
        alternative_presets=alt_presets,
    )


def evaluate_qt_timing(
    moment_utc: datetime,
    *,
    preset: str | None = None,
    provider: str = cfg.PROVIDER_BINANCE,
    local_tz: str | None = None,
    _include_alternatives: bool = True,
) -> tuple[QuarterlyAssessment, str | None]:
    """Evaluasi kesesuaian waktu saat ini terhadap aturan Quarterly Theory & preset."""

    snap, tz_warn = describe_qt_moment(moment_utc, local_tz=local_tz)
    local_zone = snap.local_time.tzinfo
    eff_preset = (preset or cfg.DEFAULT_PRESET).strip().lower()
    is_crypto = provider.strip().lower() in _CRYPTO_PROVIDERS

    extra_notes: list[str] = []
    if eff_preset == cfg.PRESET_SCALP and is_crypto:
        extra_notes.append(
            "Catatan Kripto (QT Video 2): pergerakan kripto di LTF 5m relatif lebih berisik; "
            "pertimbangkan 'balanced' (15m) atau 'intraday' (1d/1h/15m) jika struktur LTF tidak bersih."
        )
    if eff_preset in (cfg.PRESET_INTRADAY, cfg.PRESET_BALANCED) and snap.is_friday_qt:
        extra_notes.append(
            "Peringatan Jumat (Friday Reversal/Profit-Taking Risk): waspadai pembalikan/profit-taking "
            "jelang akhir pekan; perketat konfirmasi struktur dan hindari over-leverage."
        )

    assessment: QuarterlyAssessment
    # Pasar FX/Logam tutup akhir pekan
    if not is_crypto and snap.is_fx_weekend:
        s, e = _next_ny_weekday_window(snap.ny_time, 0, 1, 30, 10)  # Senin 01:30 NY
        assessment = QuarterlyAssessment(
            snapshot=snap,
            level="INFO",
            preset=eff_preset,
            headline="Pasar FX/Logam tutup (akhir pekan)",
            detail=(
                "Data harga berasal dari penutupan Jumat. Gunakan mode ini hanya untuk "
                "pemetaan HTF/persiapan minggu baru."
            ),
            next_ideal_hint=(
                "Sesi aktif berikutnya (Senin London): "
                + _format_window_pair(s, e, local_zone, snap.local_tz_abbr)
            ),
            extra_notes=tuple(extra_notes),
        )
    # Cabang Swing (Weekly Q1-Q4)
    elif eff_preset == cfg.PRESET_SWING:
        shifted_day = snap.shifted_weekday
        ny_wd = snap.ny_time.weekday()
        # Senin 18:00 NY s/d Rabu 18:00 NY -> Weekly Q2 & Q3
        if shifted_day in (1, 2):
            assessment = QuarterlyAssessment(
                snapshot=snap,
                level="IDEAL",
                preset=eff_preset,
                headline=f"Fase Ideal Swing — Weekly {snap.weekly_quarter}",
                detail=(
                    "Selasa (Weekly Q2) dan Rabu (Weekly Q3) merupakan jendela utama "
                    "ekspansi & distribusi mingguan pasca True Week Open (Senin 18:00 NY)."
                ),
                next_ideal_hint="Jendela aktif hingga akhir Weekly Q3 (Rabu 18:00 NY).",
                extra_notes=tuple(extra_notes),
            )
        # Kamis sore (>=12:00 NY) & seluruh hari Jumat (termasuk Jumat >=18:00 NY)
        elif shifted_day == 4 or ny_wd == 4 or (ny_wd == 3 and snap.ny_time.hour >= 12):
            s, e = _next_ny_weekday_window(snap.ny_time, 0, 18, 0, 48)
            assessment = QuarterlyAssessment(
                snapshot=snap,
                level="WARN",
                preset=eff_preset,
                headline=f"Kurang Ideal untuk Swing Baru — {snap.weekly_quarter}",
                detail=(
                    "Kamis sore (Q4 akhir) dan Jumat rawan konsolidasi atau profit-taking "
                    "mingguan; risiko tertahan akhir pekan lebih tinggi."
                ),
                next_ideal_hint=(
                    "True Week Open berikutnya (Weekly Q2): "
                    + _format_window_pair(s, e, local_zone, snap.local_tz_abbr)
                ),
                extra_notes=tuple(extra_notes),
            )
        else:
            # Senin pra-True Week Open (Q1) / Kamis pagi / Akhir pekan kripto
            s, e = _next_ny_weekday_window(snap.ny_time, 0, 18, 0, 48)
            assessment = QuarterlyAssessment(
                snapshot=snap,
                level="INFO",
                preset=eff_preset,
                headline=f"Fase Persiapan Swing — {snap.weekly_quarter}",
                detail=(
                    "Weekly Q1 (pra-True Week Open Senin 18:00 NY) dan awal Q4 lebih cocok "
                    "untuk pemetaan PD Array & setup PENDING daripada entry terburu-buru."
                ),
                next_ideal_hint=(
                    "Fokus Swing terbaik (Weekly Q2–Q3): "
                    + _format_window_pair(s, e, local_zone, snap.local_tz_abbr)
                ),
                extra_notes=tuple(extra_notes),
            )
    # Cabang Scalp & Sniper (sensitif 90-minute & True Opens)
    elif eff_preset in (cfg.PRESET_SCALP, cfg.PRESET_SNIPER):
        if snap.daily_quarter == "Q1":
            assessment = QuarterlyAssessment(
                snapshot=snap,
                level="WARN",
                preset=eff_preset,
                headline=f"Kurang Ideal untuk {eff_preset.upper()} — Q1 Asia (Akumulasi)",
                detail=(
                    "Q1 Asia (18:00–00:00 NY) umumnya membentuk range awal & likuiditas "
                    "yang berisiko disapu Judas Swing saat London buka; rawan chop/kena SL."
                ),
                next_ideal_hint=_next_intraday_ideal_hint(snap, local_zone),
                extra_notes=tuple(extra_notes),
            )
        elif snap.daily_quarter == "Q4":
            assessment = QuarterlyAssessment(
                snapshot=snap,
                level="WARN",
                preset=eff_preset,
                headline=f"Kurang Ideal untuk {eff_preset.upper()} — Q4 NY PM (Akhir Hari)",
                detail=(
                    "Q4 NY PM (12:00–18:00 NY) sering mengalami penurunan likuiditas / "
                    "konsolidasi setelah target harian tercapai (kecuali saat jadwal FOMC 14:00 NY)."
                ),
                next_ideal_hint=_next_intraday_ideal_hint(snap, local_zone),
                extra_notes=tuple(extra_notes),
            )
        elif snap.cycle_90m_quarter == "Q1":
            true_open_lbl = (
                "True London Open (01:30 NY)"
                if snap.daily_quarter == "Q2"
                else "True NY Open (07:30 NY)"
            )
            assessment = QuarterlyAssessment(
                snapshot=snap,
                level="INFO",
                preset=eff_preset,
                headline=(
                    f"Pra-True Open ({snap.daily_quarter} {snap.daily_session} · "
                    f"90m Q1 {snap.cycle_90m_window_ny} NY)"
                ),
                detail=(
                    f"Saat ini masih kuartal 90-menit pertama sebelum {true_open_lbl}. "
                    "Cocok untuk peta PENDING; tunggu sweep/reaksi pasca True Open."
                ),
                next_ideal_hint=_next_intraday_ideal_hint(snap, local_zone),
                extra_notes=tuple(extra_notes),
            )
        else:
            # IDEAL untuk scalp/sniper (Q2/Q3 pasca-True Open)
            bonus_tags: list[str] = []
            if snap.is_best_ny_90m:
                bonus_tags.append("Siklus 90m Utama NY (09:00–10:30 NY)")
            if snap.macro_window:
                bonus_tags.append(f"Macro Window {snap.macro_window}")
            bonus_suffix = f" · {' + '.join(bonus_tags)}" if bonus_tags else ""
            assessment = QuarterlyAssessment(
                snapshot=snap,
                level="IDEAL",
                preset=eff_preset,
                headline=(
                    f"Jendela Ideal {eff_preset.upper()} — {snap.daily_quarter} "
                    f"{snap.daily_session} (90m {snap.cycle_90m_quarter}){bonus_suffix}"
                ),
                detail=(
                    "Berada di sesi aktif pasca True Open. Pastikan posisi entry mengikuti "
                    "filter True Open (Long di bawah / Short di atas True Open)."
                ),
                next_ideal_hint=_next_intraday_ideal_hint(snap, local_zone),
                extra_notes=tuple(extra_notes),
            )
    # Cabang Balanced & Intraday (fokus Daily Q1-Q4)
    elif snap.daily_quarter == "Q1":
        assessment = QuarterlyAssessment(
            snapshot=snap,
            level="INFO",
            preset=eff_preset,
            headline=f"Fase Akumulasi Q1 Asia — {eff_preset.upper()} (Peta PENDING)",
            detail=(
                "Q1 Asia baik untuk memetakan Asia Range High/Low & setup PENDING, "
                "namun hindari entry agresif sebelum Judas Swing London (Q2)."
            ),
            next_ideal_hint=_next_intraday_ideal_hint(snap, local_zone),
            extra_notes=tuple(extra_notes),
        )
    elif snap.daily_quarter == "Q4":
        assessment = QuarterlyAssessment(
            snapshot=snap,
            level="WARN",
            preset=eff_preset,
            headline=f"Kurang Ideal untuk {eff_preset.upper()} Baru — Q4 NY PM",
            detail=(
                "Memasuki Q4 (12:00–18:00 NY), mayoritas ekspansi harian biasanya sudah "
                "berjalan. Waspadai kehabisan momentum menuju TP2."
            ),
            next_ideal_hint=_next_intraday_ideal_hint(snap, local_zone),
            extra_notes=tuple(extra_notes),
        )
    else:
        assessment = QuarterlyAssessment(
            snapshot=snap,
            level="IDEAL",
            preset=eff_preset,
            headline=(
                f"Jendela Ideal {eff_preset.upper()} — {snap.daily_quarter} "
                f"{snap.daily_session} (90m {snap.cycle_90m_quarter})"
            ),
            detail=(
                "Sesi London/NY AM adalah fase likuiditas utama harian; perhatikan sapuan "
                "Asia Range & reaksi di sekitar True Open (00:00 / 07:30 NY)."
            ),
            next_ideal_hint=_next_intraday_ideal_hint(snap, local_zone),
            extra_notes=tuple(extra_notes),
        )

    return (
        _enrich_assessment(
            assessment,
            moment_utc,
            provider=provider,
            local_tz=local_tz,
            include_alternatives=_include_alternatives,
        ),
        tz_warn,
    )


def format_qt_status_line(snap: QuarterlySnapshot) -> str:
    """Ringkas status waktu & siklus QT dalam 1 baris untuk Wizard."""

    macro_part = f" | Macro: {snap.macro_window}" if snap.macro_window else ""
    return (
        f"{snap.local_time:%H:%M} {snap.local_tz_abbr} "
        f"({snap.ny_time:%H:%M} {snap.ny_tz_abbr} · {snap.season_label}) | "
        f"Daily {snap.daily_quarter} ({snap.daily_session}) · "
        f"90m {snap.cycle_90m_quarter} ({snap.cycle_90m_window_ny} NY) · "
        f"Weekly {snap.weekly_quarter}{macro_part}"
    )


def format_qt_cli_warning(assessment: QuarterlyAssessment) -> str:
    """Format soft warning non-blocking yang ringkas untuk ``stderr`` CLI."""

    snap = assessment.snapshot
    parts = [
        (
            f"[Quarterly Theory · {snap.local_time:%H:%M} {snap.local_tz_abbr} / "
            f"{snap.ny_time:%H:%M} {snap.ny_tz_abbr} ({snap.season_label})] "
            f"{assessment.headline}. {assessment.detail} {assessment.next_ideal_hint}."
        )
    ]
    if assessment.recommended_hours_local:
        slot_part = f" (terdekat: {assessment.next_slot_hint})" if assessment.next_slot_hint else ""
        parts.append(
            f"Jam pas {assessment.preset.upper()} ({snap.local_tz_abbr}): "
            f"{assessment.recommended_hours_local}{slot_part}."
        )
    if assessment.alternative_presets:
        alt_label = format_alternative_presets_label(assessment.alternative_level)
        parts.append(
            f"Alternatif saat ini ({alt_label}): {', '.join(assessment.alternative_presets)}."
        )
    if assessment.extra_notes:
        parts.extend(assessment.extra_notes)
    return " ".join(parts)


def format_qt_cli_info(assessment: QuarterlyAssessment) -> str:
    """Format info QT 1-baris untuk status ``IDEAL``/``INFO`` di ``stderr`` CLI."""

    snap = assessment.snapshot
    hours_part = (
        f" | Jam pas {assessment.preset.upper()} ({snap.local_tz_abbr}): "
        f"{assessment.recommended_hours_local}"
        if assessment.recommended_hours_local
        else ""
    )
    return (
        f"QT [{assessment.level}] {snap.local_time:%H:%M} {snap.local_tz_abbr} "
        f"({snap.ny_time:%H:%M} {snap.ny_tz_abbr}) · {assessment.headline}{hours_part}"
    )


def format_qt_cli_custom_info(snap: QuarterlySnapshot) -> str:
    """Format info QT netral 1-baris untuk kombinasi interval kustom."""

    return f"QT [CUSTOM] {format_qt_status_line(snap)}"


def _format_ny_point_pair(
    snap: QuarterlySnapshot,
    hour: int,
    minute: int,
) -> str:
    ny_tz = ZoneInfo(NY_TZ_NAME)
    anchor_date = _season_anchor_date(snap.ny_time)
    ny_dt = datetime.combine(anchor_date, time(hour, minute), tzinfo=ny_tz)
    loc_dt = ny_dt.astimezone(snap.local_time.tzinfo)
    ny_abbr = ny_dt.tzname() or snap.ny_tz_abbr
    loc_abbr = _format_tz_abbr(loc_dt, snap.local_tz_name)
    return f"{loc_dt:%H:%M} {loc_abbr} ({ny_dt:%H:%M} {ny_abbr})"


def _format_ny_span_pair(
    snap: QuarterlySnapshot,
    start_h: int,
    start_m: int,
    end_h: int,
    end_m: int,
) -> str:
    ny_tz = ZoneInfo(NY_TZ_NAME)
    anchor_date = _season_anchor_date(snap.ny_time)
    start_ny = datetime.combine(anchor_date, time(start_h, start_m), tzinfo=ny_tz)
    end_date = anchor_date + timedelta(days=1 if (end_h, end_m) <= (start_h, start_m) else 0)
    end_ny = datetime.combine(end_date, time(end_h, end_m), tzinfo=ny_tz)
    start_loc = start_ny.astimezone(snap.local_time.tzinfo)
    end_loc = end_ny.astimezone(snap.local_time.tzinfo)
    ny_abbr = start_ny.tzname() or snap.ny_tz_abbr
    loc_abbr = _format_tz_abbr(start_loc, snap.local_tz_name)
    return (
        f"{start_loc:%H:%M}–{end_loc:%H:%M} {loc_abbr} "
        f"({start_ny:%H:%M}–{end_ny:%H:%M} {ny_abbr})"
    )


def format_qt_schedule_report(
    moment_utc: datetime,
    *,
    preset: str | None = None,
    provider: str = cfg.PROVIDER_BINANCE,
    local_tz: str | None = None,
) -> tuple[str, str | None]:
    """Bangun laporan jadwal saran Quarterly Theory untuk perintah ``--qt-schedule``."""

    snap, tz_warn = describe_qt_moment(moment_utc, local_tz=local_tz)
    is_crypto = provider.strip().lower() in _CRYPTO_PROVIDERS
    market_mode = "Crypto 24/7" if is_crypto else "FX/Logam"
    if not is_crypto and snap.is_fx_weekend:
        market_mode += " (Akhir Pekan — Pasar Tutup)"

    lines: list[str] = [
        "=" * 74,
        "  QUARTERLY THEORY (QT) — JADWAL JAM SARAN & KONTEKS SESI",
        "=" * 74,
        f"  Waktu Aktif : {snap.local_time:%Y-%m-%d %H:%M} {snap.local_tz_abbr} "
        f"({snap.ny_time:%H:%M} {snap.ny_tz_abbr} · {snap.season_label})",
        f"  Siklus QT   : Daily {snap.daily_quarter} ({snap.daily_session}) | "
        f"90m {snap.cycle_90m_quarter} ({snap.cycle_90m_window_ny} NY) | "
        f"Weekly {snap.weekly_quarter}",
        f"  Pasar       : {cfg.provider_label(provider)} [{market_mode}]",
    ]
    if snap.macro_window or snap.silver_bullet_window:
        active_tags = [t for t in (snap.macro_window, snap.silver_bullet_window) if t]
        lines.append(f"  Jendela Now : {' | '.join(active_tags)}")

    if preset is not None:
        key = preset.strip().lower()
        cfg.resolve_preset(key)
        htf, mtf, ltf = cfg.TIMEFRAME_PRESETS[key]
        spec = PRESET_QT_SCHEDULES[key]
        ass, _ = evaluate_qt_timing(
            moment_utc, preset=key, provider=provider, local_tz=local_tz
        )
        lines.extend(
            [
                "-" * 74,
                f"  FOKUS PRESET: {key.upper()} ({htf} / {mtf} / {ltf})",
                f"  Status Now  : [{ass.level}] {ass.headline}",
                f"  Detail      : {ass.detail}",
                f"  Jam Pas     : {ass.recommended_hours_local} ({snap.local_tz_abbr})",
                f"  Terdekat    : {ass.next_slot_hint or '-'}",
                f"  Jendela Sesi: {ass.next_ideal_hint}",
                f"  Tujuan      : {spec.purpose}",
            ]
        )
        if ass.alternative_presets:
            alt_lbl = format_alternative_presets_label(ass.alternative_level)
            lines.append(
                f"  Alternatif  : {', '.join(ass.alternative_presets)} ({alt_lbl} saat ini)"
            )
        for note in ass.extra_notes:
            lines.append(f"  Catatan     : {note}")
        lines.append("=" * 74)
        return "\n".join(lines), tz_warn

    lines.extend(
        [
            "-" * 74,
            f"  1. JADWAL SARAN PER PRESET ({snap.local_tz_abbr} · {snap.season_label})",
        ]
    )
    for key, (htf, mtf, ltf) in cfg.TIMEFRAME_PRESETS.items():
        ass, _ = evaluate_qt_timing(
            moment_utc,
            preset=key,
            provider=provider,
            local_tz=local_tz,
            _include_alternatives=False,
        )
        spec = PRESET_QT_SCHEDULES[key]
        tf_str = f"{htf}/{mtf}/{ltf}"
        default_tag = " [Default]" if key == cfg.DEFAULT_PRESET else ""
        lines.append(f"  * {key:<8} ({tf_str:<10}) [{ass.level:<5}]{default_tag}")
        lines.append(f"    Jam pas : {ass.recommended_hours_local} {snap.local_tz_abbr}")
        lines.append(f"    Tujuan  : {spec.purpose}")

    lines.extend(
        [
            "-" * 74,
            f"  2. JENDELA KUNCI QT HARI INI ({snap.local_tz_abbr} <-> NY)",
            f"  * Q1 Asia (Akumulasi)  : {_format_ny_span_pair(snap, 18, 0, 0, 0)}",
            f"  * Q2 London (Manipul.) : {_format_ny_span_pair(snap, 0, 0, 6, 0)}",
            f"  * Q3 NY AM (Distribusi): {_format_ny_span_pair(snap, 6, 0, 12, 0)}",
            f"  * Q4 NY PM (Akhir)     : {_format_ny_span_pair(snap, 12, 0, 18, 0)}",
            "  * True Opens:",
            f"      TDO  : {_format_ny_point_pair(snap, 0, 0)}",
            f"      TLO  : {_format_ny_point_pair(snap, 1, 30)}",
            f"      TNYO : {_format_ny_point_pair(snap, 7, 30)}",
            f"      TPMO : {_format_ny_point_pair(snap, 13, 30)}",
            f"  * Best NY 90m Cycle    : {_format_ny_span_pair(snap, 9, 0, 10, 30)}",
            f"  * Macro Window 1 & 2   : {_format_ny_span_pair(snap, 9, 45, 10, 15)} | "
            f"{_format_ny_span_pair(snap, 10, 45, 11, 15)}",
            "  * Kapan skip entry agresif:",
            "      - Q1 Asia untuk scalp/sniper (rawan chop & Judas Swing saat London buka)",
            f"      - 15m jelang red-folder news ({_format_ny_point_pair(snap, 8, 30)} / "
            f"FOMC {_format_ny_point_pair(snap, 14, 0)})",
            "      - Q4 Late NY setelah PDH/PDL atau target likuiditas utama harian sudah tersapu bersih",
            "-" * 74,
            "  Tips: gunakan --preset <nama>, --tz <zona_IANA>, atau --provider mt5.",
            "=" * 74,
        ]
    )
    return "\n".join(lines), tz_warn


# --------------------------------------------------------------------------
# Tier 1 & Tier 2B: Ekstraksi True Opens, Asia Q1 Range, & Sequential SMT
# --------------------------------------------------------------------------

_INTERVAL_MINUTES: dict[str, int] = {
    "1m": 1,
    "3m": 3,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "2h": 120,
    "4h": 240,
    "6h": 360,
    "8h": 480,
    "12h": 720,
    "1d": 1440,
    "3d": 4320,
    "1w": 10080,
    "1M": 43200,
}


@dataclass(frozen=True)
class TrueOpenLevel:
    """Fakta satu level True Open Quarterly Theory terhadap harga terkini."""

    code: str
    label: str
    price: Decimal | None
    status: str
    relation: str | None = None
    distance_pct: Decimal | None = None
    cross_note: str | None = None


@dataclass(frozen=True)
class AsiaQ1Range:
    """Fakta range sesi QT (High/Low, barometer opsional, dan status sweep)."""

    high: Decimal
    low: Decimal
    mid: Decimal
    width: Decimal
    barometer: str
    atr_ratio: Decimal | None
    high_status: str
    low_status: str
    is_forming: bool = False


@dataclass(frozen=True)
class KeyLiquidityPair:
    """Pasangan level likuiditas kunci (seperti PDH/PDL atau PWH/PWL) beserta status sweep."""

    code: str
    high_label: str
    high: Decimal
    high_status: str
    low_label: str
    low: Decimal
    low_status: str


@dataclass(frozen=True)
class QuarterlyPriceContext:
    """Bundel lengkap fakta QT berbasis waktu & harga untuk payload prompt."""

    snapshot: QuarterlySnapshot
    true_opens: tuple[TrueOpenLevel, ...]
    asia_q1: AsiaQ1Range | None
    turtle_soup_notes: tuple[str, ...] = ()
    extended_true_opens: tuple[TrueOpenLevel, ...] = ()
    london_q2: AsiaQ1Range | None = None
    ny_am_q3: AsiaQ1Range | None = None
    key_liquidity: tuple[KeyLiquidityPair, ...] = ()
    bridge_notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class SSMTResult:
    """Hasil deteksi Sequential SMT (Normal atau Hidden) antar dua kuartal berurutan."""

    cycle: str
    timeframe: str
    direction: str
    kind: str
    detail: str


def interval_minutes(interval: str) -> int:
    return _INTERVAL_MINUTES.get(interval, 10080)


def _to_ny(dt: datetime, ny_tz: ZoneInfo) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).astimezone(ny_tz)
    return dt.astimezone(ny_tz)


def _find_open_candle(
    candles: Sequence[Candle],
    target_ny: datetime,
    interval_min: int,
    ny_tz: ZoneInfo,
    *,
    allow_wide_tol: bool = False,
) -> tuple[int, Candle] | None:
    """Cari candle yang membuka tepat pada ``target_ny`` atau toleransi sesudahnya."""

    if not candles:
        return None
    max_tol = interval_min if allow_wide_tol else min(60, max(1, interval_min))
    tol = timedelta(minutes=max(1, max_tol))
    best_fallback: tuple[int, Candle] | None = None
    for idx, candle in enumerate(candles):
        c_ny = _to_ny(candle.open_time, ny_tz)
        if c_ny == target_ny:
            return idx, candle
        if target_ny < c_ny < target_ny + tol and best_fallback is None:
            best_fallback = (idx, candle)
        if allow_wide_tol and interval_min >= 1440:
            # Untuk 1d/4h, cocokkan candle yang mengandung target_ny (open <= target < open + interval)
            if c_ny <= target_ny < c_ny + timedelta(minutes=interval_min):
                return idx, candle
    return best_fallback


def _compute_tdo_cross_note(
    series_from_tdo: Sequence[Candle],
    tdo_price: Decimal,
    current_price: Decimal,
) -> str:
    """Ringkas apakah harga pernah menembus TDO lalu reclaim atau bertahan di satu sisi."""

    if not series_from_tdo:
        return "baru dibuka"

    n = len(series_from_tdo)
    dipped_below_idx: int | None = None
    rallied_above_idx: int | None = None
    reclaim_up_idx: int | None = None
    reclaim_down_idx: int | None = None

    for idx, c in enumerate(series_from_tdo):
        if c.low < tdo_price:
            dipped_below_idx = idx
        if c.high > tdo_price:
            rallied_above_idx = idx
        if dipped_below_idx is not None and idx >= dipped_below_idx and c.close > tdo_price:
            reclaim_up_idx = idx
        if rallied_above_idx is not None and idx >= rallied_above_idx and c.close < tdo_price:
            reclaim_down_idx = idx

    if current_price > tdo_price:
        if dipped_below_idx is not None and reclaim_up_idx is not None:
            age = max(0, n - 1 - reclaim_up_idx)
            return f"reclaim dr bawah ({age}c)"
        if dipped_below_idx is not None:
            return "tembus ke bawah lalu dekat TDO"
        return "bertahan di atas"

    if current_price < tdo_price:
        if rallied_above_idx is not None and reclaim_down_idx is not None:
            age = max(0, n - 1 - reclaim_down_idx)
            return f"reclaim dr atas ({age}c)"
        if rallied_above_idx is not None:
            return "tembus ke atas lalu dekat TDO"
        return "bertahan di bawah"

    return "di level TDO"


def _build_true_open_level(
    *,
    code: str,
    label: str,
    target_ny: datetime,
    ny_now: datetime,
    current_price: Decimal,
    ordered_series: Sequence[tuple[str, Sequence[Candle]]],
    max_interval_min: int,
    ny_tz: ZoneInfo,
    track_tdo_cross: bool = False,
    allow_wide_tol: bool = False,
) -> TrueOpenLevel:
    eligible = [
        (iv, candles)
        for iv, candles in ordered_series
        if interval_minutes(iv) <= max_interval_min and candles
    ]
    if not eligible:
        return TrueOpenLevel(
            code=code,
            label=label,
            price=None,
            status=f"n/a (butuh <={max_interval_min}m)",
        )
    if ny_now < target_ny:
        return TrueOpenLevel(
            code=code,
            label=label,
            price=None,
            status="belum terbuka",
        )

    for iv, candles in eligible:
        found = _find_open_candle(
            candles,
            target_ny,
            interval_minutes(iv),
            ny_tz,
            allow_wide_tol=allow_wide_tol,
        )
        if found is None:
            continue
        idx, candle = found
        price = candle.open
        if current_price > price:
            relation = "DI ATAS"
        elif current_price < price:
            relation = "DI BAWAH"
        else:
            relation = "DI LEVEL"
        dist_pct = (
            ((current_price - price) / price) * Decimal("100")
            if price > 0
            else Decimal("0")
        )
        cross_note = (
            _compute_tdo_cross_note(candles[idx:], price, current_price)
            if track_tdo_cross
            else None
        )
        return TrueOpenLevel(
            code=code,
            label=label,
            price=price,
            status="open",
            relation=relation,
            distance_pct=dist_pct,
            cross_note=cross_note,
        )

    return TrueOpenLevel(
        code=code,
        label=label,
        price=None,
        status="n/a (tidak tercakup data)",
    )


def _format_sweep_status(
    series: Sequence[Candle],
    level_price: Decimal,
    ref_time: datetime,
    swing_type: SwingType,
    *,
    interval_min: int | None = None,
) -> str:
    lvl = SwingPoint(index=0, open_time=ref_time, price=level_price, type=swing_type)
    status, age = compute_level_status_with_age(series, lvl, swing_type)
    if status in ("wick_sweep", "reclaim_sweep") and age is not None:
        eff_iv_min = interval_min
        if eff_iv_min is None and len(series) >= 2:
            eff_iv_min = int(
                (series[1].open_time - series[0].open_time).total_seconds() // 60
            )
        session_tag = ""
        if (eff_iv_min is None or eff_iv_min <= 60) and 0 <= age < len(series):
            # Tandai sesi Killzone/Dead Zone hanya untuk TF intraday (<=1h) agar TF 4h/1d tidak false-positive
            kz_tag = qt_killzone_tag(series[-1 - age].open_time)
            session_tag = f"[{kz_tag}]" if kz_tag else "[DEAD-ZONE]"
        return f"{status}({age}c){session_tag}"
    return status


def classify_asia_q1_barometer(
    width: Decimal,
    htf_atr: Decimal | None,
) -> tuple[Decimal | None, str]:
    """Klasifikasikan lebar Asia Q1 terhadap ATR(14) 1d menjadi (rasio, label barometer)."""

    if htf_atr is None or htf_atr <= 0:
        return None, "n/a"
    atr_ratio = width / htf_atr
    if atr_ratio < Decimal("0.40"):
        return atr_ratio, "Tight"
    if atr_ratio <= Decimal("0.80"):
        return atr_ratio, "Normal"
    return atr_ratio, "Overextended"


def _extract_ny_session_range(
    *,
    window_start_ny: datetime,
    window_end_ny: datetime,
    ny_now: datetime,
    ordered_series: Sequence[tuple[str, Sequence[Candle]]],
    htf_interval: str | None = None,
    htf_atr: Decimal | None = None,
    ny_tz: ZoneInfo,
    compute_barometer: bool = False,
) -> AsiaQ1Range | None:
    """Ekstrak High/Low sesi NY ``[window_start_ny, window_end_ny)`` dan status sweep."""

    if ny_now < window_start_ny:
        return None

    eligible = [
        (iv, candles)
        for iv, candles in ordered_series
        if interval_minutes(iv) <= 60 and candles
    ]
    if not eligible:
        return None

    chosen_series: Sequence[Candle] | None = None
    chosen_iv_min: int | None = None
    chosen_window: list[Candle] = []

    for iv, candles in eligible:
        iv_min = interval_minutes(iv)
        in_window = [
            c
            for c in candles
            if window_start_ny <= _to_ny(c.open_time, ny_tz) < window_end_ny
        ]
        if not in_window:
            continue
        first_ny = _to_ny(in_window[0].open_time, ny_tz)
        starts_near_open = first_ny <= window_start_ny + timedelta(
            minutes=max(60, iv_min)
        )
        if starts_near_open:
            chosen_series = candles
            chosen_iv_min = iv_min
            chosen_window = in_window
            break
        if len(in_window) > len(chosen_window):
            chosen_series = candles
            chosen_iv_min = iv_min
            chosen_window = in_window

    if not chosen_window or chosen_series is None:
        return None

    sess_high = max(c.high for c in chosen_window)
    sess_low = min(c.low for c in chosen_window)
    sess_mid = (sess_high + sess_low) / Decimal("2")
    width = sess_high - sess_low

    atr_ratio: Decimal | None = None
    barometer = "n/a"
    if compute_barometer and htf_interval == "1d":
        atr_ratio, barometer = classify_asia_q1_barometer(width, htf_atr)

    is_forming = ny_now < window_end_ny
    if is_forming:
        high_status = "forming"
        low_status = "forming"
    else:
        last_time = chosen_window[-1].open_time
        high_status = _format_sweep_status(
            chosen_series, sess_high, last_time, SwingType.HIGH, interval_min=chosen_iv_min
        )
        low_status = _format_sweep_status(
            chosen_series, sess_low, last_time, SwingType.LOW, interval_min=chosen_iv_min
        )

    return AsiaQ1Range(
        high=sess_high,
        low=sess_low,
        mid=sess_mid,
        width=width,
        barometer=barometer,
        atr_ratio=atr_ratio,
        high_status=high_status,
        low_status=low_status,
        is_forming=is_forming,
    )


def _extract_asia_q1_range(
    *,
    qt_day_start_ny: datetime,
    tdo_target_ny: datetime,
    ny_now: datetime,
    ordered_series: Sequence[tuple[str, Sequence[Candle]]],
    htf_interval: str,
    htf_atr: Decimal | None,
    ny_tz: ZoneInfo,
) -> AsiaQ1Range | None:
    """Ekstrak Asia Q1 High/Low (18:00–00:00 NY), barometer, dan status sweep."""

    return _extract_ny_session_range(
        window_start_ny=qt_day_start_ny,
        window_end_ny=tdo_target_ny,
        ny_now=ny_now,
        ordered_series=ordered_series,
        htf_interval=htf_interval,
        htf_atr=htf_atr,
        ny_tz=ny_tz,
        compute_barometer=True,
    )


def _extract_prev_period_liquidity(
    *,
    code: str,
    high_label: str,
    low_label: str,
    period_start_ny: datetime,
    period_end_ny: datetime,
    ordered_series: Sequence[tuple[str, Sequence[Candle]]],
    ny_tz: ZoneInfo,
    min_intraday_bars: int,
    fallback_daily_max_age_days: int | None = None,
) -> KeyLiquidityPair | None:
    """Ekstrak High/Low periode sebelumnya (PDH/PDL atau PWH/PWL) beserta status sweep-nya."""

    period_candles: list[Candle] = []
    period_iv_min: int | None = None
    # Pilih seri terhalus yang punya cakupan cukup untuk periode target
    for iv, candles in ordered_series:
        iv_min = interval_minutes(iv)
        if not candles or iv_min > 1440:
            continue
        in_win = [
            c
            for c in candles
            if period_start_ny <= _to_ny(c.open_time, ny_tz) < period_end_ny
        ]
        if iv_min < 1440 and len(in_win) >= min_intraday_bars:
            period_candles = in_win
            period_iv_min = iv_min
            break

    # Fallback ke seri 1d bila data intraday tidak menjangkau periode sebelumnya
    if not period_candles:
        for iv, candles in ordered_series:
            if iv == "1d" and candles:
                if fallback_daily_max_age_days == 1:
                    prev_1d = [
                        c
                        for c in candles
                        if _to_ny(c.open_time, ny_tz) < period_end_ny
                    ]
                    if prev_1d:
                        period_candles = [prev_1d[-1]]
                        period_iv_min = 1440
                else:
                    in_win = [
                        c
                        for c in candles
                        if period_start_ny <= _to_ny(c.open_time, ny_tz) < period_end_ny
                    ]
                    if len(in_win) >= 2:
                        period_candles = in_win
                        period_iv_min = 1440
                break

    if not period_candles:
        return None

    hi = max(c.high for c in period_candles)
    lo = min(c.low for c in period_candles)
    ref_time = period_candles[-1].open_time

    # Evaluasi status pada seri terhalus yang punya candle setelah period_end_ny
    eval_series: Sequence[Candle] = period_candles
    eval_iv_min: int | None = period_iv_min
    for _iv, candles in ordered_series:
        if any(_to_ny(c.open_time, ny_tz) >= period_end_ny for c in candles):
            eval_series = candles
            eval_iv_min = interval_minutes(_iv)
            break

    return KeyLiquidityPair(
        code=code,
        high_label=high_label,
        high=hi,
        high_status=_format_sweep_status(
            eval_series, hi, ref_time, SwingType.HIGH, interval_min=eval_iv_min
        ),
        low_label=low_label,
        low=lo,
        low_status=_format_sweep_status(
            eval_series, lo, ref_time, SwingType.LOW, interval_min=eval_iv_min
        ),
    )


def _nth_monday_of_month(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    first_mon = first + timedelta(days=(0 - first.weekday()) % 7)
    return first_mon + timedelta(days=7 * (n - 1))


def extract_qt_price_context(
    moment_utc: datetime,
    *,
    current_price: Decimal,
    htf_candles: Sequence[Candle],
    mtf_candles: Sequence[Candle],
    ltf_candles: Sequence[Candle],
    htf_interval: str,
    mtf_interval: str,
    ltf_interval: str,
    htf_atr: Decimal | None = None,
    mtf_turtle_soup: str | None = None,
    ltf_turtle_soup: str | None = None,
    local_tz: str | None = None,
) -> QuarterlyPriceContext:
    """Ekstrak fakta level True Opens, Asia Q1 Range, dan sinyal Turtle Soup QT."""

    snap, _ = describe_qt_moment(moment_utc, local_tz=local_tz)
    ny_tz = ZoneInfo(NY_TZ_NAME)
    ny_now = snap.ny_time

    if ny_now.hour >= 18:
        qt_day_start_ny = datetime.combine(ny_now.date(), time(18, 0), tzinfo=ny_tz)
    else:
        qt_day_start_ny = datetime.combine(
            ny_now.date() - timedelta(days=1), time(18, 0), tzinfo=ny_tz
        )

    tdo_target_ny = qt_day_start_ny + timedelta(hours=6)
    tlo_target_ny = qt_day_start_ny + timedelta(hours=7, minutes=30)
    tnyo_target_ny = qt_day_start_ny + timedelta(hours=13, minutes=30)
    tao_target_ny = qt_day_start_ny + timedelta(hours=1, minutes=30)
    ny830_target_ny = qt_day_start_ny + timedelta(hours=14, minutes=30)
    ny930_target_ny = qt_day_start_ny + timedelta(hours=15, minutes=30)
    tpmo_target_ny = qt_day_start_ny + timedelta(hours=19, minutes=30)
    london_q2_end_ny = tdo_target_ny + timedelta(hours=6)
    ny_am_q3_end_ny = london_q2_end_ny + timedelta(hours=6)

    shifted_dt = ny_now + timedelta(hours=6)
    shifted_monday = shifted_dt.date() - timedelta(days=shifted_dt.weekday())
    two_target_ny = datetime.combine(shifted_monday, time(18, 0), tzinfo=ny_tz)

    second_mon_month = _nth_monday_of_month(shifted_dt.year, shifted_dt.month, 2)
    tmo_target_ny = datetime.combine(second_mon_month, time(0, 0), tzinfo=ny_tz)
    if ny_now < tmo_target_ny:
        prev_m_year = shifted_dt.year if shifted_dt.month > 1 else shifted_dt.year - 1
        prev_m = shifted_dt.month - 1 if shifted_dt.month > 1 else 12
        tmo_target_ny = datetime.combine(
            _nth_monday_of_month(prev_m_year, prev_m, 2), time(0, 0), tzinfo=ny_tz
        )

    tyo_year = shifted_dt.year if shifted_dt.month >= 4 else shifted_dt.year - 1
    first_mon_apr = _nth_monday_of_month(tyo_year, 4, 1)
    if datetime.combine(first_mon_apr, time(0, 0), tzinfo=ny_tz) > ny_now:
        first_mon_apr = _nth_monday_of_month(tyo_year - 1, 4, 1)
    tyo_target_ny = datetime.combine(first_mon_apr, time(0, 0), tzinfo=ny_tz)

    ordered_series = sorted(
        [
            (ltf_interval, ltf_candles),
            (mtf_interval, mtf_candles),
            (htf_interval, htf_candles),
        ],
        key=lambda item: interval_minutes(item[0]),
    )

    two_lvl = _build_true_open_level(
        code="TWO",
        label="Sen 18:00",
        target_ny=two_target_ny,
        ny_now=ny_now,
        current_price=current_price,
        ordered_series=ordered_series,
        max_interval_min=240,
        ny_tz=ny_tz,
    )
    tdo_lvl = _build_true_open_level(
        code="TDO",
        label="00:00",
        target_ny=tdo_target_ny,
        ny_now=ny_now,
        current_price=current_price,
        ordered_series=ordered_series,
        max_interval_min=60,
        ny_tz=ny_tz,
        track_tdo_cross=True,
    )
    tlo_lvl = _build_true_open_level(
        code="TLO",
        label="01:30",
        target_ny=tlo_target_ny,
        ny_now=ny_now,
        current_price=current_price,
        ordered_series=ordered_series,
        max_interval_min=30,
        ny_tz=ny_tz,
    )
    tnyo_lvl = _build_true_open_level(
        code="TNYO",
        label="07:30",
        target_ny=tnyo_target_ny,
        ny_now=ny_now,
        current_price=current_price,
        ordered_series=ordered_series,
        max_interval_min=30,
        ny_tz=ny_tz,
    )

    asia_q1 = _extract_asia_q1_range(
        qt_day_start_ny=qt_day_start_ny,
        tdo_target_ny=tdo_target_ny,
        ny_now=ny_now,
        ordered_series=ordered_series,
        htf_interval=htf_interval,
        htf_atr=htf_atr,
        ny_tz=ny_tz,
    )
    london_q2 = _extract_ny_session_range(
        window_start_ny=tdo_target_ny,
        window_end_ny=london_q2_end_ny,
        ny_now=ny_now,
        ordered_series=ordered_series,
        ny_tz=ny_tz,
    )
    ny_am_q3 = _extract_ny_session_range(
        window_start_ny=london_q2_end_ny,
        window_end_ny=ny_am_q3_end_ny,
        ny_now=ny_now,
        ordered_series=ordered_series,
        ny_tz=ny_tz,
    )

    extended_opens = tuple(
        lvl
        for lvl in (
            _build_true_open_level(
                code="TAO",
                label="19:30",
                target_ny=tao_target_ny,
                ny_now=ny_now,
                current_price=current_price,
                ordered_series=ordered_series,
                max_interval_min=30,
                ny_tz=ny_tz,
            ),
            _build_true_open_level(
                code="NY0830",
                label="08:30",
                target_ny=ny830_target_ny,
                ny_now=ny_now,
                current_price=current_price,
                ordered_series=ordered_series,
                max_interval_min=30,
                ny_tz=ny_tz,
            ),
            _build_true_open_level(
                code="NY0930",
                label="09:30",
                target_ny=ny930_target_ny,
                ny_now=ny_now,
                current_price=current_price,
                ordered_series=ordered_series,
                max_interval_min=30,
                ny_tz=ny_tz,
            ),
            _build_true_open_level(
                code="TPMO",
                label="13:30",
                target_ny=tpmo_target_ny,
                ny_now=ny_now,
                current_price=current_price,
                ordered_series=ordered_series,
                max_interval_min=30,
                ny_tz=ny_tz,
            ),
            _build_true_open_level(
                code="TMO",
                label=f"{tmo_target_ny:%m-%d}",
                target_ny=tmo_target_ny,
                ny_now=ny_now,
                current_price=current_price,
                ordered_series=ordered_series,
                max_interval_min=1440,
                ny_tz=ny_tz,
                allow_wide_tol=True,
            ),
            _build_true_open_level(
                code="TYO",
                label=f"{tyo_target_ny:%Y-%m-%d}",
                target_ny=tyo_target_ny,
                ny_now=ny_now,
                current_price=current_price,
                ordered_series=ordered_series,
                max_interval_min=1440,
                ny_tz=ny_tz,
                allow_wide_tol=True,
            ),
        )
        if lvl.status == "open" and lvl.price is not None
    )

    prev_day_start_ny = qt_day_start_ny - timedelta(days=1)
    prev_week_start_ny = two_target_ny - timedelta(days=7)
    key_liq: list[KeyLiquidityPair] = []
    pdh_pdl = _extract_prev_period_liquidity(
        code="PD",
        high_label="PDH",
        low_label="PDL",
        period_start_ny=prev_day_start_ny,
        period_end_ny=qt_day_start_ny,
        ordered_series=ordered_series,
        ny_tz=ny_tz,
        min_intraday_bars=4,
        fallback_daily_max_age_days=1,
    )
    if pdh_pdl is not None:
        key_liq.append(pdh_pdl)

    pwh_pwl = _extract_prev_period_liquidity(
        code="PW",
        high_label="PWH",
        low_label="PWL",
        period_start_ny=prev_week_start_ny,
        period_end_ny=two_target_ny,
        ordered_series=ordered_series,
        ny_tz=ny_tz,
        min_intraday_bars=12,
    )
    if pwh_pwl is not None:
        key_liq.append(pwh_pwl)

    soup_notes: list[str] = []
    if mtf_turtle_soup:
        soup_notes.append(f"MTF ({cfg.interval_label(mtf_interval)}): {mtf_turtle_soup}")
    if ltf_turtle_soup:
        soup_notes.append(f"LTF ({cfg.interval_label(ltf_interval)}): {ltf_turtle_soup}")

    return QuarterlyPriceContext(
        snapshot=snap,
        true_opens=(two_lvl, tdo_lvl, tlo_lvl, tnyo_lvl),
        asia_q1=asia_q1,
        turtle_soup_notes=tuple(soup_notes),
        extended_true_opens=extended_opens,
        london_q2=london_q2,
        ny_am_q3=ny_am_q3,
        key_liquidity=tuple(key_liq),
    )


def format_qt_context_block(
    ctx: QuarterlyPriceContext,
    *,
    price_format: cfg.PriceFormat | None = None,
) -> str:
    """Format bundel fakta Quarterly Theory menjadi blok ringkas hemat token untuk prompt."""

    fmt = (price_format or cfg.PriceFormat()).fmt
    snap = ctx.snapshot
    macro_part = f" | Macro: {snap.macro_window}" if snap.macro_window else ""
    sb_part = (
        f" | Silver Bullet: {snap.silver_bullet_window}"
        if snap.silver_bullet_window
        else ""
    )
    line_time = (
        f"- **Konteks Waktu QT ({snap.ny_tz_abbr}):** "
        f"Yearly {snap.yearly_quarter} | Quarterly {snap.quarterly_quarter} | "
        f"Monthly {snap.monthly_quarter} | Weekly {snap.weekly_quarter} | "
        f"Daily {snap.daily_quarter} ({snap.daily_session}) | "
        f"90m {snap.cycle_90m_quarter} ({snap.cycle_90m_window_ny} NY) | "
        f"Micro {snap.micro_quarter}{macro_part}{sb_part}"
    )

    def _fmt_open_items(levels: Sequence[TrueOpenLevel]) -> list[str]:
        items: list[str] = []
        for lvl in levels:
            if lvl.price is None:
                items.append(f"{lvl.code} ({lvl.label}): {lvl.status}")
                continue
            pct = lvl.distance_pct if lvl.distance_pct is not None else Decimal("0")
            pct_str = f"{pct:+.2f}%"
            cross_part = f", {lvl.cross_note}" if lvl.cross_note else ""
            items.append(
                f"{lvl.code} ({lvl.label}): {fmt(lvl.price)} "
                f"[{lvl.relation} {pct_str}{cross_part}]"
            )
        return items

    line_opens = "- **True Opens (NY):** " + " | ".join(_fmt_open_items(ctx.true_opens))

    lines = [line_time]
    qt_guards = snap.active_time_guards()
    if qt_guards:
        lines.append("- **Guard Waktu QT:** " + " | ".join(qt_guards))
    lines.append(line_opens)
    if ctx.extended_true_opens:
        lines.append(
            "- **Open Tambahan & Siklus (NY):** "
            + " | ".join(_fmt_open_items(ctx.extended_true_opens))
        )

    if ctx.asia_q1 is None:
        lines.append("- **Asia Q1 Range (18:00–00:00 NY):** n/a (tidak tercakup data)")
    else:
        aq = ctx.asia_q1
        baro_part = (
            f" = {aq.atr_ratio:.2f}x ATR_1d [{aq.barometer}]"
            if aq.atr_ratio is not None
            else ""
        )
        sd_asia_part = ""
        hi_swept = aq.high_status.startswith(("wick_sweep", "reclaim_sweep"))
        lo_swept = aq.low_status.startswith(("wick_sweep", "reclaim_sweep"))
        if (hi_swept != lo_swept) and aq.width > 0:
            sd_asia = compute_sd_projections(aq.low, aq.high)
            if sd_asia is not None:
                if lo_swept:
                    sd_asia_part = (
                        f" | SD Asia Atas (-1/-2/-2.5/-4): "
                        f"{fmt(sd_asia.up_1)}/{fmt(sd_asia.up_2)}/{fmt(sd_asia.up_25)}/{fmt(sd_asia.up_4)}"
                    )
                else:
                    sd_asia_part = (
                        f" | SD Asia Bawah (-1/-2/-2.5/-4): "
                        f"{fmt(sd_asia.down_1)}/{fmt(sd_asia.down_2)}/{fmt(sd_asia.down_25)}/{fmt(sd_asia.down_4)}"
                    )
        lines.append(
            f"- **Asia Q1 Range (18:00–00:00 NY):** "
            f"{fmt(aq.low)}–{fmt(aq.high)} (Mid {fmt(aq.mid)}, Lebar {fmt(aq.width)}{baro_part}) | "
            f"High: {aq.high_status}, Low: {aq.low_status}{sd_asia_part}"
        )

    sess_parts: list[str] = []
    if ctx.london_q2 is not None:
        lq = ctx.london_q2
        sess_parts.append(
            f"London Q2 (00-06 NY): {fmt(lq.low)}–{fmt(lq.high)} "
            f"[H:{lq.high_status}, L:{lq.low_status}]"
        )
    if ctx.ny_am_q3 is not None:
        nq = ctx.ny_am_q3
        sess_parts.append(
            f"NY AM Q3 (06-12 NY): {fmt(nq.low)}–{fmt(nq.high)} "
            f"[H:{nq.high_status}, L:{nq.low_status}]"
        )
    if sess_parts:
        lines.append("- **Range Sesi QT:** " + " | ".join(sess_parts))

    if ctx.key_liquidity:
        kl_parts = [
            f"{kp.high_label}: {fmt(kp.high)} ({kp.high_status}) | "
            f"{kp.low_label}: {fmt(kp.low)} ({kp.low_status})"
            for kp in ctx.key_liquidity
        ]
        lines.append("- **Level Likuiditas Harian/Mingguan:** " + " | ".join(kl_parts))

    if ctx.turtle_soup_notes:
        lines.append(
            "- **Sinyal Turtle Soup Segar:** " + " ; ".join(ctx.turtle_soup_notes)
        )
    if ctx.bridge_notes:
        lines.append(
            "- **QT Bridge (Pine):** " + " | ".join(ctx.bridge_notes)
        )
    return "\n".join(lines)


def quarter_bucket_key(
    open_time_utc: datetime,
    cycle: Literal["90m", "Daily", "Weekly", "Monthly"],
    ny_tz: ZoneInfo,
) -> tuple[date, int]:
    """Petakan timestamp candle ke kunci kuartal (90m, Daily, Weekly, atau Monthly)."""

    ny_dt = _to_ny(open_time_utc, ny_tz)
    shifted_dt = ny_dt + timedelta(hours=6)
    if cycle in ("90m", "Daily"):
        total_min = ny_dt.hour * 60 + ny_dt.minute
        qt_day_min = (total_min - 18 * 60) % 1440
        if cycle == "90m":
            return shifted_dt.date(), qt_day_min // 90
        return shifted_dt.date(), qt_day_min // 360

    shifted_wd = shifted_dt.weekday()
    monday_date = shifted_dt.date() - timedelta(days=shifted_wd)
    if cycle == "Monthly":
        m_q = ((monday_date.day - 1) // 7) + 1
        return date(monday_date.year, monday_date.month, 1), m_q

    # Weekly: ikutkan Senin..Jumat (0..4) agar Kamis-Jumat & Jumat-Senin valid
    return monday_date, shifted_wd


def _bucket_stats(candles: Sequence[Candle]) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    high = max(c.high for c in candles)
    low = min(c.low for c in candles)
    max_close = max(c.close for c in candles)
    min_close = min(c.close for c in candles)
    return high, low, max_close, min_close


def detect_sequential_smt(
    asset_candles: Sequence[Candle],
    benchmark_candles: Sequence[Candle],
    *,
    timeframe: str,
    cycle: Literal["90m", "Daily", "Weekly", "Monthly"],
    benchmark_label: str = "BTC",
    inverse: bool = False,
) -> list[SSMTResult]:
    """Deteksi Normal SSMT dan Hidden SSMT antar dua kuartal berurutan (positif atau invers)."""

    if not asset_candles or not benchmark_candles:
        return []

    ny_tz = ZoneInfo(NY_TZ_NAME)
    asset_buckets: dict[tuple[date, int], list[Candle]] = {}
    bench_buckets: dict[tuple[date, int], list[Candle]] = {}

    for c in asset_candles:
        if not c.is_closed:
            continue
        k = quarter_bucket_key(c.open_time, cycle, ny_tz)
        if cycle == "Weekly" and k[1] > 4:
            continue
        if cycle == "Monthly" and k[1] > 4:
            continue
        asset_buckets.setdefault(k, []).append(c)

    for c in benchmark_candles:
        if not c.is_closed:
            continue
        k = quarter_bucket_key(c.open_time, cycle, ny_tz)
        if cycle == "Weekly" and k[1] > 4:
            continue
        if cycle == "Monthly" and k[1] > 4:
            continue
        bench_buckets.setdefault(k, []).append(c)

    common_keys = sorted(set(asset_buckets.keys()) & set(bench_buckets.keys()))
    if len(common_keys) < 2:
        return []

    prev_key = common_keys[-2]
    curr_key = common_keys[-1]
    a_prev, a_curr = asset_buckets[prev_key], asset_buckets[curr_key]
    b_prev, b_curr = bench_buckets[prev_key], bench_buckets[curr_key]

    if len(a_prev) < 2 or len(b_prev) < 2 or len(a_curr) < 1 or len(b_curr) < 1:
        return []

    a_ph, a_pl, a_pmc, a_pmnc = _bucket_stats(a_prev)
    a_ch, a_cl, a_cmc, a_cmnc = _bucket_stats(a_curr)
    b_ph, b_pl, b_pmc, b_pmnc = _bucket_stats(b_prev)
    b_ch, b_cl, b_cmc, b_cmnc = _bucket_stats(b_curr)

    results: list[SSMTResult] = []
    tf_label = cfg.interval_label(timeframe)
    inv_tag = " [Invers]" if inverse else ""

    a_swept_hi = a_ch > a_ph
    b_swept_hi = b_ch > b_ph
    a_close_hi = a_cmc > a_pmc
    b_close_hi = b_cmc > b_pmc

    a_swept_lo = a_cl < a_pl
    b_swept_lo = b_cl < b_pl
    a_close_lo = a_cmnc < a_pmnc
    b_close_lo = b_cmnc < b_pmnc

    # Bearish SSMT: aset utama sweep Q-High vs pasangan sweep Q-High (positif) atau Q-Low (invers)
    peer_bear_swept = b_swept_lo if inverse else b_swept_hi
    peer_bear_close = b_close_lo if inverse else b_close_hi
    peer_bear_target = "prev Q-Low" if inverse else "prev Q-High"

    if a_swept_hi != peer_bear_swept:
        who = (
            "Aset sweep prev Q-High"
            if a_swept_hi
            else f"{benchmark_label} sweep {peer_bear_target}"
        )
        results.append(
            SSMTResult(
                cycle=cycle,
                timeframe=tf_label,
                direction="Bearish",
                kind="Normal SSMT",
                detail=f"Bearish Normal {cycle} SSMT{inv_tag} ({tf_label}: {who})",
            )
        )
    elif a_swept_hi and peer_bear_swept and (a_close_hi != peer_bear_close):
        who = "Aset close tembus" if a_close_hi else f"{benchmark_label} close tembus"
        results.append(
            SSMTResult(
                cycle=cycle,
                timeframe=tf_label,
                direction="Bearish",
                kind="Hidden SSMT",
                detail=f"Bearish Hidden {cycle} SSMT{inv_tag} ({tf_label}: wick sama sweep, {who})",
            )
        )

    # Bullish SSMT: aset utama sweep Q-Low vs pasangan sweep Q-Low (positif) atau Q-High (invers)
    peer_bull_swept = b_swept_hi if inverse else b_swept_lo
    peer_bull_close = b_close_hi if inverse else b_close_lo
    peer_bull_target = "prev Q-High" if inverse else "prev Q-Low"

    if a_swept_lo != peer_bull_swept:
        who = (
            "Aset sweep prev Q-Low"
            if a_swept_lo
            else f"{benchmark_label} sweep {peer_bull_target}"
        )
        results.append(
            SSMTResult(
                cycle=cycle,
                timeframe=tf_label,
                direction="Bullish",
                kind="Normal SSMT",
                detail=f"Bullish Normal {cycle} SSMT{inv_tag} ({tf_label}: {who})",
            )
        )
    elif a_swept_lo and peer_bull_swept and (a_close_lo != peer_bull_close):
        who = "Aset close tembus" if a_close_lo else f"{benchmark_label} close tembus"
        results.append(
            SSMTResult(
                cycle=cycle,
                timeframe=tf_label,
                direction="Bullish",
                kind="Hidden SSMT",
                detail=f"Bullish Hidden {cycle} SSMT{inv_tag} ({tf_label}: wick sama sweep, {who})",
            )
        )

    return results


def _candle_dir(c: Candle) -> int:
    if c.close > c.open:
        return 1
    if c.close < c.open:
        return -1
    return 0


def detect_advanced_smt_cracks(
    asset_candles: Sequence[Candle],
    benchmark_candles: Sequence[Candle],
    *,
    timeframe: str,
    benchmark_label: str = "PEER",
    inverse: bool = False,
    max_age: int = 8,
) -> list[SSMTResult]:
    """Deteksi 5 Cracks in Correlation lanjutan: PSP, PG, PC, SMT Fill, dan SMT MSS."""

    if not asset_candles or not benchmark_candles:
        return []

    a_closed = [c for c in asset_candles if c.is_closed]
    b_closed = [c for c in benchmark_candles if c.is_closed]
    if len(a_closed) < 3 or len(b_closed) < 3:
        return []

    a_map = {c.open_time: c for c in a_closed}
    b_map = {c.open_time: c for c in b_closed}
    common_ts = sorted(set(a_map.keys()) & set(b_map.keys()))
    if len(common_ts) < 3:
        return []

    tf_label = cfg.interval_label(timeframe)
    inv_tag = " [Invers]" if inverse else ""
    sign_mult = -1 if inverse else 1
    results: list[SSMTResult] = []

    a_aligned = [a_map[t] for t in common_ts]
    b_aligned = [b_map[t] for t in common_ts]
    n = len(common_ts)
    start_i = max(2, n - max_age)

    # 1. PG (Precision Gap) & 2. PSP (Precision Swing Point) dari swing 3-candle terbaru
    found_psp = False
    found_pg = False
    for i in range(n - 1, start_i - 1, -1):
        a0, a1, a2 = a_aligned[i - 2], a_aligned[i - 1], a_aligned[i]
        b0, b1, b2 = b_aligned[i - 2], b_aligned[i - 1], b_aligned[i]

        a_sh = a1.high > a0.high and a1.high > a2.high
        a_sl = a1.low < a0.low and a1.low < a2.low
        b_sh = b1.high > b0.high and b1.high > b2.high
        b_sl = b1.low < b0.low and b1.low < b2.low

        bull_psp_pair = a_sl and (b_sh if inverse else b_sl)
        bear_psp_pair = a_sh and (b_sl if inverse else b_sh)
        if not (bull_psp_pair or bear_psp_pair):
            continue

        da = _candle_dir(a1)
        db = _candle_dir(b1) * sign_mult
        if da == 0 or db == 0 or da == db:
            continue

        age = n - 1 - i
        direction = (
            "Bullish"
            if bull_psp_pair and not bear_psp_pair
            else ("Bearish" if bear_psp_pair and not bull_psp_pair else ("Bullish" if da > 0 else "Bearish"))
        )

        # Cek FVG 3-candle pada indeks i untuk Precision Gap (PG)
        a_has_fvg = (a2.low > a0.high) or (a2.high < a0.low)
        b_has_fvg = (b2.low > b0.high) or (b2.high < b0.low)
        if a_has_fvg != b_has_fvg and not found_pg:
            who_gap = "Aset FVG" if a_has_fvg else f"{benchmark_label} FVG"
            results.append(
                SSMTResult(
                    cycle="Crack",
                    timeframe=tf_label,
                    direction=direction,
                    kind="PG",
                    detail=f"{direction} PG{inv_tag} ({tf_label}: PSP + {who_gap}, {age}c lalu)",
                )
            )
            found_pg = True
        elif not found_psp:
            results.append(
                SSMTResult(
                    cycle="Crack",
                    timeframe=tf_label,
                    direction=direction,
                    kind="PSP",
                    detail=f"{direction} PSP{inv_tag} ({tf_label}: close swing divergen vs {benchmark_label}, {age}c lalu)",
                )
            )
            found_psp = True

        if found_pg and found_psp:
            break

    # 3. PC (Precision Candle) pada candle tertutup terakhir bila bukan PSP
    if not found_psp and not found_pg:
        da_last = _candle_dir(a_aligned[-1])
        db_last = _candle_dir(b_aligned[-1]) * sign_mult
        if da_last != 0 and db_last != 0 and da_last != db_last:
            dir_pc = "Bullish" if da_last > 0 else "Bearish"
            results.append(
                SSMTResult(
                    cycle="Crack",
                    timeframe=tf_label,
                    direction=dir_pc,
                    kind="PC",
                    detail=f"{dir_pc} PC{inv_tag} ({tf_label}: close berlawanan vs {benchmark_label})",
                )
            )

    # 4. SMT Fill: FVG berpadanan waktu filled di satu aset tetapi unfilled di pasangan
    a_fvgs = detect_fvg(a_aligned, Decimal("0"))
    b_fvgs = detect_fvg(b_aligned, Decimal("0"))
    b_fvg_by_time = {f.birth_time: f for f in b_fvgs}
    for af in reversed(a_fvgs):
        if (n - 1 - af.index) > max_age * 2:
            continue
        bf = b_fvg_by_time.get(af.birth_time)
        if bf is None:
            continue
        expected_b_dir = (
            (FVGDirection.BEARISH if af.direction is FVGDirection.BULLISH else FVGDirection.BULLISH)
            if inverse
            else af.direction
        )
        if bf.direction is not expected_b_dir:
            continue
        if af.filled != bf.filled:
            who_fill = "Aset filled" if af.filled else f"{benchmark_label} filled"
            dir_fill = "Bullish" if af.direction is FVGDirection.BULLISH else "Bearish"
            results.append(
                SSMTResult(
                    cycle="Crack",
                    timeframe=tf_label,
                    direction=dir_fill,
                    kind="SMT Fill",
                    detail=f"{dir_fill} SMT Fill{inv_tag} ({tf_label}: {who_fill}, pasangan unfilled)",
                )
            )
            break

    # 5. SMT MSS: MSS segar hanya terjadi pada salah satu aset
    if len(a_aligned) >= 7 and len(b_aligned) >= 7:
        a_sw = detect_swings(a_aligned, n=5, atr_value=None)
        b_sw = detect_swings(b_aligned, n=5, atr_value=None)
        a_mss = detect_mss_events(a_aligned, a_sw, a_fvgs, max_age=max_age)
        b_mss = detect_mss_events(b_aligned, b_sw, b_fvgs, max_age=max_age)
        a_bull = bool(a_mss and a_mss.direction is FVGDirection.BULLISH)
        a_bear = bool(a_mss and a_mss.direction is FVGDirection.BEARISH)
        b_bull_norm = bool(
            b_mss
            and (
                b_mss.direction is FVGDirection.BEARISH
                if inverse
                else b_mss.direction is FVGDirection.BULLISH
            )
        )
        b_bear_norm = bool(
            b_mss
            and (
                b_mss.direction is FVGDirection.BULLISH
                if inverse
                else b_mss.direction is FVGDirection.BEARISH
            )
        )
        if a_bull != b_bull_norm and (a_bull or b_bull_norm):
            who_mss = "Aset MSS" if a_bull else f"{benchmark_label} MSS"
            results.append(
                SSMTResult(
                    cycle="Crack",
                    timeframe=tf_label,
                    direction="Bullish",
                    kind="SMT MSS",
                    detail=f"Bullish SMT MSS{inv_tag} ({tf_label}: {who_mss} terkonfirmasi lebih dulu)",
                )
            )
        elif a_bear != b_bear_norm and (a_bear or b_bear_norm):
            who_mss = "Aset MSS" if a_bear else f"{benchmark_label} MSS"
            results.append(
                SSMTResult(
                    cycle="Crack",
                    timeframe=tf_label,
                    direction="Bearish",
                    kind="SMT MSS",
                    detail=f"Bearish SMT MSS{inv_tag} ({tf_label}: {who_mss} terkonfirmasi lebih dulu)",
                )
            )

    return results
