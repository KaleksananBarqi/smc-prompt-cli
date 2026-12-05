"""Evaluasi waktu dan siklus Quarterly Theory (DST-aware) untuk panduan CLI & Wizard.

Modul ini murni deterministik berbasis pustaka standar Python (``zoneinfo``) tanpa
ketergantungan jaringan maupun perubahan pada payload teks prompt ke LLM.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone, tzinfo
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import config as cfg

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

    ny_tz = ZoneInfo(cfg.NY_TZ_NAME)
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

    ny_tz = ZoneInfo(cfg.NY_TZ_NAME)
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

    ny_tz = ZoneInfo(cfg.NY_TZ_NAME)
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
    shifted_day = (ny_dt + timedelta(hours=6)).weekday()
    weekly_quarter = _WEEKLY_QUARTER_LABELS[shifted_day]

    macro_window: str | None = None
    if 9 * 60 + 45 <= total_min < 10 * 60 + 15:
        macro_window = "09:45–10:15 NY"
    elif 10 * 60 + 45 <= total_min < 11 * 60 + 15:
        macro_window = "10:45–11:15 NY"
    elif 11 * 60 + 45 <= total_min < 12 * 60 + 15:
        macro_window = "11:45–12:15 NY"

    is_best_ny_90m = 9 * 60 <= total_min < 10 * 60 + 30

    wd = ny_dt.weekday()
    is_fx_weekend = (
        (wd == 4 and ny_dt.hour >= 17)
        or wd == 5
        or (wd == 6 and ny_dt.hour < 18)
    )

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


def evaluate_qt_timing(
    moment_utc: datetime,
    *,
    preset: str | None = None,
    provider: str = cfg.PROVIDER_BINANCE,
    local_tz: str | None = None,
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

    # Pasar FX/Logam tutup akhir pekan
    if not is_crypto and snap.is_fx_weekend:
        s, e = _next_ny_weekday_window(snap.ny_time, 0, 1, 30, 10)  # Senin 01:30 NY
        return (
            QuarterlyAssessment(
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
            ),
            tz_warn,
        )

    # Cabang Swing (Weekly Q1-Q4)
    if eff_preset == cfg.PRESET_SWING:
        shifted_day = snap.shifted_weekday
        ny_wd = snap.ny_time.weekday()
        # Senin 18:00 NY s/d Rabu 18:00 NY -> Weekly Q2 & Q3
        if shifted_day in (1, 2):
            return (
                QuarterlyAssessment(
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
                ),
                tz_warn,
            )
        # Kamis sore (>=12:00 NY) & seluruh hari Jumat (termasuk Jumat >=18:00 NY)
        if shifted_day == 4 or ny_wd == 4 or (ny_wd == 3 and snap.ny_time.hour >= 12):
            s, e = _next_ny_weekday_window(snap.ny_time, 0, 18, 0, 48)
            return (
                QuarterlyAssessment(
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
                ),
                tz_warn,
            )
        # Senin pra-True Week Open (Q1) / Kamis pagi / Akhir pekan kripto
        s, e = _next_ny_weekday_window(snap.ny_time, 0, 18, 0, 48)
        return (
            QuarterlyAssessment(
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
            ),
            tz_warn,
        )

    # Cabang Scalp & Sniper (sensitif 90-minute & True Opens)
    if eff_preset in (cfg.PRESET_SCALP, cfg.PRESET_SNIPER):
        if snap.daily_quarter == "Q1":
            return (
                QuarterlyAssessment(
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
                ),
                tz_warn,
            )
        if snap.daily_quarter == "Q4":
            return (
                QuarterlyAssessment(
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
                ),
                tz_warn,
            )
        if snap.cycle_90m_quarter == "Q1":
            true_open_lbl = (
                "True London Open (01:30 NY)"
                if snap.daily_quarter == "Q2"
                else "True NY Open (07:30 NY)"
            )
            return (
                QuarterlyAssessment(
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
                ),
                tz_warn,
            )

        # IDEAL untuk scalp/sniper (Q2/Q3 pasca-True Open)
        bonus_tags: list[str] = []
        if snap.is_best_ny_90m:
            bonus_tags.append("Siklus 90m Utama NY (09:00–10:30 NY)")
        if snap.macro_window:
            bonus_tags.append(f"Macro Window {snap.macro_window}")
        bonus_suffix = f" · {' + '.join(bonus_tags)}" if bonus_tags else ""
        return (
            QuarterlyAssessment(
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
            ),
            tz_warn,
        )

    # Cabang Balanced & Intraday (fokus Daily Q1-Q4)
    if snap.daily_quarter == "Q1":
        return (
            QuarterlyAssessment(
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
            ),
            tz_warn,
        )
    if snap.daily_quarter == "Q4":
        return (
            QuarterlyAssessment(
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
            ),
            tz_warn,
        )

    return (
        QuarterlyAssessment(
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
    base = (
        f"[Quarterly Theory · {snap.local_time:%H:%M} {snap.local_tz_abbr} / "
        f"{snap.ny_time:%H:%M} {snap.ny_tz_abbr} ({snap.season_label})] "
        f"{assessment.headline}. {assessment.detail} {assessment.next_ideal_hint}."
    )
    if assessment.extra_notes:
        return base + " " + " ".join(assessment.extra_notes)
    return base
