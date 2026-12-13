"""Modul deteksi Sequential SMT (SSMT) dan Cracks in Correlation lanjutan."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal, Sequence
from zoneinfo import ZoneInfo

from . import config as cfg
from .models import Candle, FVGDirection
from .ny_session import NY_TZ_NAME
from .structure_analyzer import detect_fvg, detect_mss_events, detect_swings


@dataclass(frozen=True)
class SSMTResult:
    """Hasil deteksi Sequential SMT (Normal atau Hidden) antar dua kuartal berurutan."""

    cycle: str
    timeframe: str
    direction: str
    kind: str
    detail: str


def _to_ny(dt: datetime, ny_tz: ZoneInfo) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).astimezone(ny_tz)
    return dt.astimezone(ny_tz)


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
