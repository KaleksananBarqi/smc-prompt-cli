"""Pure, deterministic structure analysis (spec §7).

Implements, in order:
  1. :func:`prepare_series`       — drop the half-open candle, validate history
  2. :func:`compute_atr`          — ATR(14) with simple-mean smoothing
  3. :func:`detect_swings`        — N-bar Williams fractal + ATR separation
                                    filter + alternating-skeleton post-pass
  4. :func:`classify_structure`   — mechanical Bullish / Bearish / Equal
                                    Highs/Lows / Ranging
  5. :func:`detect_equal_levels`  — clustered equal highs/lows (liquidity pool)
  6. :func:`detect_fvg`           — mechanical 3-candle Fair Value Gaps + fill
  7. :func:`compute_level_status` — swept/untested flag per level
  8. :func:`compute_distance_metrics` — signed distance to reference swings
  9. :func:`reference_sanity_warnings` — contradictions vs ``structure_class``

No randomness; no recursion; no lookahead beyond the fractal window. All
functions are network-free and unit-testable in isolation.

Important: analysis runs over the *full* closed series (which includes the
``context_buffer`` fetched beyond the emitted table), so swings near the left
edge of the emitted table remain detectable. Only the emitted table is
truncated to the requested row count.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import timedelta, timezone
from decimal import Decimal
from typing import Sequence
from zoneinfo import ZoneInfo

import pandas as pd

from . import config as cfg
from .errors import InsufficientDataError
from .models import (
    BPRZone,
    Candle,
    DistanceMetrics,
    EqualLevel,
    FVG,
    FVGDirection,
    MarketRegime,
    OpeningGap,
    OpeningGapKind,
    OrderBlock,
    OteLevels,
    RangeBox,
    ReferenceFacts,
    RejectionBlock,
    SdProjections,
    StructureClass,
    StructureSignal,
    SwingPoint,
    SwingType,
    TimeframeAnalysis,
    VolatilityMetrics,
    VolumeMetrics,
)


_BREAK_STATUSES: frozenset[str] = frozenset({"broken", "pending_break"})
_SWEEP_STATUSES: frozenset[str] = frozenset({"wick_sweep", "reclaim_sweep"})


@dataclass(frozen=True)
class SeriesStats:
    """Diagnostics returned alongside the prepared series."""

    closed_count: int
    emitted_count: int
    requested_count: int
    zero_volume_streak: int

    @property
    def was_reduced(self) -> bool:
        """True when fewer closed candles exist than were requested."""

        return self.emitted_count < self.requested_count


# --------------------------------------------------------------------------
# 1. Series preparation
# --------------------------------------------------------------------------


def minimum_required(swing_lookback: int, atr_period: int) -> int:
    """Minimum closed candles needed for ATR + at least one fractal window."""

    return max(cfg.MIN_CANDLES, atr_period + 1, swing_lookback)


def prepare_series(
    candles: Sequence[Candle],
    *,
    timeframe: str,
    requested: int,
    swing_lookback: int = cfg.DEFAULT_SWING_LOOKBACK,
    atr_period: int = cfg.DEFAULT_ATR_PERIOD,
) -> tuple[list[Candle], SeriesStats]:
    """Drop the half-open candle and enforce minimum history.

    Auto-reduces the emitted table length when fewer closed candles exist than
    requested (non-fatal; the caller emits a WARNING). Raises
    :class:`InsufficientDataError` when history is below the minimum needed
    for the fractal window + ATR.
    """

    closed = [candle for candle in candles if candle.is_closed]

    required_min = minimum_required(swing_lookback, atr_period)
    if len(closed) < required_min:
        raise InsufficientDataError(
            f"Not enough closed {timeframe} history to compute structure "
            f"(need >= {required_min}, got {len(closed)})."
        )

    streak = 0
    for candle in reversed(closed):
        if candle.volume == 0:
            streak += 1
        else:
            break

    emitted_count = min(requested, len(closed))
    stats = SeriesStats(
        closed_count=len(closed),
        emitted_count=emitted_count,
        requested_count=requested,
        zero_volume_streak=streak,
    )
    return closed, stats


def emitted_table(closed: Sequence[Candle], emitted_count: int) -> list[Candle]:
    """Return the last ``emitted_count`` closed candles (oldest -> newest)."""

    return list(closed)[-emitted_count:]


# --------------------------------------------------------------------------
# 2. ATR(14)
# --------------------------------------------------------------------------


def _true_range_series(candles: Sequence[Candle]) -> pd.Series:
    """Hitung deret True Range klasik dari urutan candle tertutup."""

    highs = pd.Series([float(c.high) for c in candles], dtype="float64")
    lows = pd.Series([float(c.low) for c in candles], dtype="float64")
    closes = pd.Series([float(c.close) for c in candles], dtype="float64")

    prev_close = closes.shift(1)
    return pd.concat(
        [
            (highs - lows),
            (highs - prev_close).abs(),
            (lows - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)


def compute_atr(
    candles: Sequence[Candle], period: int = cfg.DEFAULT_ATR_PERIOD
) -> Decimal:
    """Classic True Range with simple-mean smoothing over the last ``period``."""

    if len(candles) < period + 1:
        raise InsufficientDataError(
            f"Not enough closed candles to compute ATR({period}) "
            f"(need >= {period + 1}, got {len(candles)})."
        )

    tr = _true_range_series(candles)
    atr = tr.iloc[1:].tail(period).mean()
    return Decimal(str(round(float(atr), 10)))


def compute_volatility_compression(
    candles: Sequence[Candle],
    *,
    atr_period: int = cfg.DEFAULT_ATR_PERIOD,
    baseline_period: int = cfg.DEFAULT_VOLATILITY_BASELINE_PERIOD,
    compressed_mult: Decimal = cfg.DEFAULT_VOLATILITY_COMPRESSED_MULT,
    expanding_mult: Decimal = cfg.DEFAULT_VOLATILITY_EXPANDING_MULT,
) -> VolatilityMetrics | None:
    """Hitung rasio ATR(14) terkini terhadap rata-rata ATR baseline untuk mendeteksi kompresi/ekspansi."""

    if len(candles) < atr_period + 5:
        return None

    tr = _true_range_series(candles)
    atr_series = tr.iloc[1:].rolling(atr_period).mean().dropna()
    if len(atr_series) < 5:
        return None

    baseline_slice = atr_series.tail(baseline_period)
    current_atr = Decimal(str(round(float(atr_series.iloc[-1]), 10)))
    baseline_atr = Decimal(str(round(float(baseline_slice.mean()), 10)))
    if baseline_atr <= 0:
        return None

    ratio = (current_atr / baseline_atr).quantize(Decimal("0.01"))
    if ratio < compressed_mult:
        state = "Compressed"
    elif ratio > expanding_mult:
        state = "Expanding"
    else:
        state = "Normal"

    return VolatilityMetrics(
        ratio=ratio,
        state=state,
    )


# --------------------------------------------------------------------------
# 2b. Volume-derived confirmation facts (Phase 5, #16)
# --------------------------------------------------------------------------


def compute_relative_volume(
    candles: Sequence[Candle],
    *,
    period: int = cfg.DEFAULT_VOLUME_MEAN_PERIOD,
    spike_mult: Decimal = cfg.DEFAULT_VOLUME_SPIKE_MULT,
    enabled: bool = True,
) -> VolumeMetrics | None:
    """Compute ``last / mean(last ``period`` volumes)`` and the spike flag.

    Purely mechanical: the window is the last ``period`` closed candles
    (including the last one). Returns ``None`` when fewer than two candles are
    available so no fabricated ratio is emitted, and the ratio is ``0``-safe
    (a zero mean volume yields a ``Decimal("0")`` relative volume rather than a
    division error). ``is_spike`` is ``relative >= spike_mult``.

    ``enabled=False`` (``config.volume_available`` is False for providers whose
    feed carries no real volume, e.g. OANDA's tick counts) returns ``None`` so
    the facts render ``n/a`` instead of a fabricated ``x0.00``/``spike: no``.
    """

    if not enabled:
        return None
    if len(candles) < 2:
        return None

    window = list(candles)[-period:] if period > 0 else list(candles)
    if not window:
        return None

    total = sum((candle.volume for candle in window), Decimal("0"))
    mean = total / Decimal(len(window))
    last = window[-1].volume

    if mean == 0:
        relative = Decimal("0")
    else:
        # Quantize to a fixed scale so the ratio (and its rendering) is
        # byte-stable across inputs.
        relative = (last / mean).quantize(Decimal("0.0001"))

    return VolumeMetrics(
        relative=relative,
        is_spike=relative >= Decimal(str(spike_mult)),
        mean=mean,
        last=last,
        window=len(window),
    )


# --------------------------------------------------------------------------
# 3. Swing detection (N-bar Williams fractal)
# --------------------------------------------------------------------------


def enforce_alternation(swings: Sequence[SwingPoint]) -> list[SwingPoint]:
    """Collapse runs of consecutive same-type swings to the extreme one.

    The ATR-merge pass only compares a candidate against the last *same-type*
    swing and may ``pop()``+``append()``, which can leave consecutive same-type
    swings (H,H,L,L). This deterministic O(n) post-pass walks the sequence once
    and keeps a genuine alternating H/L/H/L skeleton: within a run of same-type
    swings it retains the single most extreme one (max price for HIGH, min price
    for LOW). For equal extremes the first-seen is kept (deterministic tie-break).
    No recursion, no lookahead.
    """

    result: list[SwingPoint] = []
    for swing in swings:
        if result and result[-1].type is swing.type:
            if swing.is_more_extreme_than(result[-1]):
                result[-1] = swing
            # else: keep the existing representative of this run
        else:
            result.append(swing)
    return result


def detect_swings(
    candles: Sequence[Candle],
    *,
    n: int = cfg.DEFAULT_SWING_LOOKBACK,
    atr_value: Decimal | None = None,
    merge_mult: Decimal = cfg.DEFAULT_SWING_MERGE_ATR_MULT,
) -> list[SwingPoint]:
    """Detect fractal swings and apply the deterministic ATR separation filter.

    The ATR filter is followed by :func:`enforce_alternation`, so the returned
    sequence is always a genuine alternating H/L/H/L skeleton. That skeleton is
    what classification, reference selection and the rendered swing table consume.
    """

    if n % 2 == 0 or n < 3:
        raise ValueError("fractal window n must be an odd integer >= 3")

    half = (n - 1) // 2
    raw: list[SwingPoint] = []

    for i in range(half, len(candles) - half):
        center = candles[i]
        window = candles[i - half : i + half + 1]

        others = [c for j, c in enumerate(window) if j != half]
        if not others:
            continue

        is_high = center.high > max(c.high for c in others)
        is_low = center.low < min(c.low for c in others)

        if is_high:
            raw.append(
                SwingPoint(i, center.open_time, center.high, SwingType.HIGH)
            )
        elif is_low:
            raw.append(
                SwingPoint(i, center.open_time, center.low, SwingType.LOW)
            )

    if atr_value is None:
        return raw

    threshold = merge_mult * atr_value
    filtered: list[SwingPoint] = []
    for swing in raw:
        last_same_index: int | None = None
        for idx in range(len(filtered) - 1, -1, -1):
            if filtered[idx].type is swing.type:
                last_same_index = idx
                break

        if last_same_index is None:
            filtered.append(swing)
            continue

        last_same = filtered[last_same_index]
        if abs(swing.price - last_same.price) < threshold:
            if swing.is_more_extreme_than(last_same):
                filtered.pop(last_same_index)
                filtered.append(swing)
            # else: keep the prior, more significant swing
        else:
            filtered.append(swing)

    # Final deterministic cleanup: never leak consecutive same-type swings.
    return enforce_alternation(filtered)


def detect_range_swings(
    candles: Sequence[Candle],
    *,
    n: int = cfg.DEFAULT_SWING_LOOKBACK,
    atr_value: Decimal | None = None,
    min_leg_atr_mult: Decimal = cfg.DEFAULT_SWING_MERGE_ATR_MULT,
) -> list[SwingPoint]:
    """Deteksi swing khusus analisis Range Box dengan filter ekskursi leg berlawanan.

    Berbeda dari :func:`detect_swings` yang menggabungkan swing bertipe sama dalam
    radius ``merge_mult × ATR`` (sehingga sentuhan ulang pada support/resistance datar
    terhapus), fungsi ini mempertahankan seluruh pantulan bergantian selama panjang leg
    dari swing berlawanan sebelumnya mencapai ``>= min_leg_atr_mult × ATR``.
    """

    raw = enforce_alternation(detect_swings(candles, n=n, atr_value=None))
    if atr_value is None or atr_value <= 0:
        return raw

    threshold = min_leg_atr_mult * atr_value
    kept: list[SwingPoint] = []
    for swing in raw:
        if not kept:
            kept.append(swing)
        elif swing.type is kept[-1].type:
            if swing.is_more_extreme_than(kept[-1]):
                kept[-1] = swing
        elif abs(swing.price - kept[-1].price) >= threshold:
            kept.append(swing)
    return kept


def _attach_swing_statuses(
    candles: Sequence[Candle], swings: Sequence[SwingPoint]
) -> tuple[SwingPoint, ...]:
    """Sematkan status level dan umur sweep ``(Nc)`` pada setiap swing secara deterministik."""

    result: list[SwingPoint] = []
    for swing in swings:
        status, sweep_age = compute_level_status_with_age(
            candles, swing, swing.type
        )
        result.append(
            replace(swing, status=status, sweep_age_candles=sweep_age)
        )
    return tuple(result)


# --------------------------------------------------------------------------
# 4. Structure classification (mechanical — never "bias")
# --------------------------------------------------------------------------


def classify_structure(
    swings: Sequence[SwingPoint],
    config: cfg.Config,
    *,
    atr_value: Decimal | None = None,
) -> StructureClass:
    """Classify structure from the most recent swings (spec §4.4/§7.2).

    Strict ``>`` / ``<`` comparisons alone would collapse two near-equal highs
    (the textbook liquidity pool) into ``Ranging/Mixed``. When the equal-levels
    tolerance (``equal_levels_atr_mult × ATR``) is available and BOTH the last
    high and the last low sit within it of their predecessor, the distinct
    :data:`StructureClass.EQUAL_LEVELS` fact is returned instead.
    """

    if len(swings) < config.structure_min_swings:
        return StructureClass.RANGING

    recent = list(swings)[-config.structure_last_swings :]
    highs = [s for s in recent if s.type is SwingType.HIGH]
    lows = [s for s in recent if s.type is SwingType.LOW]

    if len(highs) < 2 or len(lows) < 2:
        return StructureClass.RANGING

    hh = highs[-1].price > highs[-2].price
    hl = lows[-1].price > lows[-2].price
    lh = highs[-1].price < highs[-2].price
    ll = lows[-1].price < lows[-2].price

    if atr_value is not None:
        tol = config.equal_levels_atr_mult * atr_value
        high_equal = abs(highs[-1].price - highs[-2].price) <= tol
        low_equal = abs(lows[-1].price - lows[-2].price) <= tol
        if high_equal and low_equal:
            return StructureClass.EQUAL_LEVELS

    if hh and hl:
        if lows[-1].status in _BREAK_STATUSES:
            return StructureClass.RANGING
        return StructureClass.BULLISH
    if lh and ll:
        if highs[-1].status in _BREAK_STATUSES:
            return StructureClass.RANGING
        return StructureClass.BEARISH
    return StructureClass.RANGING


# --------------------------------------------------------------------------
# 4b. Equal highs / equal lows (liquidity pool facts)
# --------------------------------------------------------------------------


def _equal_clusters(
    swings: Sequence[SwingPoint], swing_type: SwingType, tol: Decimal
) -> list[EqualLevel]:
    """Cluster same-type swings whose prices are within ``tol`` of each other.

    Scans swings in chronological order, ignoring swings whose status is
    ``broken`` or ``pending_break`` (liquidity already invalidated). A swing
    joins the open cluster when its price is within ``tol`` of the cluster's
    representative (the running most extreme price); otherwise the cluster
    closes and a new one opens. Only clusters of size >= 2 are emitted, in
    chronological order. Deterministic.
    """

    clusters: list[EqualLevel] = []
    price: Decimal | None = None
    count = 0

    def close() -> None:
        nonlocal price, count
        if price is not None and count >= 2:
            clusters.append(EqualLevel(price=price, count=count))
        price = None
        count = 0

    for swing in swings:
        if swing.type is not swing_type:
            continue
        if swing.status in _BREAK_STATUSES:
            continue
        if price is None:
            price, count = swing.price, 1
            continue
        if abs(swing.price - price) <= tol:
            count += 1
            if swing_type is SwingType.HIGH:
                if swing.price > price:
                    price = swing.price
            else:
                if swing.price < price:
                    price = swing.price
        else:
            close()
            price, count = swing.price, 1

    close()
    return clusters


def detect_equal_levels(
    swings: Sequence[SwingPoint],
    tol: Decimal,
    *,
    current_price: Decimal | None = None,
) -> tuple[tuple[EqualLevel, ...], tuple[EqualLevel, ...]]:
    """Return ``(equal_highs, equal_lows)`` as tuples of :class:`EqualLevel`.

    ``tol`` is the absolute price tolerance, normally
    ``config.equal_levels_atr_mult × ATR``. When ``current_price`` is provided,
    equal highs (BSL) are filtered to ``cluster.price >= current_price`` and
    equal lows (SSL) to ``cluster.price <= current_price``. Empty tuples when
    no active pool exists.
    """

    raw_highs = _equal_clusters(swings, SwingType.HIGH, tol)
    raw_lows = _equal_clusters(swings, SwingType.LOW, tol)
    if current_price is not None:
        raw_highs = [c for c in raw_highs if c.price >= current_price]
        raw_lows = [c for c in raw_lows if c.price <= current_price]
    return tuple(raw_highs), tuple(raw_lows)


# --------------------------------------------------------------------------
# 4c. Mechanical Fair Value Gaps (3-candle price gaps)
# --------------------------------------------------------------------------


def _fvg_mitigation(
    candles: Sequence[Candle],
    index: int,
    direction: FVGDirection,
    lower: Decimal,
    upper: Decimal,
) -> tuple[bool, int | None]:
    """Return (filled, mitigated_candle_index) when a later candle closes the gap.

    A bullish gap is filled when any later closed candle's low trades at or
    below its lower bound; a bearish gap when any later closed candle's high
    trades at or above its upper bound. Deterministic, closed-series only.
    """

    for j in range(index + 1, len(candles)):
        candle = candles[j]
        if direction is FVGDirection.BULLISH:
            if candle.low <= lower:
                return True, j
        else:
            if candle.high >= upper:
                return True, j
    return False, None


def _fvg_filled(
    candles: Sequence[Candle],
    index: int,
    direction: FVGDirection,
    lower: Decimal,
    upper: Decimal,
) -> bool:
    """True when a candle strictly after the birth candle fully closes the gap."""

    return _fvg_mitigation(candles, index, direction, lower, upper)[0]


def _fvg_inversion(
    candles: Sequence[Candle],
    index: int,
    direction: FVGDirection,
    lower: Decimal,
    upper: Decimal,
) -> tuple[bool, int | None]:
    """Deteksi apakah FVG telah terinversi oleh penutupan body candle berlawanan (IFVG)."""

    for j in range(index + 1, len(candles)):
        candle = candles[j]
        if direction is FVGDirection.BULLISH:
            if candle.close < lower:
                return True, j
        else:
            if candle.close > upper:
                return True, j
    return False, None


def detect_fvg(
    candles: Sequence[Candle],
    min_gap_atr_mult: Decimal,
    *,
    atr_value: Decimal | None = None,
) -> list[FVG]:
    """Detect mechanical 3-candle Fair Value Gaps (spec §4.7).

    A bullish FVG exists at candle ``i`` when ``low[i] > high[i-2]`` (range
    ``[high[i-2], low[i]]``); a bearish FVG when ``high[i] < low[i-2]`` (range
    ``[high[i], low[i-2]]``). Purely mechanical — derivable from OHLC alone.

    Gaps narrower than ``min_gap_atr_mult × ATR`` (when ``atr_value`` is given)
    are discarded as sub-noise, mirroring the equal-levels tolerance pattern.
    The returned list is chronological (oldest -> newest); the 3rd candle's
    open time is the gap's birth timestamp. No lookahead beyond the 3-candle
    window; no I/O; deterministic.
    """

    fvgs: list[FVG] = []
    if len(candles) < 3:
        return fvgs

    threshold = (
        min_gap_atr_mult * atr_value if atr_value is not None else Decimal("0")
    )

    for i in range(2, len(candles)):
        first = candles[i - 2]
        third = candles[i]

        if third.low > first.high:
            direction = FVGDirection.BULLISH
            lower, upper = first.high, third.low
        elif third.high < first.low:
            direction = FVGDirection.BEARISH
            lower, upper = third.high, first.low
        else:
            continue

        if (upper - lower) < threshold:
            continue

        filled, mitigated_idx = _fvg_mitigation(
            candles, i, direction, lower, upper
        )
        inverted, inverted_idx = _fvg_inversion(
            candles, i, direction, lower, upper
        )
        ce = (lower + upper) / Decimal("2")
        fvgs.append(
            FVG(
                direction=direction,
                lower=lower,
                upper=upper,
                birth_time=third.open_time,
                filled=filled,
                index=i,
                mitigated_index=mitigated_idx,
                ce=ce,
                inverted=inverted,
                inverted_index=inverted_idx,
            )
        )

    return fvgs


# --------------------------------------------------------------------------
# 4d. Mechanical FVG-Linked Order Blocks (OB)
# --------------------------------------------------------------------------


def detect_order_blocks(
    candles: Sequence[Candle],
    fvgs: Sequence[FVG],
    *,
    swings: Sequence[SwingPoint] | None = None,
) -> list[OrderBlock]:
    """Detect mechanical FVG-linked Order Blocks (termasuk Breaker Block pasca-sweep).

    For each FVG at index ``i``:
    - Bullish FVG: Looks back from ``i-2`` to ``max(0, i-4)`` for the latest bearish
      candle (close < open). If none, falls back to the candle with the lowest low in that range.
    - Bearish FVG: Looks back from ``i-2`` to ``max(0, i-4)`` for the latest bullish
      candle (close > open). If none, falls back to the candle with the highest high in that range.
    - Evaluates mitigation status against candles strictly after the OB's birth:
      * "invalidated": body closed past distal boundary (close < lower for BULL, close > upper for BEAR).
      * "tapped": traded into zone (low <= upper for BULL, high >= lower for BEAR) without invalidation.
      * "unmitigated": never traded into zone.
    - OB berstatus "invalidated" yang didahului ekstensi/sweep sebelum ditembus penuh
      ditandai sebagai ``is_breaker=True`` (Breaker Block) selama belum dibatalkan balik.
    Deduplicates multiple FVGs sharing the same base candle.
    """

    obs: list[OrderBlock] = []
    seen_indices: set[tuple[FVGDirection, int]] = set()

    for fvg in fvgs:
        i = fvg.index
        if i < 2 or i >= len(candles):
            continue

        start_idx = max(0, i - 4)
        end_idx = i - 2  # inclusive

        base_idx: int | None = None
        if fvg.direction is FVGDirection.BULLISH:
            for idx in range(end_idx, start_idx - 1, -1):
                if candles[idx].close < candles[idx].open:
                    base_idx = idx
                    break
            if base_idx is None:
                base_idx = min(
                    range(start_idx, end_idx + 1),
                    key=lambda idx: candles[idx].low,
                )
        else:
            for idx in range(end_idx, start_idx - 1, -1):
                if candles[idx].close > candles[idx].open:
                    base_idx = idx
                    break
            if base_idx is None:
                base_idx = max(
                    range(start_idx, end_idx + 1),
                    key=lambda idx: candles[idx].high,
                )

        key = (fvg.direction, base_idx)
        if key in seen_indices:
            continue
        seen_indices.add(key)

        base_candle = candles[base_idx]
        lower = base_candle.low
        upper = base_candle.high
        mt = (lower + upper) / Decimal("2")
        birth_time = base_candle.open_time

        status = "unmitigated"
        invalidated_idx: int | None = None

        for j in range(fvg.index + 1, len(candles)):
            c = candles[j]
            if fvg.direction is FVGDirection.BULLISH:
                if c.close < lower:
                    status = "invalidated"
                    invalidated_idx = j
                    break
                elif c.low <= upper:
                    status = "tapped"
            else:
                if c.close > upper:
                    status = "invalidated"
                    invalidated_idx = j
                    break
                elif c.high >= lower:
                    status = "tapped"

        is_breaker = False
        is_mitigation = False
        breaker_mitigated = False
        if status == "invalidated" and invalidated_idx is not None:
            is_bull_ob = fvg.direction is FVGDirection.BULLISH
            prior_ref: Decimal | None = None

            if swings:
                opp_type = SwingType.HIGH if is_bull_ob else SwingType.LOW
                prior_swings = [
                    s.price for s in swings if s.type is opp_type and s.index < base_idx
                ]
                if prior_swings:
                    prior_ref = (
                        max(prior_swings[-2:]) if is_bull_ob else min(prior_swings[-2:])
                    )
            else:
                # Fallback lokal bila dipanggil tanpa `swings`: cari 3-bar swing pivot sebelum base_idx
                for k in range(1, max(1, base_idx)):
                    if is_bull_ob and candles[k].high > candles[k - 1].high and candles[k].high > candles[k + 1].high:
                        prior_ref = candles[k].high if prior_ref is None else max(prior_ref, candles[k].high)
                    elif (not is_bull_ob) and candles[k].low < candles[k - 1].low and candles[k].low < candles[k + 1].low:
                        prior_ref = candles[k].low if prior_ref is None else min(prior_ref, candles[k].low)

            if prior_ref is not None and invalidated_idx > base_idx:
                if is_bull_ob:
                    peak_before_inv = max(c.high for c in candles[base_idx:invalidated_idx])
                    had_sweep = peak_before_inv > prior_ref
                else:
                    trough_before_inv = min(c.low for c in candles[base_idx:invalidated_idx])
                    had_sweep = trough_before_inv < prior_ref

                if had_sweep:
                    is_breaker = True
                else:
                    # Kegagalan mencetak HH/LL baru (failure swing) sebelum OB ditembus = Mitigation Block
                    is_mitigation = True

                for m in range(invalidated_idx + 1, len(candles)):
                    if is_bull_ob and candles[m].close > upper:
                        breaker_mitigated = True
                        break
                    if (not is_bull_ob) and candles[m].close < lower:
                        breaker_mitigated = True
                        break

        obs.append(
            OrderBlock(
                direction=fvg.direction,
                lower=lower,
                upper=upper,
                mt=mt,
                birth_time=birth_time,
                index=base_idx,
                status=status,
                invalidated_index=invalidated_idx,
                is_breaker=is_breaker,
                is_mitigation=is_mitigation,
                breaker_mitigated=breaker_mitigated,
            )
        )

    obs.sort(key=lambda ob: ob.index)
    return obs


def detect_bpr(
    fvgs: Sequence[FVG],
    candles: Sequence[Candle],
    *,
    max_index_distance: int = 15,
) -> list[BPRZone]:
    """Deteksi Balanced Price Range (BPR) dari irisan Bullish FVG dan Bearish FVG berlawanan."""

    bprs: list[BPRZone] = []
    seen_ranges: set[tuple[Decimal, Decimal]] = set()

    for idx_a, a in enumerate(fvgs):
        for b in fvgs[idx_a + 1 :]:
            if (b.index - a.index) > max_index_distance:
                break
            if a.direction is b.direction:
                continue
            ov_low = max(a.lower, b.lower)
            ov_high = min(a.upper, b.upper)
            if ov_low >= ov_high:
                continue
            key = (ov_low, ov_high)
            if key in seen_ranges:
                continue
            seen_ranges.add(key)

            filled = False
            for j in range(b.index + 1, len(candles)):
                c = candles[j]
                if b.direction is FVGDirection.BULLISH and c.close < ov_low:
                    filled = True
                    break
                if b.direction is FVGDirection.BEARISH and c.close > ov_high:
                    filled = True
                    break

            bprs.append(
                BPRZone(
                    lower=ov_low,
                    upper=ov_high,
                    ce=(ov_low + ov_high) / Decimal("2"),
                    birth_time=b.birth_time,
                    index=b.index,
                    filled=filled,
                )
            )

    bprs.sort(key=lambda z: z.index)
    return bprs


def detect_opening_gaps(candles: Sequence[Candle]) -> list[OpeningGap]:
    """Deteksi NDOG (New Day Opening Gap) dan NWOG (New Week Opening Gap) antar candle."""

    gaps: list[OpeningGap] = []
    if len(candles) < 2:
        return gaps

    ny_tz = ZoneInfo(cfg.NY_TZ_NAME)
    for i in range(1, len(candles)):
        prev = candles[i - 1]
        curr = candles[i]
        if prev.close == curr.open:
            continue
        gap_delta = curr.open_time - prev.close_time
        if gap_delta < timedelta(minutes=30):
            continue

        prev_ny = (
            prev.close_time.replace(tzinfo=timezone.utc)
            if prev.close_time.tzinfo is None
            else prev.close_time.astimezone(timezone.utc)
        ).astimezone(ny_tz)
        curr_ny = (
            curr.open_time.replace(tzinfo=timezone.utc)
            if curr.open_time.tzinfo is None
            else curr.open_time.astimezone(timezone.utc)
        ).astimezone(ny_tz)

        if gap_delta >= timedelta(hours=24) or (
            prev_ny.weekday() == 4 and curr_ny.weekday() in (6, 0)
        ):
            kind = "NWOG"
        else:
            kind = "NDOG"

        lo = min(prev.close, curr.open)
        hi = max(prev.close, curr.open)
        filled = False
        for j in range(i, len(candles)):
            c = candles[j]
            if prev.close > curr.open and c.high >= hi:
                filled = True
                break
            if prev.close < curr.open and c.low <= lo:
                filled = True
                break

        gaps.append(
            OpeningGap(
                kind=kind,
                lower=lo,
                upper=hi,
                ce=(lo + hi) / Decimal("2"),
                birth_time=curr.open_time,
                index=i,
                filled=filled,
            )
        )
    return gaps


def detect_volume_imbalance(
    candles: Sequence[Candle],
    min_gap_atr_mult: Decimal,
    *,
    atr_value: Decimal | None = None,
) -> list[OpeningGap]:
    """Deteksi Volume Imbalance (celah antar body candle yang wick-nya masih bertumpukan)."""

    vis: list[OpeningGap] = []
    if len(candles) < 2:
        return vis

    threshold = (
        min_gap_atr_mult * atr_value if atr_value is not None else Decimal("0")
    )
    for i in range(1, len(candles)):
        prev = candles[i - 1]
        curr = candles[i]
        prev_hi = max(prev.open, prev.close)
        prev_lo = min(prev.open, prev.close)
        curr_hi = max(curr.open, curr.close)
        curr_lo = min(curr.open, curr.close)

        kind: OpeningGapKind | None = None
        lo = Decimal("0")
        hi = Decimal("0")
        if curr_lo > prev_hi and curr.low <= prev.high:
            kind = "VI_BULL"
            lo, hi = prev_hi, curr_lo
        elif curr_hi < prev_lo and curr.high >= prev.low:
            kind = "VI_BEAR"
            lo, hi = curr_hi, prev_lo
        else:
            continue

        if (hi - lo) < threshold:
            continue

        filled = False
        for j in range(i + 1, len(candles)):
            c = candles[j]
            if kind == "VI_BULL" and c.low <= lo:
                filled = True
                break
            if kind == "VI_BEAR" and c.high >= hi:
                filled = True
                break

        vis.append(
            OpeningGap(
                kind=kind,
                lower=lo,
                upper=hi,
                ce=(lo + hi) / Decimal("2"),
                birth_time=curr.open_time,
                index=i,
                filled=filled,
            )
        )
    return vis


def detect_rejection_blocks(
    candles: Sequence[Candle],
    swings: Sequence[SwingPoint],
) -> list[RejectionBlock]:
    """Deteksi Rejection Block (zona wick >= 50% range candle) pada swing aktif non-broken."""

    blocks: list[RejectionBlock] = []
    if not candles or not swings:
        return blocks

    for s in swings:
        if s.status == "broken" or s.index < 0 or s.index >= len(candles):
            continue
        c = candles[s.index]
        total_range = c.high - c.low
        if total_range <= 0:
            continue
        body_hi = max(c.open, c.close)
        body_lo = min(c.open, c.close)
        if s.type is SwingType.HIGH:
            wick = c.high - body_hi
            if wick * Decimal("2") >= total_range and wick > 0:
                blocks.append(
                    RejectionBlock(
                        direction=FVGDirection.BEARISH,
                        lower=body_hi,
                        upper=c.high,
                        birth_time=c.open_time,
                        index=s.index,
                    )
                )
        else:
            wick = body_lo - c.low
            if wick * Decimal("2") >= total_range and wick > 0:
                blocks.append(
                    RejectionBlock(
                        direction=FVGDirection.BULLISH,
                        lower=c.low,
                        upper=body_lo,
                        birth_time=c.open_time,
                        index=s.index,
                    )
                )
    return blocks


# --------------------------------------------------------------------------
# 4e. Level breach status & Sweep Recency (untested / wick_sweep / reclaim_sweep / pending_break / broken)
# --------------------------------------------------------------------------


def compute_level_status_with_age(
    candles: Sequence[Candle], level: SwingPoint, swing_type: SwingType
) -> tuple[str, int | None]:
    """Kembalikan ``(status, sweep_age_candles)`` untuk ``level`` pada deret candle tertutup setelah lahirnya.

    ``sweep_age_candles`` hanya terisi bila status akhir adalah ``"wick_sweep"``
    atau ``"reclaim_sweep"``, diukur dalam jumlah candle tertutup sejak kejadian
    sweep terakhir (``0`` berarti baru terjadi pada candle tertutup terakhir).
    """

    subsequent = [
        (idx, c) for idx, c in enumerate(candles) if c.open_time > level.open_time
    ]
    if not subsequent:
        return "untested", None

    is_high = swing_type is SwingType.HIGH

    def _wick_breached(candle: Candle) -> bool:
        return candle.high > level.price if is_high else candle.low < level.price

    def _closed_outside(candle: Candle) -> bool:
        return candle.close > level.price if is_high else candle.close < level.price

    if not any(_wick_breached(c) for _, c in subsequent):
        return "untested", None

    max_consecutive = 0
    curr_consecutive = 0
    has_reclaim = False
    last_sweep_idx: int | None = None

    for idx, c in subsequent:
        if _closed_outside(c):
            curr_consecutive += 1
            if curr_consecutive > max_consecutive:
                max_consecutive = curr_consecutive
        else:
            if curr_consecutive == 1:
                has_reclaim = True
                last_sweep_idx = idx
            elif curr_consecutive == 0 and _wick_breached(c):
                last_sweep_idx = idx
            curr_consecutive = 0

    if max_consecutive >= 2:
        return "broken", None
    if curr_consecutive == 1 and _closed_outside(subsequent[-1][1]):
        return "pending_break", None

    age = (len(candles) - 1) - last_sweep_idx if last_sweep_idx is not None else None
    if has_reclaim:
        return "reclaim_sweep", age
    return "wick_sweep", age


def compute_level_status(
    candles: Sequence[Candle], level: SwingPoint, swing_type: SwingType
) -> str:
    """Return status for ``level`` over closed candles strictly after its birth.

    Statuses:
    - ``"untested"``: Price never breached the level.
    - ``"broken"``: Price closed outside the level for >= 2 consecutive candles (BOS).
    - ``"pending_break"``: The latest closed candle is the first candle to close outside the level.
    - ``"reclaim_sweep"``: A candle closed outside the level, but the next candle closed back inside (2-candle stop hunt).
    - ``"wick_sweep"``: Wick breached the level but every breaching candle closed inside (1-candle rejection).
    """

    return compute_level_status_with_age(candles, level, swing_type)[0]


def detect_clean_turtle_soup(
    candles: Sequence[Candle],
    swings: Sequence[SwingPoint],
    *,
    price_format: cfg.PriceFormat | None = None,
    max_age: int = 3,
) -> str | None:
    """Deteksi Clean Turtle Soup segar (sweep likuiditas + body close penolakan kuat).

    Mengembalikan ringkasan sinyal terbaru dalam rentang ``max_age`` candle tertutup
    terakhir, atau ``None`` bila tidak ada penolakan sweep yang valid.
    """

    if not candles or not swings:
        return None

    fmt = (price_format or cfg.PriceFormat()).fmt
    best_candidate: tuple[int, str] | None = None

    for s in reversed(swings):
        status, age = compute_level_status_with_age(candles, s, s.type)
        if status not in ("wick_sweep", "reclaim_sweep") or age is None:
            continue
        if age < 0 or age > max_age:
            continue
        candle_idx = len(candles) - 1 - age
        if candle_idx < 0 or candle_idx >= len(candles):
            continue
        c = candles[candle_idx]
        if s.type is SwingType.HIGH:
            strong_reject = (
                c.close < c.open
                and c.close < s.price
                and (c.high - c.close) >= (c.close - c.low)
            )
            label = "Bearish"
        else:
            strong_reject = (
                c.close > c.open
                and c.close > s.price
                and (c.close - c.low) >= (c.high - c.close)
            )
            label = "Bullish"

        if strong_reject:
            summary = f"{label} Turtle Soup @ {fmt(s.price)} ({age}c lalu)"
            if best_candidate is None or age < best_candidate[0]:
                best_candidate = (age, summary)

    return best_candidate[1] if best_candidate is not None else None


def detect_cisd(
    candles: Sequence[Candle],
    swings: Sequence[SwingPoint],
    *,
    price_format: cfg.PriceFormat | None = None,
    max_age: int = 8,
) -> StructureSignal | None:
    """Deteksi Change in State of Delivery (CISD) mekanis pasca-sweep likuiditas."""

    if not candles or not swings:
        return None

    fmt = (price_format or cfg.PriceFormat()).fmt
    n = len(candles)
    best: StructureSignal | None = None

    for s in reversed(swings):
        status, age = compute_level_status_with_age(candles, s, s.type)
        if status not in ("wick_sweep", "reclaim_sweep") or age is None:
            continue
        sweep_idx = n - 1 - age
        if sweep_idx < 0 or sweep_idx >= n:
            continue

        is_bull = s.type is SwingType.LOW
        # Untuk Bullish CISD cari candle bearish terakhir; untuk Bearish CISD cari candle bullish terakhir
        is_delivery_candle = (
            (lambda c: c.close < c.open) if is_bull else (lambda c: c.close > c.open)
        )
        cursor = sweep_idx
        while cursor >= 0 and not is_delivery_candle(candles[cursor]):
            if sweep_idx - cursor >= 2:
                break
            cursor -= 1
        if cursor < 0 or not is_delivery_candle(candles[cursor]):
            continue

        first_idx = cursor
        while first_idx > 0 and is_delivery_candle(candles[first_idx - 1]):
            first_idx -= 1
        delivery_open = candles[first_idx].open

        for j in range(max(cursor + 1, sweep_idx), n):
            confirmed = (
                candles[j].close > delivery_open
                if is_bull
                else candles[j].close < delivery_open
            )
            if confirmed:
                confirm_age = n - 1 - j
                if confirm_age <= max_age:
                    direction = (
                        FVGDirection.BULLISH if is_bull else FVGDirection.BEARISH
                    )
                    lbl = "Bullish" if is_bull else "Bearish"
                    sig = StructureSignal(
                        kind="CISD",
                        direction=direction,
                        level=delivery_open,
                        age=confirm_age,
                        summary=f"{lbl} CISD @ {fmt(delivery_open)} ({confirm_age}c lalu)",
                    )
                    if best is None or confirm_age < best.age:
                        best = sig
                break

    return best


def detect_mss_events(
    candles: Sequence[Candle],
    swings: Sequence[SwingPoint],
    fvgs: Sequence[FVG] = (),
    *,
    price_format: cfg.PriceFormat | None = None,
    max_age: int = 10,
) -> StructureSignal | None:
    """Deteksi event Market Structure Shift (MSS / CHoCH) deterministik pasca-sweep."""

    if not candles or len(swings) < 2:
        return None

    fmt = (price_format or cfg.PriceFormat()).fmt
    n = len(candles)
    best: StructureSignal | None = None

    for s in reversed(swings):
        status, age = compute_level_status_with_age(candles, s, s.type)
        if status not in ("wick_sweep", "reclaim_sweep") or age is None:
            continue
        sweep_idx = n - 1 - age
        if sweep_idx < 0 or sweep_idx >= n:
            continue

        is_bull = s.type is SwingType.LOW
        opp_type = SwingType.HIGH if is_bull else SwingType.LOW
        priors = [h for h in swings if h.type is opp_type and h.index < sweep_idx]
        if not priors:
            continue
        opp = priors[-1]
        target_dir = FVGDirection.BULLISH if is_bull else FVGDirection.BEARISH

        for j in range(sweep_idx, n):
            broke = candles[j].close > opp.price if is_bull else candles[j].close < opp.price
            if broke:
                confirm_age = n - 1 - j
                if confirm_age <= max_age:
                    has_fvg = any(
                        f.direction is target_dir and sweep_idx <= f.index <= j + 2
                        for f in fvgs
                    )
                    fvg_tag = ", +FVG" if has_fvg else ""
                    lbl = "Bullish" if is_bull else "Bearish"
                    op_char = ">" if is_bull else "<"
                    sig = StructureSignal(
                        kind="MSS",
                        direction=target_dir,
                        level=opp.price,
                        age=confirm_age,
                        summary=f"{lbl} MSS {op_char} {fmt(opp.price)} ({confirm_age}c lalu{fvg_tag})",
                        with_fvg=has_fvg,
                    )
                    if best is None or confirm_age < best.age:
                        best = sig
                break

    return best


# --------------------------------------------------------------------------
# 5. Distance metrics
# --------------------------------------------------------------------------


def select_reference(
    swings: Sequence[SwingPoint],
    swing_type: SwingType,
    current_price: Decimal,
    mode: str,
) -> SwingPoint:
    """Select the reference swing of ``swing_type``.

    ``nearest``      -> closest by absolute price distance to current price.
    ``most-recent``  -> latest by timestamp (spec §4.5 default reading).
    """

    candidates = [s for s in swings if s.type is swing_type]
    if not candidates:
        raise InsufficientDataError(
            f"No {swing_type.value} swing detected; cannot compute distance."
        )
    if mode == cfg.DISTANCE_REFERENCE_MOST_RECENT:
        return candidates[-1]
    return min(candidates, key=lambda s: (abs(current_price - s.price), -s.index))


def compute_distance_metrics(
    current_price: Decimal,
    swings: Sequence[SwingPoint],
    *,
    mode: str = cfg.DISTANCE_REFERENCE_NEAREST,
    price_format: cfg.PriceFormat | None = None,
) -> tuple[SwingPoint, SwingPoint, DistanceMetrics, DistanceMetrics]:
    """Return (ref_high, ref_low, dist_to_high, dist_to_low)."""

    pf = price_format or cfg.PriceFormat()
    ref_high = select_reference(swings, SwingType.HIGH, current_price, mode)
    ref_low = select_reference(swings, SwingType.LOW, current_price, mode)
    dist_high = DistanceMetrics(
        ref_high, pf.fmt_distance(current_price, ref_high.price)
    )
    dist_low = DistanceMetrics(
        ref_low, pf.fmt_distance(current_price, ref_low.price)
    )
    return ref_high, ref_low, dist_high, dist_low


# --------------------------------------------------------------------------
# 6. Reference facts + sanity warnings
# --------------------------------------------------------------------------


def _direction_word(current_price: Decimal, price: Decimal) -> str:
    """Direction word of a level relative to current price (byte-stable)."""

    if price > current_price:
        return "DI ATAS harga"
    if price < current_price:
        return "DI BAWAH harga"
    return "DI HARGA SAAT INI"


def _format_reference(
    current_price: Decimal,
    swing: SwingPoint,
    *,
    htf: bool,
    status: str,
    price_format: cfg.PriceFormat | None = None,
) -> str:
    """Render one reference level string, payload-ready and byte-stable.

    Format: ``<price> pada <stamp> (<direction word>), status: <swept|untested>``
    where ``<stamp>`` is ``%Y-%m-%d`` for HTF and ``%Y-%m-%d %H:%M`` for LTF.
    """

    pf = price_format or cfg.PriceFormat()
    stamp = (
        cfg.fmt_htf_date(swing.open_time)
        if htf
        else cfg.fmt_ltf_datetime(swing.open_time)
    )
    direction = _direction_word(current_price, swing.price)
    return (
        f"{pf.fmt(swing.price)} pada {stamp} ({direction}), "
        f"status: {status}"
    )


def _window_extreme(
    swings: Sequence[SwingPoint], swing_type: SwingType
) -> SwingPoint | None:
    """Most extreme high/low within the rendered swing window (or None)."""

    candidates = [s for s in swings if s.type is swing_type]
    if not candidates:
        return None
    if swing_type is SwingType.HIGH:
        return max(candidates, key=lambda s: s.price)
    return min(candidates, key=lambda s: s.price)


def format_ref_summary(
    current_price: Decimal,
    recent: SwingPoint,
    nearest: SwingPoint,
    extreme: SwingPoint | None,
    swing_type: SwingType,
    candles: Sequence[Candle],
    *,
    htf: bool,
    atr: Decimal | None = None,
    price_format: cfg.PriceFormat | None = None,
) -> str:
    """Format deduplicated reference summary line for HIGH or LOW."""

    pf = price_format or cfg.PriceFormat()
    fmt = pf.fmt
    type_label = "HIGH" if swing_type is SwingType.HIGH else "LOW"

    def _details(s: SwingPoint, include_distance: bool = True) -> str:
        stamp = (
            cfg.fmt_htf_date(s.open_time)
            if htf
            else cfg.fmt_ltf_datetime(s.open_time)
        )
        raw_status, sweep_age = compute_level_status_with_age(candles, s, swing_type)
        status = cfg.fmt_status_with_recency(raw_status, sweep_age)
        if not include_distance:
            return f"({stamp}, {status})"

        diff = current_price - s.price
        pct = (diff / s.price) * Decimal("100")
        sign = "+" if diff >= 0 else "-"
        pct_str = f"{sign}{abs(pct):.2f}%"
        atr_str = ""
        if atr is not None and atr > Decimal("0"):
            mult = (abs(diff) / atr).quantize(Decimal("0.01"))
            atr_str = f", {mult:.2f}xATR"
        return f"({stamp}, {pct_str}{atr_str}, {status})"

    p_rec = recent.price
    p_near = nearest.price
    p_ext = extreme.price if extreme is not None else None

    # Case 1: All three same
    if p_ext is not None and p_rec == p_near == p_ext:
        return f"- Ref {type_label}: Recent/Nearest/Extreme={fmt(p_rec)} {_details(recent, True)}"

    # Case 2: Recent == Nearest != Extreme
    if p_rec == p_near:
        rec_part = f"Recent/Nearest={fmt(p_rec)} {_details(recent, True)}"
        if p_ext is not None and extreme is not None:
            return f"- Ref {type_label}: {rec_part} | Extreme={fmt(p_ext)} {_details(extreme, False)}"
        return f"- Ref {type_label}: {rec_part}"

    # Case 3: Recent == Extreme != Nearest
    if p_ext is not None and extreme is not None and p_rec == p_ext:
        return (
            f"- Ref {type_label}: Recent/Extreme={fmt(p_rec)} {_details(recent, True)}"
            f" | Nearest={fmt(p_near)} {_details(nearest, True)}"
        )

    # Case 4: Nearest == Extreme != Recent
    if p_ext is not None and extreme is not None and p_near == p_ext:
        return (
            f"- Ref {type_label}: Recent={fmt(p_rec)} {_details(recent, True)}"
            f" | Nearest/Extreme={fmt(p_near)} {_details(nearest, True)}"
        )

    # Case 5: All different
    parts = [
        f"Recent={fmt(p_rec)} {_details(recent, True)}",
        f"Nearest={fmt(p_near)} {_details(nearest, True)}",
    ]
    if p_ext is not None and extreme is not None:
        parts.append(f"Extreme={fmt(p_ext)} {_details(extreme, False)}")
    return f"- Ref {type_label}: " + " | ".join(parts)


def select_dealing_range_bounds(
    swings: Sequence[SwingPoint],
    current_price: Decimal,
    recent_low: SwingPoint,
    recent_high: SwingPoint,
) -> tuple[SwingPoint, SwingPoint]:
    """Pilih batas Dealing Range aktif (non-broken) yang mengapit harga saat ini.

    Jika ``recent_low`` masih valid (bukan ``broken``) dan ``<= current_price``,
    pertahankan ``recent_low``. Jika sudah ``broken`` atau berada di atas
    ``current_price``, cari mundur dari swing terbaru untuk menemukan
    ``SwingType.LOW`` aktif (status ``!= "broken"``) yang ``<= current_price``,
    dengan fallback ke swing low non-broken terendah atau ``recent_low``.
    Logika simetris diterapkan pada ``recent_high`` (``SwingType.HIGH`` aktif
    yang ``>= current_price``).
    """

    lows = [s for s in swings if s.type is SwingType.LOW]
    highs = [s for s in swings if s.type is SwingType.HIGH]

    range_low = recent_low
    if recent_low.status == "broken" or recent_low.price > current_price:
        active_lows_below = [
            s
            for s in reversed(lows)
            if s.status != "broken" and s.price <= current_price
        ]
        if active_lows_below:
            range_low = active_lows_below[0]
        else:
            active_lows = [s for s in lows if s.status != "broken"]
            if active_lows:
                range_low = min(active_lows, key=lambda s: s.price)
            elif lows:
                range_low = min(lows, key=lambda s: s.price)

    range_high = recent_high
    if recent_high.status == "broken" or recent_high.price < current_price:
        active_highs_above = [
            s
            for s in reversed(highs)
            if s.status != "broken" and s.price >= current_price
        ]
        if active_highs_above:
            range_high = active_highs_above[0]
        else:
            active_highs = [s for s in highs if s.status != "broken"]
            if active_highs:
                range_high = max(active_highs, key=lambda s: s.price)
            elif highs:
                range_high = max(highs, key=lambda s: s.price)

    return range_low, range_high


def format_dealing_range_summary(
    current_price: Decimal,
    recent_low: SwingPoint,
    recent_high: SwingPoint,
    *,
    price_format: cfg.PriceFormat | None = None,
) -> str:
    """Format baris ringkasan Dealing Range mekanis beserta Equilibrium (EQ) 50% dan zona valuasi harga."""

    pf = price_format or cfg.PriceFormat()
    fmt = pf.fmt
    eq = (recent_low.price + recent_high.price) / Decimal("2")
    if current_price < eq:
        zone = "DISCOUNT"
    elif current_price > eq:
        zone = "PREMIUM"
    else:
        zone = "AT EQ"
    return (
        f"- Dealing Range (Recent): {fmt(recent_low.price)}–{fmt(recent_high.price)} "
        f"| EQ (50%): {fmt(eq)} (posisi harga: {zone})"
    )


def compute_ote_levels(
    range_low: Decimal,
    range_high: Decimal,
) -> OteLevels | None:
    """Hitung zona Optimal Trade Entry (0.618 / 0.705 / 0.786) untuk sisi Discount & Premium."""

    span = range_high - range_low
    if span <= 0:
        return None
    return OteLevels(
        discount_618=range_high - Decimal("0.618") * span,
        discount_705=range_high - Decimal("0.705") * span,
        discount_786=range_high - Decimal("0.786") * span,
        premium_618=range_low + Decimal("0.618") * span,
        premium_705=range_low + Decimal("0.705") * span,
        premium_786=range_low + Decimal("0.786") * span,
    )


def compute_sd_projections(
    leg_low: Decimal,
    leg_high: Decimal,
) -> SdProjections | None:
    """Hitung proyeksi Standard Deviation (-1.0, -2.0, -2.5, -4.0 SD) dari manipulation leg."""

    span = leg_high - leg_low
    if span <= 0:
        return None
    return SdProjections(
        up_1=leg_high + Decimal("1.0") * span,
        up_2=leg_high + Decimal("2.0") * span,
        up_25=leg_high + Decimal("2.5") * span,
        up_4=leg_high + Decimal("4.0") * span,
        down_1=leg_low - Decimal("1.0") * span,
        down_2=leg_low - Decimal("2.0") * span,
        down_25=leg_low - Decimal("2.5") * span,
        down_4=leg_low - Decimal("4.0") * span,
    )


def select_manipulation_leg(
    swings: Sequence[SwingPoint],
) -> tuple[Decimal, Decimal, FVGDirection] | None:
    """Identifikasi manipulation leg (sweep terakhir vs swing berlawanan sebelumnya) untuk proyeksi SD."""

    if len(swings) < 2:
        return None
    for idx in range(len(swings) - 1, 0, -1):
        sw = swings[idx]
        if sw.status in ("wick_sweep", "reclaim_sweep"):
            prev = swings[idx - 1]
            lo = min(sw.price, prev.price)
            hi = max(sw.price, prev.price)
            if hi > lo:
                direction = (
                    FVGDirection.BULLISH
                    if sw.type is SwingType.LOW
                    else FVGDirection.BEARISH
                )
                return lo, hi, direction
    return None


def format_ote_and_sd_summary(
    current_price: Decimal,
    recent_low: SwingPoint,
    recent_high: SwingPoint,
    *,
    swings: Sequence[SwingPoint] = (),
    price_format: cfg.PriceFormat | None = None,
) -> str:
    """Format ringkasan OTE (0.618/0.705/0.786) dari Dealing Range & proyeksi SD dari manipulation leg."""

    pf = price_format or cfg.PriceFormat()
    fmt = pf.fmt
    ote = compute_ote_levels(recent_low.price, recent_high.price)
    if ote is None:
        return ""

    eq = (recent_low.price + recent_high.price) / Decimal("2")
    in_disc_ote = ote.discount_786 <= current_price <= ote.discount_618
    in_prem_ote = ote.premium_618 <= current_price <= ote.premium_786

    if current_price <= eq:
        ote_tag = " [IN_OTE]" if in_disc_ote else ""
        ote_part = (
            f"OTE Discount (0.618/0.705/0.786): "
            f"{fmt(ote.discount_618)}/{fmt(ote.discount_705)}/{fmt(ote.discount_786)}{ote_tag}"
        )
    else:
        ote_tag = " [IN_OTE]" if in_prem_ote else ""
        ote_part = (
            f"OTE Premium (0.618/0.705/0.786): "
            f"{fmt(ote.premium_618)}/{fmt(ote.premium_705)}/{fmt(ote.premium_786)}{ote_tag}"
        )

    manip_leg = select_manipulation_leg(swings)
    sd_part = ""
    if manip_leg is not None:
        leg_lo, leg_hi, manip_dir = manip_leg
        sd = compute_sd_projections(leg_lo, leg_hi)
        if sd is not None:
            if manip_dir is FVGDirection.BULLISH:
                sd_part = (
                    f" | SD Manip Leg Atas (-1/-2/-2.5/-4): "
                    f"{fmt(sd.up_1)}/{fmt(sd.up_2)}/{fmt(sd.up_25)}/{fmt(sd.up_4)}"
                )
            else:
                sd_part = (
                    f" | SD Manip Leg Bawah (-1/-2/-2.5/-4): "
                    f"{fmt(sd.down_1)}/{fmt(sd.down_2)}/{fmt(sd.down_25)}/{fmt(sd.down_4)}"
                )

    return f"- {ote_part}{sd_part}"


def _select_boundary_cluster(
    candidates: Sequence[SwingPoint],
    swing_type: SwingType,
    tol: Decimal,
    min_touches: int,
    fallback: SwingPoint,
) -> tuple[SwingPoint, list[SwingPoint], int]:
    """Pilih batas klaster multi-touch (diameter <= tol) yang memprioritaskan aksi terkini."""

    if not candidates:
        return fallback, [], 0

    recent_tail = set(candidates[-2:]) if len(candidates) >= 2 else {candidates[-1]}

    def _pick_best_cluster(
        pool: Sequence[SwingPoint],
        *,
        require_recent_anchor: bool,
        require_latest_broken: bool,
    ) -> tuple[SwingPoint, list[SwingPoint], int] | None:
        best_score: tuple[int, int, int] | None = None
        best_members: list[SwingPoint] | None = None
        for anchor in pool:
            # Rentang [anchor, anchor + tol] menjamin diameter klaster (max - min) <= tol.
            members = [
                s for s in pool if anchor.price <= s.price <= anchor.price + tol
            ]
            if len(members) < min_touches:
                continue
            is_recent_anchored = 1 if any(m in recent_tail for m in members) else 0
            if require_recent_anchor and not is_recent_anchored:
                continue
            if require_latest_broken:
                latest_member = max(members, key=lambda s: s.index)
                if latest_member.status not in _BREAK_STATUSES:
                    continue
            max_idx = max(m.index for m in members)
            score = (is_recent_anchored, len(members), max_idx)
            if best_score is None or score > best_score:
                best_score = score
                best_members = members

        if best_members is None:
            return None
        if swing_type is SwingType.HIGH:
            rep = max(best_members, key=lambda s: (s.price, s.index))
        else:
            rep = min(best_members, key=lambda s: (s.price, -s.index))
        return rep, best_members, len(best_members)

    active = [s for s in candidates if s.status not in _BREAK_STATUSES]

    # 1. Prioritaskan klaster aktif yang masih berjangkar pada swing terkini.
    if active:
        found_recent_active = _pick_best_cluster(
            active, require_recent_anchor=True, require_latest_broken=False
        )
        if found_recent_active is not None:
            return found_recent_active

    # 2. Sebelum jatuh ke klaster lama, cek apakah klaster terkini baru saja ditembus (breakout).
    found_recent_broken = _pick_best_cluster(
        candidates, require_recent_anchor=True, require_latest_broken=True
    )
    if found_recent_broken is not None:
        return found_recent_broken

    # 3. Jika tidak ada klaster terkini yang ditembus, cek klaster aktif yang lebih awal di window.
    if active:
        found_older_active = _pick_best_cluster(
            active, require_recent_anchor=False, require_latest_broken=False
        )
        if found_older_active is not None:
            return found_older_active

    # 4. Fallback: hitung anggota klaster di sekitar batas Dealing Range saat ini.
    touch_pool = (
        active if fallback.status not in _BREAK_STATUSES and active else candidates
    )
    touch_members = [s for s in touch_pool if abs(s.price - fallback.price) <= tol]
    if fallback not in touch_members:
        touch_members.append(fallback)
    return fallback, touch_members, max(len(touch_members), 1)


def _resolve_boundary_status(
    candles: Sequence[Candle],
    outer_rep: SwingPoint,
    members: Sequence[SwingPoint],
    swing_type: SwingType,
) -> tuple[str, int | None]:
    """Tentukan status batas Range Box beserta umur sweep tersegar dari anggota klaster.

    Jika ``outer_rep`` merupakan fractal deviasi terbaru yang belum tertembus lagi,
    sapuan likuiditas terhadap anggota klaster sebelumnya tetap terdeteksi sebagai
    ``wick_sweep`` / ``reclaim_sweep`` paling segar.
    """

    outer_status, outer_age = compute_level_status_with_age(
        candles, outer_rep, swing_type
    )
    if outer_status in _BREAK_STATUSES:
        return outer_status, None

    sweep_candidates: list[tuple[int, int, str]] = []
    scan_list = members if members else (outer_rep,)
    for member in scan_list:
        st, age = compute_level_status_with_age(candles, member, swing_type)
        if st in _SWEEP_STATUSES and age is not None:
            priority = 0 if st == "reclaim_sweep" else 1
            sweep_candidates.append((age, priority, st))

    if sweep_candidates:
        best_age, _, best_st = min(sweep_candidates)
        return best_st, best_age

    if outer_status in _SWEEP_STATUSES:
        return outer_status, outer_age
    return "untested", None


def detect_range_box(
    candles: Sequence[Candle],
    swings: Sequence[SwingPoint],
    current_price: Decimal,
    config: cfg.Config,
    *,
    atr: Decimal | None = None,
    recent_low: SwingPoint | None = None,
    recent_high: SwingPoint | None = None,
) -> RangeBox | None:
    """Deteksi Range Box konsolidasi terkini beserta posisi harga (%) dan jumlah touch."""

    if not swings:
        return None

    window = list(swings)[-config.range_window_swings :]
    highs = [s for s in window if s.type is SwingType.HIGH]
    lows = [s for s in window if s.type is SwingType.LOW]
    if not highs:
        highs = [s for s in swings if s.type is SwingType.HIGH]
    if not lows:
        lows = [s for s in swings if s.type is SwingType.LOW]
    if not highs or not lows:
        return None

    tol = (
        config.range_touch_atr_mult * atr if atr is not None else Decimal("0")
    )
    ref_low = recent_low if recent_low is not None else lows[-1]
    ref_high = recent_high if recent_high is not None else highs[-1]
    fallback_low, fallback_high = select_dealing_range_bounds(
        swings, current_price, ref_low, ref_high
    )

    box_high_swing, high_members, high_touches = _select_boundary_cluster(
        highs, SwingType.HIGH, tol, config.range_min_touches, fallback_high
    )
    box_low_swing, low_members, low_touches = _select_boundary_cluster(
        lows, SwingType.LOW, tol, config.range_min_touches, fallback_low
    )

    if box_high_swing.price <= box_low_swing.price:
        box_low_swing, box_high_swing = fallback_low, fallback_high
        if box_high_swing.price <= box_low_swing.price:
            return None
        high_members = [
            s for s in highs if abs(s.price - box_high_swing.price) <= tol
        ] or [box_high_swing]
        low_members = [
            s for s in lows if abs(s.price - box_low_swing.price) <= tol
        ] or [box_low_swing]
        high_touches = len(high_members)
        low_touches = len(low_members)

    box_low = box_low_swing.price
    box_high = box_high_swing.price
    width = box_high - box_low
    eq = (box_low + box_high) / Decimal("2")
    width_pct = (
        ((width / box_low) * Decimal("100")).quantize(Decimal("0.01"))
        if box_low > 0
        else Decimal("0.00")
    )
    width_atr = (
        (width / atr).quantize(Decimal("0.01"))
        if atr is not None and atr > 0
        else None
    )
    is_too_narrow = bool(
        width_atr is not None and width_atr < config.range_min_width_atr_mult
    )
    position_pct = (((current_price - box_low) / width) * Decimal("100")).quantize(
        Decimal("0.1")
    )

    extreme_pct = config.range_extreme_pct
    if position_pct < Decimal("0"):
        zone = "BELOW RANGE (DEVIATION/BREAK)"
    elif position_pct > Decimal("100"):
        zone = "ABOVE RANGE (DEVIATION/BREAK)"
    elif position_pct <= extreme_pct:
        zone = "EXTREME LOW (DISCOUNT)"
    elif position_pct >= (Decimal("100") - extreme_pct):
        zone = "EXTREME HIGH (PREMIUM)"
    else:
        zone = "MIDDLE CHOP ZONE"

    high_status, high_sweep_age = _resolve_boundary_status(
        candles, box_high_swing, high_members, SwingType.HIGH
    )
    low_status, low_sweep_age = _resolve_boundary_status(
        candles, box_low_swing, low_members, SwingType.LOW
    )

    return RangeBox(
        low=box_low,
        high=box_high,
        eq=eq,
        position_pct=position_pct,
        zone=zone,
        width_pct=width_pct,
        width_atr=width_atr,
        is_too_narrow=is_too_narrow,
        high_touches=high_touches,
        low_touches=low_touches,
        high_status=high_status,
        low_status=low_status,
        high_sweep_age=high_sweep_age,
        low_sweep_age=low_sweep_age,
    )


def _is_contraction_pair(
    prev_high: Decimal,
    last_high: Decimal,
    prev_low: Decimal,
    last_low: Decimal,
    tol: Decimal,
) -> bool:
    """Kembalikan True untuk pola penyempitan simetris (LH+HL) atau segitiga satu sisi datar (EQH+HL / LH+EQL)."""

    symmetrical = last_high < prev_high - tol and last_low > prev_low + tol
    ascending_tri = abs(last_high - prev_high) <= tol and last_low > prev_low + tol
    descending_tri = last_high < prev_high - tol and abs(last_low - prev_low) <= tol
    return symmetrical or ascending_tri or descending_tri


def classify_market_regime(
    swings: Sequence[SwingPoint],
    structure_class: StructureClass,
    range_box: RangeBox | None,
    config: cfg.Config,
    *,
    atr: Decimal | None = None,
) -> MarketRegime:
    """Klasifikasikan regime pasar mekanis menjadi 5 kondisi baku (ADR-0006)."""

    recent = list(swings)[-config.structure_last_swings :]
    highs = [s for s in recent if s.type is SwingType.HIGH]
    lows = [s for s in recent if s.type is SwingType.LOW]

    range_tol = (
        config.range_touch_atr_mult * atr if atr is not None else Decimal("0")
    )
    eq_tol = (
        config.equal_levels_atr_mult * atr if atr is not None else Decimal("0")
    )

    # 1. Breakout/Transition: batas Range Box multi-touch baru ditembus,
    # atau swing pelindung tren / batas Contraction terakhir berstatus broken/pending_break.
    if (
        range_box is not None
        and range_box.high_touches >= config.range_min_touches
        and range_box.low_touches >= config.range_min_touches
        and (
            range_box.high_status in _BREAK_STATUSES
            or range_box.low_status in _BREAK_STATUSES
        )
    ):
        return MarketRegime.BREAKOUT_TRANSITION

    is_contraction = False
    if len(highs) >= 2 and len(lows) >= 2:
        hh = highs[-1].price > highs[-2].price
        hl = lows[-1].price > lows[-2].price
        lh = highs[-1].price < highs[-2].price
        ll = lows[-1].price < lows[-2].price
        is_contraction = _is_contraction_pair(
            highs[-2].price, highs[-1].price, lows[-2].price, lows[-1].price, eq_tol
        )
        if (hh and hl and lows[-1].status in _BREAK_STATUSES) or (
            lh and ll and highs[-1].status in _BREAK_STATUSES
        ):
            return MarketRegime.BREAKOUT_TRANSITION
        if is_contraction and (
            highs[-1].status in _BREAK_STATUSES or lows[-1].status in _BREAK_STATUSES
        ):
            return MarketRegime.BREAKOUT_TRANSITION

    # 2. Horizontal Range: cek sebelum Contraction/Trending agar kotak datar
    # dengan micro-drift dalam toleransi 0.35xATR tidak salah terklasifikasi.
    if structure_class is StructureClass.EQUAL_LEVELS:
        return MarketRegime.HORIZONTAL_RANGE

    if (
        range_box is not None
        and range_box.high_touches >= config.range_min_touches
        and range_box.low_touches >= config.range_min_touches
        and range_box.high_status not in _BREAK_STATUSES
        and range_box.low_status not in _BREAK_STATUSES
    ):
        if structure_class in (StructureClass.BULLISH, StructureClass.BEARISH):
            if (
                len(highs) >= 2
                and len(lows) >= 2
                and abs(highs[-1].price - highs[-2].price) <= range_tol
                and abs(lows[-1].price - lows[-2].price) <= range_tol
            ):
                return MarketRegime.HORIZONTAL_RANGE
        elif len(highs) >= 2 and len(lows) >= 2:
            strict_broadening = (
                highs[-1].price > highs[-2].price + range_tol
                and lows[-1].price < lows[-2].price - range_tol
            )
            strict_contracting = (
                highs[-1].price < highs[-2].price - range_tol
                and lows[-1].price > lows[-2].price + range_tol
            )
            if not strict_broadening and not strict_contracting:
                return MarketRegime.HORIZONTAL_RANGE
        else:
            return MarketRegime.HORIZONTAL_RANGE

    # 3. Contraction/Squeeze: cek sebelum Trending agar squeeze pasca-tren tidak tertutup structure_class.
    if is_contraction:
        return MarketRegime.CONTRACTION

    # 4. Trending: Bullish atau Bearish yang bersih di luar Horizontal Range / Contraction.
    if structure_class in (StructureClass.BULLISH, StructureClass.BEARISH):
        return MarketRegime.TRENDING

    # 5. Broadening/Chop: HH+LL melebar, urutan acak, atau swing belum mencukupi.
    return MarketRegime.BROADENING_CHOP


def build_reference_facts(
    current_price: Decimal,
    *,
    htf: bool,
    candles: Sequence[Candle],
    swings: Sequence[SwingPoint],
    rendered_swings: Sequence[SwingPoint],
    recent_high: SwingPoint,
    recent_low: SwingPoint,
    nearest_high: SwingPoint | None = None,
    nearest_low: SwingPoint | None = None,
    price_format: cfg.PriceFormat | None = None,
    atr: Decimal | None = None,
) -> ReferenceFacts:
    """Build the recent/nearest/window-extreme reference strings.

    The reported (mode-selected) reference is the *recent* one for
    ``most-recent`` mode and the *nearest* one for the default ``nearest``
    mode; each level carries its own ``swept``/``untested`` status derived from
    the closed candle series so the two always agree.
    """

    if nearest_high is None:
        nearest_high = select_reference(
            swings, SwingType.HIGH, current_price, cfg.DISTANCE_REFERENCE_NEAREST
        )
    if nearest_low is None:
        nearest_low = select_reference(
            swings, SwingType.LOW, current_price, cfg.DISTANCE_REFERENCE_NEAREST
        )

    window_high = _window_extreme(rendered_swings, SwingType.HIGH)
    window_low = _window_extreme(rendered_swings, SwingType.LOW)

    ref_high_summary = format_ref_summary(
        current_price,
        recent_high,
        nearest_high,
        window_high,
        SwingType.HIGH,
        candles,
        htf=htf,
        atr=atr,
        price_format=price_format,
    )
    ref_low_summary = format_ref_summary(
        current_price,
        recent_low,
        nearest_low,
        window_low,
        SwingType.LOW,
        candles,
        htf=htf,
        atr=atr,
        price_format=price_format,
    )
    range_low, range_high = select_dealing_range_bounds(
        swings, current_price, recent_low, recent_high
    )
    dealing_range_summary = format_dealing_range_summary(
        current_price,
        range_low,
        range_high,
        price_format=price_format,
    )
    ote_sd_summary = format_ote_and_sd_summary(
        current_price,
        range_low,
        range_high,
        swings=swings,
        price_format=price_format,
    )

    return ReferenceFacts(
        recent_high=_format_reference(
            current_price,
            recent_high,
            htf=htf,
            status=compute_level_status(candles, recent_high, SwingType.HIGH),
            price_format=price_format,
        ),
        recent_low=_format_reference(
            current_price,
            recent_low,
            htf=htf,
            status=compute_level_status(candles, recent_low, SwingType.LOW),
            price_format=price_format,
        ),
        nearest_high=_format_reference(
            current_price,
            nearest_high,
            htf=htf,
            status=compute_level_status(candles, nearest_high, SwingType.HIGH),
            price_format=price_format,
        ),
        nearest_low=_format_reference(
            current_price,
            nearest_low,
            htf=htf,
            status=compute_level_status(candles, nearest_low, SwingType.LOW),
            price_format=price_format,
        ),
        window_high=_format_reference(
            current_price,
            window_high if window_high is not None else nearest_high,
            htf=htf,
            status=compute_level_status(
                candles,
                window_high if window_high is not None else nearest_high,
                SwingType.HIGH,
            ),
            price_format=price_format,
        ),
        window_low=_format_reference(
            current_price,
            window_low if window_low is not None else nearest_low,
            htf=htf,
            status=compute_level_status(
                candles,
                window_low if window_low is not None else nearest_low,
                SwingType.LOW,
            ),
            price_format=price_format,
        ),
        ref_high_summary=ref_high_summary,
        ref_low_summary=ref_low_summary,
        dealing_range_summary=dealing_range_summary,
        ote_sd_summary=ote_sd_summary,
    )


def reference_sanity_warnings(
    analysis: TimeframeAnalysis, config: cfg.Config
) -> list[str]:
    """Mechanical contradiction checks between references and structure_class.

    Deterministic; returns an empty list when consistent. Current checks:

    * ``Bullish`` but the nearest low is already broken *above* current price
      (a lower-low structure the reports still call bullish on the near side).
    * ``Bearish`` but the nearest high is already broken *below* current price.
    """

    warnings: list[str] = []
    current = analysis.current_price
    if current is None:
        return warnings

    fmt = config.price_format.fmt

    if (
        analysis.structure_class is StructureClass.BULLISH
        and analysis.nearest_low is not None
        and analysis.nearest_low.price > current
    ):
        warnings.append(
            f"{analysis.timeframe}: structure_class Bullish but nearest low "
            f"{fmt(analysis.nearest_low.price)} is already above "
            f"current price {fmt(current)} (broken level)."
        )

    if (
        analysis.structure_class is StructureClass.BEARISH
        and analysis.nearest_high is not None
        and analysis.nearest_high.price < current
    ):
        warnings.append(
            f"{analysis.timeframe}: structure_class Bearish but nearest high "
            f"{fmt(analysis.nearest_high.price)} is already below "
            f"current price {fmt(current)} (broken level)."
        )

    return warnings


# --------------------------------------------------------------------------
# Orchestration for a single timeframe
# --------------------------------------------------------------------------


def analyze(
    candles: Sequence[Candle],
    *,
    timeframe: str,
    requested: int,
    current_price: Decimal,
    config: cfg.Config,
) -> tuple[TimeframeAnalysis, list[Candle], SeriesStats]:
    """Run the full Layer-A analysis pipeline for one timeframe.

    Returns the analysis, the emitted table candles, and the series stats.
    """

    closed, stats = prepare_series(
        candles,
        timeframe=timeframe,
        requested=requested,
        swing_lookback=config.swing_lookback,
        atr_period=config.atr_period,
    )

    # ATR is ALWAYS computed when enough history exists: it drives the
    # deterministic swing-separation filter (spec §4.2 / §7.1) and must not
    # depend on whether the user wants the ATR lines *displayed*.
    # ``--no-atr`` only suppresses the rendered ATR placeholders, which is
    # handled in ``template_renderer.build_payload``. Coupling it to the
    # computation here would silently change the reported swings/structure.
    atr: Decimal | None = None
    if len(closed) >= config.atr_period + 1:
        atr = compute_atr(closed, config.atr_period)

    swings = detect_swings(
        closed,
        n=config.swing_lookback,
        atr_value=atr,
        merge_mult=config.swing_merge_atr_mult,
    )
    if not swings:
        raise InsufficientDataError(
            f"No swings detected on {timeframe} series "
            f"({len(closed)} closed candles). Prompt not generated."
        )

    swings_with_status = _attach_swing_statuses(closed, swings)
    rendered_swings = tuple(swings_with_status[-config.swings_table_rows :])

    structure = classify_structure(swings_with_status, config, atr_value=atr)
    ref_high, ref_low, dist_high, dist_low = compute_distance_metrics(
        current_price,
        swings_with_status,
        mode=config.distance_reference,
        price_format=config.price_format,
    )

    # Both explicit references are ALWAYS computed: the nearest-by-price pair
    # feeds the *_REF_*_NEAREST payload strings and the structure sanity check
    # even when the reported reference uses ``most-recent`` mode (and vice
    # versa for the recent-by-time pair).
    recent_high = select_reference(
        swings_with_status,
        SwingType.HIGH,
        current_price,
        cfg.DISTANCE_REFERENCE_MOST_RECENT,
    )
    recent_low = select_reference(
        swings_with_status,
        SwingType.LOW,
        current_price,
        cfg.DISTANCE_REFERENCE_MOST_RECENT,
    )
    nearest_high = select_reference(
        swings_with_status,
        SwingType.HIGH,
        current_price,
        cfg.DISTANCE_REFERENCE_NEAREST,
    )
    nearest_low = select_reference(
        swings_with_status,
        SwingType.LOW,
        current_price,
        cfg.DISTANCE_REFERENCE_NEAREST,
    )

    fvgs = tuple(detect_fvg(closed, config.fvg_atr_mult, atr_value=atr))
    order_blocks = tuple(detect_order_blocks(closed, fvgs, swings=swings_with_status))
    bprs = tuple(detect_bpr(fvgs, closed))
    rejection_blocks = tuple(detect_rejection_blocks(closed, swings_with_status))
    opening_gaps = tuple(detect_opening_gaps(closed))
    volume_imbalances = tuple(
        detect_volume_imbalance(closed, config.fvg_atr_mult, atr_value=atr)
    )

    tol = (
        config.equal_levels_atr_mult * atr if atr is not None else Decimal("0")
    )
    equal_highs, equal_lows = detect_equal_levels(
        swings_with_status, tol, current_price=current_price
    )

    volume = compute_relative_volume(
        closed,
        period=config.volume_mean_period,
        spike_mult=config.volume_spike_mult,
        enabled=config.volume_available,
    )
    volatility = compute_volatility_compression(
        closed,
        atr_period=config.atr_period,
        baseline_period=config.volatility_baseline_period,
        compressed_mult=config.volatility_compressed_mult,
        expanding_mult=config.volatility_expanding_mult,
    )
    raw_range_swings = detect_range_swings(
        closed,
        n=config.swing_lookback,
        atr_value=atr,
        min_leg_atr_mult=config.swing_merge_atr_mult,
    )
    range_swings_with_status = (
        _attach_swing_statuses(closed, raw_range_swings)
        if raw_range_swings
        else swings_with_status
    )
    range_box = detect_range_box(
        closed,
        range_swings_with_status,
        current_price,
        config,
        atr=atr,
        recent_low=recent_low,
        recent_high=recent_high,
    )
    market_regime = classify_market_regime(
        range_swings_with_status,
        structure,
        range_box,
        config,
        atr=atr,
    )

    reference_facts = build_reference_facts(
        current_price,
        htf=not cfg.is_intraday_interval(timeframe),
        candles=closed,
        swings=swings_with_status,
        rendered_swings=rendered_swings,
        recent_high=recent_high,
        recent_low=recent_low,
        nearest_high=nearest_high,
        nearest_low=nearest_low,
        price_format=config.price_format,
        atr=atr,
    )

    turtle_soup_signal = detect_clean_turtle_soup(
        closed,
        swings_with_status,
        price_format=config.price_format,
    )
    cisd_signal = detect_cisd(
        closed,
        swings_with_status,
        price_format=config.price_format,
    )
    mss_signal = detect_mss_events(
        closed,
        swings_with_status,
        fvgs,
        price_format=config.price_format,
    )

    analysis = TimeframeAnalysis(
        timeframe=timeframe,
        structure_class=structure,
        swing_high=ref_high,
        swing_low=ref_low,
        dist_to_high=dist_high,
        dist_to_low=dist_low,
        atr=atr,
        candle_count=stats.emitted_count,
        closed_count=stats.closed_count,
        swings=swings_with_status,
        swing_high_status=compute_level_status(closed, ref_high, SwingType.HIGH),
        swing_low_status=compute_level_status(closed, ref_low, SwingType.LOW),
        equal_highs=equal_highs,
        equal_lows=equal_lows,
        fvgs=fvgs,
        order_blocks=order_blocks,
        rendered_swings=rendered_swings,
        reference_facts=reference_facts,
        current_price=current_price,
        nearest_high=nearest_high,
        nearest_low=nearest_low,
        nearest_high_status=compute_level_status(
            closed, nearest_high, SwingType.HIGH
        ),
        nearest_low_status=compute_level_status(
            closed, nearest_low, SwingType.LOW
        ),
        volume=volume,
        market_regime=market_regime,
        range_box=range_box,
        volatility=volatility,
        turtle_soup_signal=turtle_soup_signal,
        bprs=bprs,
        cisd_signal=cisd_signal,
        mss_signal=mss_signal,
        rejection_blocks=rejection_blocks,
        opening_gaps=opening_gaps,
        volume_imbalances=volume_imbalances,
    )
    return analysis, emitted_table(closed, stats.emitted_count), stats
