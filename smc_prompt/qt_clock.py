"""Modul evaluasi waktu, jadwal preset, dan status siklus Quarterly Theory (DST-aware).

Menangani konversi zona waktu New York (``EST``/``EDT``) <-> lokal, klasifikasi siklus
Quarterly Theory (Yearly, Quarterly, Monthly, Weekly, Daily, 90m, Micro), serta
evaluasi kesesuaian waktu trading per preset dan laporan jadwal ``--qt-schedule``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import config as cfg
from .ny_session import (
    NY_TZ_NAME,
    is_ny_equity_open_chaos,
    qt_silver_bullet_tag,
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
    elif eff_preset == cfg.PRESET_SWING:
        shifted_day = snap.shifted_weekday
        ny_wd = snap.ny_time.weekday()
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
