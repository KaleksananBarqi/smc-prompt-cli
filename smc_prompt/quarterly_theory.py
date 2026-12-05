"""Evaluasi waktu, level harga, dan siklus Quarterly Theory (DST-aware).

Modul ini menyediakan evaluasi waktu deterministik berbasis ``zoneinfo`` serta
ekstraksi fakta Quarterly Theory (True Opens, Asia Q1 Range, dan Sequential SMT)
dari deret candle tertutup untuk disuntikkan ke payload prompt LLM.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from decimal import Decimal
from typing import Literal, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import config as cfg
from .models import Candle, SwingPoint, SwingType
from .structure_analyzer import compute_level_status_with_age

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
    """Fakta range Asia Q1 (18:00–00:00 NY), barometer Q1, dan status sweep."""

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
class QuarterlyPriceContext:
    """Bundel lengkap fakta QT berbasis waktu & harga untuk payload prompt."""

    snapshot: QuarterlySnapshot
    true_opens: tuple[TrueOpenLevel, ...]
    asia_q1: AsiaQ1Range | None
    turtle_soup_notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class SSMTResult:
    """Hasil deteksi Sequential SMT (Normal atau Hidden) antar dua kuartal berurutan."""

    cycle: str
    timeframe: str
    direction: str
    kind: str
    detail: str


def _interval_minutes(interval: str) -> int:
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
) -> tuple[int, Candle] | None:
    """Cari candle yang membuka tepat pada ``target_ny`` atau toleransi 1 bar sesudahnya."""

    if not candles:
        return None
    tol = timedelta(minutes=min(60, max(1, interval_min)))
    best_fallback: tuple[int, Candle] | None = None
    for idx, candle in enumerate(candles):
        c_ny = _to_ny(candle.open_time, ny_tz)
        if c_ny == target_ny:
            return idx, candle
        if target_ny < c_ny < target_ny + tol and best_fallback is None:
            best_fallback = (idx, candle)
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
) -> TrueOpenLevel:
    eligible = [
        (iv, candles)
        for iv, candles in ordered_series
        if _interval_minutes(iv) <= max_interval_min and candles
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
        found = _find_open_candle(candles, target_ny, _interval_minutes(iv), ny_tz)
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

    eligible = [
        (iv, candles)
        for iv, candles in ordered_series
        if _interval_minutes(iv) <= 60 and candles
    ]
    if not eligible:
        return None

    chosen_series: Sequence[Candle] | None = None
    chosen_asia: list[Candle] = []

    for iv, candles in eligible:
        iv_min = _interval_minutes(iv)
        in_window = [
            c
            for c in candles
            if qt_day_start_ny <= _to_ny(c.open_time, ny_tz) < tdo_target_ny
        ]
        if not in_window:
            continue
        first_ny = _to_ny(in_window[0].open_time, ny_tz)
        starts_near_open = first_ny <= qt_day_start_ny + timedelta(
            minutes=max(60, iv_min)
        )
        if starts_near_open:
            chosen_series = candles
            chosen_asia = in_window
            break
        if len(in_window) > len(chosen_asia):
            chosen_series = candles
            chosen_asia = in_window

    if not chosen_asia or chosen_series is None:
        return None

    asia_high = max(c.high for c in chosen_asia)
    asia_low = min(c.low for c in chosen_asia)
    asia_mid = (asia_high + asia_low) / Decimal("2")
    width = asia_high - asia_low

    atr_ratio: Decimal | None = None
    barometer = "n/a"
    if htf_interval == "1d" and htf_atr is not None and htf_atr > 0:
        atr_ratio = width / htf_atr
        if atr_ratio < Decimal("0.40"):
            barometer = "Tight"
        elif atr_ratio <= Decimal("0.80"):
            barometer = "Normal"
        else:
            barometer = "Overextended"

    is_forming = ny_now < tdo_target_ny
    if is_forming:
        high_status = "forming"
        low_status = "forming"
    else:
        last_asia_time = chosen_asia[-1].open_time
        hi_level = SwingPoint(
            index=0,
            open_time=last_asia_time,
            price=asia_high,
            type=SwingType.HIGH,
        )
        lo_level = SwingPoint(
            index=0,
            open_time=last_asia_time,
            price=asia_low,
            type=SwingType.LOW,
        )
        hi_st, hi_age = compute_level_status_with_age(
            chosen_series, hi_level, SwingType.HIGH
        )
        lo_st, lo_age = compute_level_status_with_age(
            chosen_series, lo_level, SwingType.LOW
        )
        high_status = (
            f"{hi_st}({hi_age}c)"
            if hi_st in ("wick_sweep", "reclaim_sweep") and hi_age is not None
            else hi_st
        )
        low_status = (
            f"{lo_st}({lo_age}c)"
            if lo_st in ("wick_sweep", "reclaim_sweep") and lo_age is not None
            else lo_st
        )

    return AsiaQ1Range(
        high=asia_high,
        low=asia_low,
        mid=asia_mid,
        width=width,
        barometer=barometer,
        atr_ratio=atr_ratio,
        high_status=high_status,
        low_status=low_status,
        is_forming=is_forming,
    )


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
    ny_tz = ZoneInfo(cfg.NY_TZ_NAME)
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

    shifted_dt = ny_now + timedelta(hours=6)
    shifted_monday = shifted_dt.date() - timedelta(days=shifted_dt.weekday())
    two_target_ny = datetime.combine(shifted_monday, time(18, 0), tzinfo=ny_tz)

    ordered_series = sorted(
        [
            (ltf_interval, ltf_candles),
            (mtf_interval, mtf_candles),
            (htf_interval, htf_candles),
        ],
        key=lambda item: _interval_minutes(item[0]),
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
    line_time = (
        f"- **Konteks Waktu QT ({snap.ny_tz_abbr}):** "
        f"Daily {snap.daily_quarter} ({snap.daily_session}) | "
        f"90m {snap.cycle_90m_quarter} ({snap.cycle_90m_window_ny} NY) | "
        f"Weekly {snap.weekly_quarter}{macro_part}"
    )

    to_parts: list[str] = []
    for lvl in ctx.true_opens:
        if lvl.price is None:
            to_parts.append(f"{lvl.code} ({lvl.label}): {lvl.status}")
            continue
        pct = lvl.distance_pct if lvl.distance_pct is not None else Decimal("0")
        pct_str = f"{pct:+.2f}%"
        cross_part = f", {lvl.cross_note}" if lvl.cross_note else ""
        to_parts.append(
            f"{lvl.code} ({lvl.label}): {fmt(lvl.price)} "
            f"[{lvl.relation} {pct_str}{cross_part}]"
        )
    line_opens = "- **True Opens (NY):** " + " | ".join(to_parts)

    if ctx.asia_q1 is None:
        line_asia = "- **Asia Q1 Range (18:00–00:00 NY):** n/a (tidak tercakup data)"
    else:
        aq = ctx.asia_q1
        baro_part = (
            f" = {aq.atr_ratio:.2f}x ATR_1d [{aq.barometer}]"
            if aq.atr_ratio is not None
            else ""
        )
        line_asia = (
            f"- **Asia Q1 Range (18:00–00:00 NY):** "
            f"{fmt(aq.low)}–{fmt(aq.high)} (Mid {fmt(aq.mid)}, Lebar {fmt(aq.width)}{baro_part}) | "
            f"High: {aq.high_status}, Low: {aq.low_status}"
        )

    lines = [line_time, line_opens, line_asia]
    if ctx.turtle_soup_notes:
        lines.append(
            "- **Sinyal Turtle Soup Segar:** " + " ; ".join(ctx.turtle_soup_notes)
        )
    return "\n".join(lines)


def _quarter_bucket_key(
    open_time_utc: datetime,
    cycle: Literal["90m", "Daily", "Weekly"],
    ny_tz: ZoneInfo,
) -> tuple[date, int]:
    """Petakan timestamp candle ke kunci kuartal (90m, Daily 6-jam, atau Weekly Senin–Jumat)."""

    ny_dt = _to_ny(open_time_utc, ny_tz)
    shifted_dt = ny_dt + timedelta(hours=6)
    if cycle in ("90m", "Daily"):
        total_min = ny_dt.hour * 60 + ny_dt.minute
        qt_day_min = (total_min - 18 * 60) % 1440
        if cycle == "90m":
            return shifted_dt.date(), qt_day_min // 90
        return shifted_dt.date(), qt_day_min // 360

    # Weekly: ikutkan Senin..Jumat (0..4) agar Kamis-Jumat & Jumat-Senin valid
    shifted_wd = shifted_dt.weekday()
    monday_date = shifted_dt.date() - timedelta(days=shifted_wd)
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
    cycle: Literal["90m", "Daily", "Weekly"],
    benchmark_label: str = "BTC",
) -> list[SSMTResult]:
    """Deteksi Normal SSMT dan Hidden SSMT antar dua kuartal berurutan terbaru."""

    if not asset_candles or not benchmark_candles:
        return []

    ny_tz = ZoneInfo(cfg.NY_TZ_NAME)
    asset_buckets: dict[tuple[date, int], list[Candle]] = {}
    bench_buckets: dict[tuple[date, int], list[Candle]] = {}

    for c in asset_candles:
        if not c.is_closed:
            continue
        k = _quarter_bucket_key(c.open_time, cycle, ny_tz)
        if cycle == "Weekly" and k[1] > 4:
            continue
        asset_buckets.setdefault(k, []).append(c)

    for c in benchmark_candles:
        if not c.is_closed:
            continue
        k = _quarter_bucket_key(c.open_time, cycle, ny_tz)
        if cycle == "Weekly" and k[1] > 4:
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

    a_swept_hi = a_ch > a_ph
    b_swept_hi = b_ch > b_ph
    a_close_hi = a_cmc > a_pmc
    b_close_hi = b_cmc > b_pmc

    if a_swept_hi != b_swept_hi:
        who = "Aset sweep" if a_swept_hi else f"{benchmark_label} sweep"
        results.append(
            SSMTResult(
                cycle=cycle,
                timeframe=tf_label,
                direction="Bearish",
                kind="Normal SSMT",
                detail=f"Bearish Normal {cycle} SSMT ({tf_label}: {who} prev Q-High)",
            )
        )
    elif a_swept_hi and b_swept_hi and (a_close_hi != b_close_hi):
        who = "Aset close tembus" if a_close_hi else f"{benchmark_label} close tembus"
        results.append(
            SSMTResult(
                cycle=cycle,
                timeframe=tf_label,
                direction="Bearish",
                kind="Hidden SSMT",
                detail=f"Bearish Hidden {cycle} SSMT ({tf_label}: wick sama sweep, {who})",
            )
        )

    a_swept_lo = a_cl < a_pl
    b_swept_lo = b_cl < b_pl
    a_close_lo = a_cmnc < a_pmnc
    b_close_lo = b_cmnc < b_pmnc

    if a_swept_lo != b_swept_lo:
        who = "Aset sweep" if a_swept_lo else f"{benchmark_label} sweep"
        results.append(
            SSMTResult(
                cycle=cycle,
                timeframe=tf_label,
                direction="Bullish",
                kind="Normal SSMT",
                detail=f"Bullish Normal {cycle} SSMT ({tf_label}: {who} prev Q-Low)",
            )
        )
    elif a_swept_lo and b_swept_lo and (a_close_lo != b_close_lo):
        who = "Aset close tembus" if a_close_lo else f"{benchmark_label} close tembus"
        results.append(
            SSMTResult(
                cycle=cycle,
                timeframe=tf_label,
                direction="Bullish",
                kind="Hidden SSMT",
                detail=f"Bullish Hidden {cycle} SSMT ({tf_label}: wick sama sweep, {who})",
            )
        )

    return results
