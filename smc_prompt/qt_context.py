"""Modul ekstraksi konteks harga Quarterly Theory (True Opens, Range Sesi, & Likuiditas Kunci).

Menyimpan katalog definisi True Opens tunggal (:data:`CORE_OPEN_DEFS` &
:data:`EXTENDED_OPEN_DEFS`) sebagai sumber kebenaran bersama bagi ekstraktor
harga dan ``qt_bridge.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Sequence
from zoneinfo import ZoneInfo

from . import config as cfg
from .formatting import PriceFormat
from .models import Candle, SwingPoint, SwingType
from .ny_session import NY_TZ_NAME, qt_killzone_tag
from .qt_clock import QuarterlySnapshot, describe_qt_moment
from .structure_analyzer import compute_level_status_with_age, compute_sd_projections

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

#: Katalog definisi (kode, label) True Opens inti & tambahan — satu sumber kebenaran.
CORE_OPEN_DEFS: tuple[tuple[str, str], ...] = (
    ("TWO", "Sen 18:00"),
    ("TDO", "00:00"),
    ("TLO", "01:30"),
    ("TNYO", "07:30"),
)
EXTENDED_OPEN_DEFS: tuple[tuple[str, str], ...] = (
    ("TAO", "19:30"),
    ("NY0830", "08:30"),
    ("NY0930", "09:30"),
    ("TPMO", "13:30"),
    ("TMO", "TMO"),
    ("TYO", "TYO"),
)
ALL_OPEN_DEFS: tuple[tuple[str, str], ...] = CORE_OPEN_DEFS + EXTENDED_OPEN_DEFS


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


def interval_minutes(interval: str) -> int:
    """Konversi token interval ke durasi menit."""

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

    core_labels = dict(CORE_OPEN_DEFS)
    ext_labels = dict(EXTENDED_OPEN_DEFS)

    two_lvl = _build_true_open_level(
        code="TWO",
        label=core_labels["TWO"],
        target_ny=two_target_ny,
        ny_now=ny_now,
        current_price=current_price,
        ordered_series=ordered_series,
        max_interval_min=240,
        ny_tz=ny_tz,
    )
    tdo_lvl = _build_true_open_level(
        code="TDO",
        label=core_labels["TDO"],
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
        label=core_labels["TLO"],
        target_ny=tlo_target_ny,
        ny_now=ny_now,
        current_price=current_price,
        ordered_series=ordered_series,
        max_interval_min=30,
        ny_tz=ny_tz,
    )
    tnyo_lvl = _build_true_open_level(
        code="TNYO",
        label=core_labels["TNYO"],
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
                label=ext_labels["TAO"],
                target_ny=tao_target_ny,
                ny_now=ny_now,
                current_price=current_price,
                ordered_series=ordered_series,
                max_interval_min=30,
                ny_tz=ny_tz,
            ),
            _build_true_open_level(
                code="NY0830",
                label=ext_labels["NY0830"],
                target_ny=ny830_target_ny,
                ny_now=ny_now,
                current_price=current_price,
                ordered_series=ordered_series,
                max_interval_min=30,
                ny_tz=ny_tz,
            ),
            _build_true_open_level(
                code="NY0930",
                label=ext_labels["NY0930"],
                target_ny=ny930_target_ny,
                ny_now=ny_now,
                current_price=current_price,
                ordered_series=ordered_series,
                max_interval_min=30,
                ny_tz=ny_tz,
            ),
            _build_true_open_level(
                code="TPMO",
                label=ext_labels["TPMO"],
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
    price_format: PriceFormat | None = None,
) -> str:
    """Format bundel fakta Quarterly Theory menjadi blok ringkas hemat token untuk prompt."""

    fmt = (price_format or PriceFormat()).fmt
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
