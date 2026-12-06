"""Immutable defaults, configuration dataclass and byte-stable formatting rules.

Values come from ``docs/DESIGN_SPEC.md`` §11 (defaults) and §8.1 (formatting
primitives). This module is a leaf: it must not import any other smc_prompt
module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Sequence
from zoneinfo import ZoneInfo

from .errors import ConfigError

# --------------------------------------------------------------------------
# Intervals / endpoint paths (no API key, read-only public market data only)
# --------------------------------------------------------------------------

HTF_INTERVAL: str = "1d"
MTF_INTERVAL: str = "1h"
LTF_INTERVAL: str = "15m"

#: Zona waktu lokal default untuk panduan waktu & warning Quarterly Theory.
DEFAULT_LOCAL_TZ: str = "Asia/Jakarta"
#: Variabel environment opsional untuk mengganti zona waktu lokal CLI/Wizard.
ENV_LOCAL_TZ: str = "SMC_LOCAL_TZ"
#: Zona waktu acuan pasar New York (otomatis EST/EDT DST).
NY_TZ_NAME: str = "America/New_York"

#: Trading style preset names.
PRESET_INTRADAY: str = "intraday"
PRESET_SNIPER: str = "sniper"
PRESET_BALANCED: str = "balanced"
PRESET_SWING: str = "swing"
PRESET_SCALP: str = "scalp"

DEFAULT_PRESET: str = PRESET_INTRADAY

#: Standardized 3-tier timeframe presets: name -> (htf, mtf, ltf).
TIMEFRAME_PRESETS: dict[str, tuple[str, str, str]] = {
    PRESET_INTRADAY: ("1d", "1h", "15m"),
    PRESET_SNIPER: ("4h", "1h", "5m"),
    PRESET_BALANCED: ("4h", "1h", "15m"),
    PRESET_SWING: ("1d", "4h", "1h"),
    PRESET_SCALP: ("1h", "15m", "5m"),
}


def resolve_preset(preset: str | None) -> tuple[str, str, str] | None:
    """Resolve a trading style preset name to a canonical (htf, mtf, ltf) tuple.

    Raises :class:`~smc_prompt.errors.ConfigError` when the preset is not recognized.
    """
    if not preset:
        return None
    key = preset.strip().lower()
    if key not in TIMEFRAME_PRESETS:
        allowed = ", ".join(TIMEFRAME_PRESETS.keys())
        raise ConfigError(
            f"Preset gaya trading '{preset}' tidak dikenal. Pilihan valid: {allowed}."
        )
    return TIMEFRAME_PRESETS[key]

#: Every kline interval Binance Futures accepts, in ascending-duration order. Used
#: to validate ``--htf-interval`` / ``--mtf-interval`` / ``--ltf-interval``.
BINANCE_INTERVALS: tuple[str, ...] = (
    "1m",
    "3m",
    "5m",
    "15m",
    "30m",
    "1h",
    "2h",
    "4h",
    "6h",
    "8h",
    "12h",
    "1d",
    "3d",
    "1w",
    "1M",
)

#: Human-readable label rendered in the prompt for each Binance interval. Kept
#: explicit (rather than a blanket ``.upper()``) so that minute intervals stay
#: lowercase and cannot collide with the month interval ``1M``. The defaults
#: reproduce the frozen labels ``Daily`` (for ``1d``) and ``1H`` (for ``1h``).
INTERVAL_LABELS: dict[str, str] = {
    "1m": "1m",
    "3m": "3m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1H",
    "2h": "2H",
    "4h": "4H",
    "6h": "6H",
    "8h": "8H",
    "12h": "12H",
    "1d": "Daily",
    "3d": "3D",
    "1w": "1W",
    "1M": "1M",
}


def validate_interval(value: str, *, flag: str = "--htf-interval") -> str:
    """Return ``value`` when it is a valid Binance interval, else raise.

    Raises :class:`~smc_prompt.errors.ConfigError` (exit 2) listing the full
    allowed set so the message is self-documenting.
    """

    if value not in BINANCE_INTERVALS:
        raise ConfigError(
            f"{flag} must be one of: " + ", ".join(BINANCE_INTERVALS) + "."
        )
    return value


def interval_label(interval: str) -> str:
    """Return the prompt label for a Binance interval (falls back to verbatim)."""

    return INTERVAL_LABELS.get(interval, interval)


#: Kumpulan token interval untuk timeframe harian ke atas (>= 1d).
DAILY_OR_ABOVE_INTERVALS: frozenset[str] = frozenset(
    {
        "1d",
        "3d",
        "7d",
        "30d",
        "1w",
        "1M",
        "1day",
        "1week",
        "1month",
        "Day1",
        "Week1",
        "Month1",
        "D",
        "W",
        "M",
        "D1",
        "W1",
        "MN1",
    }
)


def is_intraday_interval(interval: str) -> bool:
    """Kembalikan True jika ``interval`` berdurasi kurang dari satu hari (< 1d)."""

    return interval.strip() not in DAILY_OR_ABOVE_INTERVALS


KLINES_PATH: str = "/fapi/v1/klines"
TICKER_PRICE_PATH: str = "/fapi/v1/ticker/price"
EXCHANGE_INFO_PATH: str = "/fapi/v1/exchangeInfo"
#: Binance server time (``GET /fapi/v1/time``). Preferring the exchange clock
#: over the host clock keeps ``is_closed`` and ``GENERATED_AT_UTC`` immune to a
#: skewed local clock. See ``data_fetcher.fetch_server_time``.
TIME_PATH: str = "/fapi/v1/time"

# --------------------------------------------------------------------------
# Base URL fallback list (orchestrator decision, see brief §3 notes)
# --------------------------------------------------------------------------

#: Approved public hosts, tried in order. Fail over on connection errors,
#: HTTP 451 (geo-block) and HTTP 403. Overridable constant.
DEFAULT_BASE_URLS: tuple[str, ...] = (
    "https://fapi.binance.com",
)

# --------------------------------------------------------------------------
# Data providers (Binance / Twelve Data / OANDA)
# --------------------------------------------------------------------------
# The analysis pipeline is provider-agnostic: it consumes ``Sequence[Candle]``.
# A provider is any class exposing the fetcher-parity seam
# (``validate_symbol`` / ``fetch_klines`` / ``fetch_current_price`` /
# ``fetch_server_time`` / ``price_notes`` / ``with_now``). Binance is the
# default; the FX/metal providers make spot XAUUSD analyzable, which Binance
# ST> cannot serve (no fiat/metal instruments listed).

PROVIDER_BINANCE: str = "binance"
PROVIDER_BITUNIX: str = "bitunix"
PROVIDER_MEXC: str = "mexc"
PROVIDER_GATE: str = "gate"
PROVIDER_TWELVEDATA: str = "twelvedata"
PROVIDER_OANDA: str = "oanda"
PROVIDER_MT5: str = "mt5"
PROVIDERS: tuple[str, ...] = (
    PROVIDER_BINANCE,
    PROVIDER_BITUNIX,
    PROVIDER_MEXC,
    PROVIDER_GATE,
    PROVIDER_TWELVEDATA,
    PROVIDER_OANDA,
    PROVIDER_MT5,
)

#: Urutan prioritas rantai failover otomatis untuk provider crypto publik (USDT-M Futures).
CRYPTO_FAILOVER_CHAIN: tuple[str, ...] = (
    PROVIDER_BINANCE,
    PROVIDER_BITUNIX,
    PROVIDER_MEXC,
    PROVIDER_GATE,
)

#: Human-readable provider names used in messages / the prompt banner.
PROVIDER_LABELS: dict[str, str] = {
    PROVIDER_BINANCE: "Binance",
    PROVIDER_BITUNIX: "Bitunix",
    PROVIDER_MEXC: "MEXC",
    PROVIDER_GATE: "Gate.io",
    PROVIDER_TWELVEDATA: "Twelve Data",
    PROVIDER_OANDA: "OANDA",
    PROVIDER_MT5: "MetaTrader 5 (Local)",
}

#: Canonical interval -> Bitunix ``interval`` parameter.
BITUNIX_INTERVAL_MAP: dict[str, str] = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1h",
    "2h": "2h",
    "4h": "4h",
    "6h": "6h",
    "8h": "8h",
    "12h": "12h",
    "1d": "1d",
    "3d": "3d",
    "1w": "1w",
}

#: Canonical interval -> MEXC Futures ``interval`` parameter.
MEXC_INTERVAL_MAP: dict[str, str] = {
    "1m": "Min1",
    "5m": "Min5",
    "15m": "Min15",
    "30m": "Min30",
    "1h": "Min60",
    "4h": "Hour4",
    "8h": "Hour8",
    "1d": "Day1",
    "1w": "Week1",
    "1M": "Month1",
}

#: Canonical interval -> Gate.io Futures ``interval`` parameter.
GATE_INTERVAL_MAP: dict[str, str] = {
    "1m": "1m",
    "3m": "3m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1h",
    "2h": "2h",
    "4h": "4h",
    "6h": "6h",
    "8h": "8h",
    "12h": "12h",
    "1d": "1d",
    "7d": "7d",
    "1w": "1w",
    "30d": "30d",
}

#: Canonical (Binance-style) interval -> Twelve Data ``interval`` parameter.
#: Twelve Data natively supports ``4h`` so the default trio maps 1:1.
TWELVEDATA_INTERVAL_MAP: dict[str, str] = {
    "1m": "1min",
    "5m": "5min",
    "15m": "15min",
    "30m": "30min",
    "1h": "1h",
    "2h": "2h",
    "4h": "4h",
    "1d": "1day",
    "1w": "1week",
    "1M": "1month",
}

#: Canonical interval -> OANDA v20 ``granularity``. OANDA natively supports H4
#: so the default trio maps 1:1.
OANDA_INTERVAL_MAP: dict[str, str] = {
    "1m": "M1",
    "5m": "M5",
    "15m": "M15",
    "30m": "M30",
    "1h": "H1",
    "4h": "H4",
    "1d": "D",
    "1w": "W",
    "1M": "M",
}

#: Pemetaan interval kanonis -> token timeframe MQL5 pada MetaTrader 5 Lokal.
MT5_INTERVAL_MAP: dict[str, str] = {
    "1m": "M1",
    "5m": "M5",
    "15m": "M15",
    "30m": "M30",
    "1h": "H1",
    "2h": "H2",
    "4h": "H4",
    "6h": "H6",
    "8h": "H8",
    "12h": "H12",
    "1d": "D1",
    "1w": "W1",
    "1M": "MN1",
}

#: Batas waktu tunggu default (detik) untuk respons bridge file-based MT5.
DEFAULT_MT5_TIMEOUT_SECONDS: float = 10.0


def default_mt5_files_dir() -> str:
    """Kembalikan lokasi default direktori ``MQL5/Files`` pada instalasi MT5 Wine."""

    return str(
        Path.home()
        / ".wine"
        / "drive_c"
        / "Program Files"
        / "MetaTrader 5"
        / "MQL5"
        / "Files"
    )

#: Default Bitunix Futures host.
BITUNIX_HOST: str = "https://fapi.bitunix.com"

#: Default MEXC Futures host.
MEXC_HOST: str = "https://api.mexc.com"

#: Default Gate.io Futures host.
GATE_HOST: str = "https://api.gateio.ws"

#: Default OANDA v20 host. ``practice`` (demo) is the default because a free
#: practice account is enough to read candles; ``live`` needs a funded account.
OANDA_ENV_PRACTICE: str = "practice"
OANDA_ENV_LIVE: str = "live"
OANDA_ENVS: tuple[str, ...] = (OANDA_ENV_PRACTICE, OANDA_ENV_LIVE)
OANDA_HOSTS: dict[str, str] = {
    OANDA_ENV_PRACTICE: "https://api-fxpractice.oanda.com",
    OANDA_ENV_LIVE: "https://api-fxtrade.oanda.com",
}

#: Default Twelve Data host.
TWELVEDATA_HOST: str = "https://api.twelvedata.com"

#: Canonical symbol -> provider spelling, for instruments whose provider code is
#: not derivable by the generic FX heuristic (see :func:`provider_symbol`).
PROVIDER_SYMBOLS: dict[str, dict[str, str]] = {
    PROVIDER_TWELVEDATA: {"XAUUSD": "XAU/USD"},
    PROVIDER_OANDA: {"XAUUSD": "XAU_USD"},
}

#: Price precision used when a provider has no exchange ``tickSize`` metadata.
#: Spot XAUUSD quotes on 2 decimals at every mainstream venue.
FALLBACK_TICK_DECIMALS: int = 2

#: The provider display name reaches the prompt through the ``{{provider}}``
#: render variable (see ``template_renderer.PROVIDER_NAME_VAR``) rather than a
#: placeholder, so one byte-frozen template serves Binance, Twelve Data and
#: OANDA. The mapping itself lives in :data:`PROVIDER_LABELS`.


def provider_label(provider: str) -> str:
    """Human-readable provider name (falls back to the raw slug)."""

    return PROVIDER_LABELS.get(provider, provider)


def provider_symbol(provider: str, symbol: str) -> str:
    """Map a canonical uppercase symbol to the provider's instrument code.

    Binance and Bitunix use the canonical spelling verbatim (e.g. ``BTCUSDT``).
    MEXC and Gate Futures use underscore delimiters (e.g. ``BTC_USDT``).
    The FX providers accept a separated form (``XAU/USD`` for Twelve Data,
    ``XAU_USD`` for OANDA); the explicit :data:`PROVIDER_SYMBOLS` table covers
    the metallic pairs, and a deterministic 6-letter FX heuristic (``EURUSD`` ->
    ``EUR/USD`` / ``EUR_USD``) covers the common currency majors. Anything else
    is passed through verbatim so a caller can supply the provider's own instrument code.
    """

    normalized = (symbol or "").strip().upper()
    if provider == PROVIDER_MT5:
        return (symbol or "").strip()
    if provider in (PROVIDER_BINANCE, PROVIDER_BITUNIX):
        return normalized

    if provider in (PROVIDER_MEXC, PROVIDER_GATE):
        if "_" in normalized:
            return normalized
        for suffix in ("USDT", "USDC", "USD", "BUSD"):
            if normalized.endswith(suffix) and len(normalized) > len(suffix):
                base = normalized[:-len(suffix)]
                return f"{base}_{suffix}"
        if len(normalized) == 6 and normalized.isalpha():
            return f"{normalized[:3]}_{normalized[3:]}"
        return normalized

    explicit = PROVIDER_SYMBOLS.get(provider, {})
    if normalized in explicit:
        return explicit[normalized]

    if len(normalized) == 6 and normalized.isalpha():
        separator = "/" if provider == PROVIDER_TWELVEDATA else "_"
        return f"{normalized[:3]}{separator}{normalized[3:]}"
    return normalized


def provider_interval(provider: str, interval: str) -> str:
    """Translate a canonical interval into the provider's interval token.

    Raises :class:`~smc_prompt.errors.ConfigError` (exit 2) naming the flag and
    the provider's full allowed set when the interval is unsupported there.
    """

    if provider == PROVIDER_BINANCE:
        return interval

    if provider == PROVIDER_BITUNIX:
        table = BITUNIX_INTERVAL_MAP
    elif provider == PROVIDER_MEXC:
        table = MEXC_INTERVAL_MAP
    elif provider == PROVIDER_GATE:
        table = GATE_INTERVAL_MAP
    elif provider == PROVIDER_TWELVEDATA:
        table = TWELVEDATA_INTERVAL_MAP
    elif provider == PROVIDER_OANDA:
        table = OANDA_INTERVAL_MAP
    elif provider == PROVIDER_MT5:
        table = MT5_INTERVAL_MAP
    else:  # pragma: no cover - guarded by build_config
        return interval

    try:
        return table[interval]
    except KeyError as exc:
        raise ConfigError(
            f"Provider '{provider_label(provider)}' does not support the "
            f"interval '{interval}'. Allowed: " + ", ".join(table) + "."
        ) from exc

# --------------------------------------------------------------------------
# Numeric defaults
# --------------------------------------------------------------------------

DEFAULT_HTF_CANDLES: int = 90
DEFAULT_MTF_CANDLES: int = 186
DEFAULT_LTF_CANDLES: int = 192
DEFAULT_HTF_RENDER_CANDLES: int = 20
DEFAULT_MTF_RENDER_CANDLES: int = 30
DEFAULT_LTF_RENDER_CANDLES: int = 40
DEFAULT_SWING_LOOKBACK: int = 5
DEFAULT_SWING_MERGE_ATR_MULT: Decimal = Decimal("0.5")
DEFAULT_ATR_PERIOD: int = 14
DEFAULT_STRUCTURE_MIN_SWINGS: int = 4
DEFAULT_STRUCTURE_LAST_SWINGS: int = 6
#: Rows kept in the rendered swing-sequence table(s), oldest -> newest capped to
#: the last N swings that are ACTUALLY rendered.
DEFAULT_SWINGS_TABLE_ROWS: int = 12
#: Tolerance for "equal" swing levels, expressed as a multiple of ATR(14). Used
#: both for the Equal-Highs/Lows liquidity-pool facts and for the HH/HL/LH/LL vs
#: EQH/EQL label derivation, so the two always agree.
DEFAULT_EQUAL_LEVELS_ATR_MULT: Decimal = Decimal("0.1")
#: Minimum Fair Value Gap size, expressed as a multiple of ATR(14). Gaps smaller
#: than ``fvg_atr_mult × ATR`` are treated as sub-noise and discarded. Mirrors
#: the equal-levels tolerance pattern (spec §4.7).
DEFAULT_FVG_ATR_MULT: Decimal = Decimal("0.1")
#: Number of newest Fair Value Gaps rendered per timeframe table (oldest -> newest
#: within the emitted window).
DEFAULT_FVG_TABLE_ROWS: int = 8
DEFAULT_OB_TABLE_ROWS: int = 5
#: Batas jarak maksimum POI (FVG/OB) pada MTF dan LTF terhadap current_price
#: dalam kelipatan ATR(14) timeframe terkait (ADR-0003).
DEFAULT_MAX_POI_ATR_MULT: Decimal = Decimal("5.0")
#: Jumlah swing terbaru untuk mendeteksi klaster batas Range Box aktif (ADR-0006).
DEFAULT_RANGE_WINDOW_SWINGS: int = 12
#: Toleransi sentuhan (touch) batas Range Box dalam kelipatan ATR(14), terpisah dari
#: ``equal_levels_atr_mult`` milik pool EQH/EQL (ADR-0006).
DEFAULT_RANGE_TOUCH_ATR_MULT: Decimal = Decimal("0.35")
#: Jumlah minimal touch pada batas atas dan batas bawah untuk regime Horizontal Range.
DEFAULT_RANGE_MIN_TOUCHES: int = 2
#: Lebar Range Box minimal dalam kelipatan ATR(14); di bawah nilai ini ditandai Too Narrow.
DEFAULT_RANGE_MIN_WIDTH_ATR_MULT: Decimal = Decimal("2.0")
#: Batas persentase zona ekstrem Range Box (<=25% = Extreme Low, >=75% = Extreme High).
DEFAULT_RANGE_EXTREME_PCT: Decimal = Decimal("25")
#: Ambang jumlah touch batas range yang menandakan risiko kejenuhan (Boundary Exhaustion).
DEFAULT_RANGE_EXHAUSTION_TOUCHES: int = 4
#: Jumlah bar baseline rolling ATR(14) untuk metrik kompresi volatilitas.
DEFAULT_VOLATILITY_BASELINE_PERIOD: int = 50
#: Ambang rasio ATR saat ini vs baseline untuk status Compressed (<0.75x) & Expanding (>1.25x).
DEFAULT_VOLATILITY_COMPRESSED_MULT: Decimal = Decimal("0.75")
DEFAULT_VOLATILITY_EXPANDING_MULT: Decimal = Decimal("1.25")
DEFAULT_CONTEXT_BUFFER: int = 50
FETCH_LIMIT_MAX: int = 1000
DEFAULT_REQUEST_TIMEOUT: float = 10.0
DEFAULT_RETRY_MAX: int = 3
DEFAULT_RETRY_BACKOFF_BASE: float = 1.0
DEFAULT_RETRY_BACKOFF_FACTOR: float = 2.0
DEFAULT_OUTPUT_DIR: str = "output"
DEFAULT_DELISTED_ZERO_VOLUME_STREAK: int = 3

#: Bobot alokasi posisi Dual-Entry (Entry 1 Aggressive 40%, Entry 2 Moderate 60%).
DEFAULT_DUAL_ENTRY_WEIGHTS: tuple[Decimal, Decimal] = (
    Decimal("0.4"),
    Decimal("0.6"),
)
#: Ambang batas rasio jelajah (Target Travel Ratio) untuk memicu indikasi FRONT_RUNNED (%).
DEFAULT_FRONT_RUN_TRAVEL_THRESHOLD_PCT: Decimal = Decimal("60.0")
#: Buffer jarak di depan Proximal Edge untuk Entry 1 Aggressive (kelipatan ATR(14) LTF).
DEFAULT_E1_BUFFER_ATR_MULT: Decimal = Decimal("0.10")

#: Kumpulan status order resmi yang didukung pada mode evaluasi setup.
VALID_ORDER_STATUSES: frozenset[str] = frozenset({"unfilled", "filled", "partial"})


def normalize_order_status(status: str) -> str:
    """Normalisasi input status order menjadi salah satu dari ('unfilled', 'filled', 'partial')."""

    clean = status.lower().strip()
    if clean in ("unfilled", "pending"):
        return "unfilled"
    if clean in ("filled", "triggered"):
        return "filled"
    if clean in ("partial", "partially_filled", "partial_fill"):
        return "partial"
    raise ConfigError(
        f"Invalid order status '{status}'; must be 'unfilled', 'partial', or 'filled'."
    )

#: Relative-volume lookback (candles) for the volume-spike fact (Phase 5, #16).
#: ``relative_volume = last / mean(last N volumes)``.
DEFAULT_VOLUME_MEAN_PERIOD: int = 20
#: A candle's volume is flagged as a spike when
#: ``relative_volume >= volume_spike_mult`` (Phase 5, #16).
DEFAULT_VOLUME_SPIKE_MULT: Decimal = Decimal("1.5")

#: Post-render size warning threshold in UTF-8 bytes (Phase 5, #11). Crossing
#: this emits a non-fatal WARN with the byte and approximate token count.
PROMPT_BYTES_WARN: int = 120_000
#: Rough bytes-per-token divisor used only for the informational token estimate
#: in the prompt-size warning; it never affects the rendered bytes.
PROMPT_BYTES_PER_TOKEN: int = 4

MIN_CANDLES: int = 10
MIN_SWING_LOOKBACK: int = 3

#: Review / candles-only mode defaults & bounds.
DEFAULT_REVIEW_CANDLES: int = 30
DEFAULT_REVIEW_INTERVAL: str = "1h"
MIN_REVIEW_CANDLES: int = 5
MAX_REVIEW_CANDLES: int = 500


def validate_review_candles(count: int) -> int:
    """Validate review candle count (must be between MIN_REVIEW_CANDLES and MAX_REVIEW_CANDLES)."""

    if count < MIN_REVIEW_CANDLES:
        raise ConfigError(
            f"--review-candles must be >= {MIN_REVIEW_CANDLES} (got {count})."
        )
    if count > MAX_REVIEW_CANDLES:
        raise ConfigError(
            f"--review-candles must be <= {MAX_REVIEW_CANDLES} (got {count})."
        )
    return count


#: Setup validator mode defaults & bounds.
DEFAULT_VALIDATE_CANDLES: int = 50
DEFAULT_VALIDATE_INTERVAL: str = "15m"
MIN_VALIDATE_CANDLES: int = 5
MAX_VALIDATE_CANDLES: int = 500


def validate_validate_candles(count: int) -> int:
    """Validate setup validation candle count (must be between MIN_VALIDATE_CANDLES and MAX_VALIDATE_CANDLES)."""

    if count < MIN_VALIDATE_CANDLES:
        raise ConfigError(
            f"--validate-candles must be >= {MIN_VALIDATE_CANDLES} (got {count})."
        )
    if count > MAX_VALIDATE_CANDLES:
        raise ConfigError(
            f"--validate-candles must be <= {MAX_VALIDATE_CANDLES} (got {count})."
        )
    return count

#: Valid values for ``--distance-reference``.
DISTANCE_REFERENCE_NEAREST: str = "nearest"
DISTANCE_REFERENCE_MOST_RECENT: str = "most-recent"
DISTANCE_REFERENCES: tuple[str, ...] = (
    DISTANCE_REFERENCE_NEAREST,
    DISTANCE_REFERENCE_MOST_RECENT,
)

# --------------------------------------------------------------------------
# Formatting primitives (byte-stable, spec §8.1)
# --------------------------------------------------------------------------


#: Highest precision Binance ever expresses (tickSize strings carry 8 dp).
MAX_PRICE_DECIMALS: int = 8


def price_decimals(value: Decimal | float | int | str) -> int:
    """Decimals chosen by magnitude: >=1000 -> 2dp, >=1 -> 4dp, else 8dp."""

    magnitude = abs(Decimal(str(value)))
    if magnitude >= Decimal("1000"):
        return 2
    if magnitude >= Decimal("1"):
        return 4
    return 8


def decimals_from_tick_size(
    tick_size: Decimal | float | int | str | None,
) -> int | None:
    """Derive the number of price decimals from a Binance ``tickSize``.

    ``PRICE_FILTER.tickSize`` arrives as a decimal string such as
    ``0.01000000`` (-> 2), ``0.00000100`` (-> 6) or ``1.00000000`` (-> 0). The
    trailing zeros are ignored by normalizing the value first. Returns ``None``
    when the tick is absent/unparseable or non-positive, so callers fall back to
    the documented magnitude-bucketed :func:`price_decimals` rule.
    """

    if tick_size is None:
        return None
    try:
        tick = Decimal(str(tick_size))
    except (InvalidOperation, ValueError):
        return None
    if not tick.is_finite() or tick <= 0:
        return None
    exponent = tick.normalize().as_tuple().exponent
    if not isinstance(exponent, int) or exponent >= 0:
        return 0
    return min(-exponent, MAX_PRICE_DECIMALS)


def fmt_price(value: Decimal | float | int | str) -> str:
    """Render a price using the magnitude-based decimal rule."""

    dec = Decimal(str(value))
    return f"{dec:.{price_decimals(dec)}f}"


def fmt_atr(value: Decimal | float | int | str) -> str:
    """Render ATR as a volatility scale figure (spec §12 oracle: ``145.00``).

    The frozen rendered example shows ``1850.00`` and ``145.00`` — 2 dp for
    unit-scale values — whereas magnitude-based ``fmt_price`` would render 145
    as ``145.0000``. Sub-unit values keep their magnitude-based precision so
    low-priced pairs do not collapse to ``0.00``.
    """

    dec = Decimal(str(value))
    dp = 2 if abs(dec) >= Decimal("1") else price_decimals(dec)
    return f"{dec:.{dp}f}"


def fmt_distance(current: Decimal, reference: Decimal) -> str:
    """Render signed distance as ``{sign}{pct:.2f}% ({sign}{abs})``.

    The absolute part uses the decimal precision implied by the *reference*
    price magnitude (spec §8.2 example: ``-0.52% (-330.00)`` from a 63450.00
    swing high, even though 330 itself is < 1000).
    """

    abs_val = Decimal(current) - Decimal(reference)
    pct = (abs_val / Decimal(reference)) * Decimal("100")
    sign = "+" if abs_val >= 0 else "-"
    dp = price_decimals(reference)
    return f"{sign}{abs(pct):.2f}% ({sign}{abs(abs_val):.{dp}f})"


@dataclass(frozen=True)
class PriceFormat:
    """Price rendering bound to the symbol's tick size (spec §8.1).

    ``tick_decimals`` is derived from Binance ``PRICE_FILTER.tickSize`` via
    :func:`decimals_from_tick_size`. When it is ``None`` (tick unknown, e.g.
    ``exchangeInfo`` unavailable) formatting falls back to the documented
    magnitude-bucketed :func:`price_decimals` rule. Both paths are fully
    deterministic; for the frozen BTCUSDT sample the tick-derived precision
    (2 dp) equals the magnitude rule for every rendered value, so the artifact
    is byte-identical.
    """

    tick_decimals: int | None = None

    def decimals(self, value: Decimal | float | int | str) -> int:
        """Decimals for ``value``: tick-derived when known, else magnitude."""

        if self.tick_decimals is not None:
            return self.tick_decimals
        return price_decimals(value)

    def fmt(self, value: Decimal | float | int | str) -> str:
        """Render ``value`` at this format's precision."""

        dec = Decimal(str(value))
        return f"{dec:.{self.decimals(dec)}f}"

    def fmt_distance(self, current: Decimal, reference: Decimal) -> str:
        """Render signed distance using this format's precision."""

        abs_val = Decimal(current) - Decimal(reference)
        pct = (abs_val / Decimal(reference)) * Decimal("100")
        sign = "+" if abs_val >= 0 else "-"
        dp = self.decimals(reference)
        return f"{sign}{abs(pct):.2f}% ({sign}{abs(abs_val):.{dp}f})"


def fmt_ratio(value: Decimal | float | int | str) -> str:
    """Render a plain multiplier (e.g. ``0.1``) for prose (byte-stable).

    Uses ``format(Decimal(...), "f")`` so ``Decimal("0.1")`` renders as ``0.1``
    rather than the magnitude-based ``fmt_price`` form ``0.10000000``.
    """

    return format(Decimal(str(value)), "f")


def fmt_volume(value: Decimal | float | int | str) -> str:
    """Render a raw-candle volume deterministically (byte-stable integer).

    Volume is rounded to the nearest integer (ROUND_HALF_UP) to compress
    token output while maintaining byte-stability.
    """

    d = Decimal(str(value))
    return str(d.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def fmt_relative_volume(value: Decimal | float | int | str) -> str:
    """Render a relative-volume ratio (Phase 5, #16) as a plain ``xN.NN``.

    Always 2 dp with a lowercase ``x`` prefix, e.g. ``x1.25``. Uses
    ``format(Decimal, "f")`` so no scientific notation can ever appear and the
    output is byte-stable.
    """

    return "x" + format(Decimal(str(value)).quantize(Decimal("0.01")), "f")


def fmt_atr_pct(atr: Decimal, price: Decimal) -> str:
    """Render ``ATR`` as a percent of ``price`` (Phase 5, #6), 2 dp.

    Result shape is ``2.87% of price``. Callers must guard against a
    non-positive price before calling (division by zero).
    """

    pct = (Decimal(atr) / Decimal(price)) * Decimal("100")
    return f"{abs(pct):.2f}% of price"


def fmt_atr_distance(
    current: Decimal, reference: Decimal, atr: Decimal
) -> str:
    """Render an ATR-normalized distance (Phase 5, #6), 2 dp, e.g. ``x1.25``.

    ``|current - reference| / atr``. Callers must guard ``atr == 0`` before
    calling (division by zero); :func:`build_payload` emits a ``0.00``-safe
    ``x0.00`` in that case instead.
    """

    ratio = (
        abs(Decimal(current) - Decimal(reference)) / Decimal(atr)
    ).quantize(Decimal("0.01"))
    return "x" + format(ratio, "f")


def fmt_htf_date(moment: datetime) -> str:
    """HTF date format: ``%m-%d`` (UTC)."""

    return moment.astimezone(timezone.utc).strftime("%m-%d")


def fmt_ltf_datetime(moment: datetime) -> str:
    """LTF datetime format: ``%m-%d %H:%M`` (UTC)."""

    return moment.astimezone(timezone.utc).strftime("%m-%d %H:%M")


def fmt_status_with_recency(
    status: str, sweep_age_candles: int | None
) -> str:
    """Format token status level dengan umur sweep ``(Nc)`` bila statusnya berupa sweep."""

    if status in ("wick_sweep", "reclaim_sweep") and sweep_age_candles is not None:
        return f"{status}({sweep_age_candles}c)"
    return status


def fmt_generated_at(moment: datetime) -> str:
    """``GENERATED_AT_UTC`` format: ``%Y-%m-%dT%H:%M:%SZ``."""

    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fmt_utc_window_from_ny(
    moment_ny: datetime,
    start_hour_ny: int,
    end_hour_ny: int,
) -> str:
    """Konversi rentang jam NY pada tanggal efektif ``moment_ny`` menjadi rentang ``HH:00-HH:00 UTC``."""

    ny_tz = ZoneInfo(NY_TZ_NAME)
    base_date = moment_ny.date()
    start_ny = datetime.combine(base_date, datetime.min.time(), tzinfo=ny_tz).replace(
        hour=start_hour_ny
    )
    end_day = base_date if end_hour_ny > start_hour_ny else base_date + timedelta(days=1)
    end_ny = datetime.combine(end_day, datetime.min.time(), tzinfo=ny_tz).replace(
        hour=end_hour_ny % 24
    )
    s_utc = start_ny.astimezone(timezone.utc)
    e_utc = end_ny.astimezone(timezone.utc)
    return f"{s_utc:%H:%M}-{e_utc:%H:%M} UTC"


def _to_ny_datetime(moment: datetime) -> datetime:
    """Konversi datetime ke zona waktu New York (DST-aware)."""

    utc_dt = (
        moment.replace(tzinfo=timezone.utc)
        if moment.tzinfo is None
        else moment.astimezone(timezone.utc)
    )
    return utc_dt.astimezone(ZoneInfo(NY_TZ_NAME))


def qt_silver_bullet_tag(moment: datetime) -> str | None:
    """Kembalikan tag jendela ICT Silver Bullet (``SB-LDN``, ``SB-AM``, ``SB-PM``) berbasis waktu NY."""

    return _silver_bullet_tag_from_ny(_to_ny_datetime(moment))


#: Tabel jendela Killzone (jam mulai NY inklusif, jam akhir NY eksklusif, tag) untuk penandaan FVG intraday.
KILLZONE_TAG_WINDOWS: tuple[tuple[int, int, str], ...] = (
    (2, 5, "KZ-LDN"),
    (7, 10, "KZ-NYO"),
    (10, 12, "KZ-LC"),
)


def _killzone_tag_from_ny(ny_dt: datetime) -> str | None:
    """Cari tag Killzone dari jam NY ``ny_dt`` menurut ``KILLZONE_TAG_WINDOWS``."""

    for start_h, end_h, tag in KILLZONE_TAG_WINDOWS:
        if start_h <= ny_dt.hour < end_h:
            return tag
    return None


def _silver_bullet_tag_from_ny(ny_dt: datetime) -> str | None:
    """Cari tag Silver Bullet dari jam NY ``ny_dt`` (``SB-LDN`` 03, ``SB-AM`` 10, ``SB-PM`` 14)."""

    return {3: "SB-LDN", 10: "SB-AM", 14: "SB-PM"}.get(ny_dt.hour)


def qt_killzone_tag(moment: datetime) -> str | None:
    """Kembalikan tag Killzone ICT aktif (``KZ-LDN``, ``KZ-NYO``, ``KZ-LC``) berbasis waktu NY DST-aware."""

    return _killzone_tag_from_ny(_to_ny_datetime(moment))


def format_fvg_session_tags(moment: datetime) -> str:
    """Rakit gabungan tag Killzone dan Silver Bullet untuk FVG intraday (kosong bila di luar sesi aktif)."""

    ny_dt = _to_ny_datetime(moment)
    tags = [t for t in (_killzone_tag_from_ny(ny_dt), _silver_bullet_tag_from_ny(ny_dt)) if t]
    return "".join(f"[{tag}]" for tag in tags)


def fmt_session_killzone(moment: datetime) -> str:
    """Petakan waktu ``moment`` secara DST-aware (America/New_York) ke jendela Killzone ICT."""

    ny_dt = _to_ny_datetime(moment)
    ny_abbr = ny_dt.tzname() or "EST"
    h = ny_dt.hour

    if h >= 18:
        utc_win = _fmt_utc_window_from_ny(ny_dt, 18, 0)
        return f"Asia Session (18:00-00:00 {ny_abbr} / {utc_win})"
    if h < 2:
        utc_win = _fmt_utc_window_from_ny(ny_dt, 0, 2)
        return f"Asia-London Transition (00:00-02:00 {ny_abbr} / {utc_win})"
    if h < 5:
        utc_win = _fmt_utc_window_from_ny(ny_dt, 2, 5)
        return f"London Open Killzone (02:00-05:00 {ny_abbr} / {utc_win})"
    if h < 7:
        utc_win = _fmt_utc_window_from_ny(ny_dt, 5, 7)
        return f"London Lunch / Pre-NY (05:00-07:00 {ny_abbr} / {utc_win})"
    if h < 10:
        utc_win = _fmt_utc_window_from_ny(ny_dt, 7, 10)
        return f"New York Open Killzone (07:00-10:00 {ny_abbr} / {utc_win})"
    if h < 12:
        utc_win = _fmt_utc_window_from_ny(ny_dt, 10, 12)
        return f"NY AM Late / London Close (10:00-12:00 {ny_abbr} / {utc_win})"
    utc_win = _fmt_utc_window_from_ny(ny_dt, 12, 18)
    return f"NY Afternoon / Off-Session (12:00-18:00 {ny_abbr} / {utc_win})"



def fmt_output_stamp(moment: datetime) -> str:
    """Output filename stamp: ``%Y%m%dT%H%M%SZ``."""

    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def fmt_output_stamp_hyphen(moment: datetime) -> str:
    """UTC filename stamp: ``YYYY-MM-DD-HH-MM-SS-UTC`` (filesystem-safe).

    Colons (illegal on Windows) and the ISO ``Z`` suffix are replaced by
    hyphens and a literal ``UTC`` token, so the stem is safe on both Windows and
    POSIX. The instant is always normalized to UTC before formatting.
    """

    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d-%H-%M-%S-UTC")


# --------------------------------------------------------------------------
# Configuration dataclass
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    """Fully validated, immutable run configuration."""

    symbol: str
    htf_candles: int = DEFAULT_HTF_CANDLES
    mtf_candles: int = DEFAULT_MTF_CANDLES
    ltf_candles: int = DEFAULT_LTF_CANDLES
    swing_lookback: int = DEFAULT_SWING_LOOKBACK

    full_candles: bool = False
    htf_render_candles: int = DEFAULT_HTF_RENDER_CANDLES
    mtf_render_candles: int = DEFAULT_MTF_RENDER_CANDLES
    ltf_render_candles: int = DEFAULT_LTF_RENDER_CANDLES

    distance_reference: str = DISTANCE_REFERENCE_NEAREST
    include_atr: bool = True

    htf_interval: str = HTF_INTERVAL
    mtf_interval: str = MTF_INTERVAL
    ltf_interval: str = LTF_INTERVAL
    preset: str | None = None
    swing_merge_atr_mult: Decimal = DEFAULT_SWING_MERGE_ATR_MULT
    atr_period: int = DEFAULT_ATR_PERIOD
    structure_min_swings: int = DEFAULT_STRUCTURE_MIN_SWINGS
    structure_last_swings: int = DEFAULT_STRUCTURE_LAST_SWINGS
    swings_table_rows: int = DEFAULT_SWINGS_TABLE_ROWS
    equal_levels_atr_mult: Decimal = DEFAULT_EQUAL_LEVELS_ATR_MULT
    fvg_atr_mult: Decimal = DEFAULT_FVG_ATR_MULT
    fvg_table_rows: int = DEFAULT_FVG_TABLE_ROWS
    ob_table_rows: int = DEFAULT_OB_TABLE_ROWS
    max_poi_atr_mult: Decimal = DEFAULT_MAX_POI_ATR_MULT
    range_window_swings: int = DEFAULT_RANGE_WINDOW_SWINGS
    range_touch_atr_mult: Decimal = DEFAULT_RANGE_TOUCH_ATR_MULT
    range_min_touches: int = DEFAULT_RANGE_MIN_TOUCHES
    range_min_width_atr_mult: Decimal = DEFAULT_RANGE_MIN_WIDTH_ATR_MULT
    range_extreme_pct: Decimal = DEFAULT_RANGE_EXTREME_PCT
    range_exhaustion_touches: int = DEFAULT_RANGE_EXHAUSTION_TOUCHES
    volatility_baseline_period: int = DEFAULT_VOLATILITY_BASELINE_PERIOD
    volatility_compressed_mult: Decimal = DEFAULT_VOLATILITY_COMPRESSED_MULT
    volatility_expanding_mult: Decimal = DEFAULT_VOLATILITY_EXPANDING_MULT
    context_buffer: int = DEFAULT_CONTEXT_BUFFER
    fetch_limit_max: int = FETCH_LIMIT_MAX
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT
    retry_max: int = DEFAULT_RETRY_MAX
    retry_backoff_base: float = DEFAULT_RETRY_BACKOFF_BASE
    retry_backoff_factor: float = DEFAULT_RETRY_BACKOFF_FACTOR
    output_dir: str = DEFAULT_OUTPUT_DIR
    delisted_zero_volume_streak: int = DEFAULT_DELISTED_ZERO_VOLUME_STREAK

    #: Relative-volume window / spike threshold (Phase 5, #16).
    volume_mean_period: int = DEFAULT_VOLUME_MEAN_PERIOD
    volume_spike_mult: Decimal = DEFAULT_VOLUME_SPIKE_MULT

    #: Post-render size warning threshold in bytes; ``None`` disables it
    #: (Phase 5, #11).
    prompt_bytes_warn: int | None = PROMPT_BYTES_WARN
    #: Optional hard post-render size limit in bytes; raising against it is a
    #: `ConfigError` (Phase 5, #11). ``None`` disables the hard limit.
    max_prompt_bytes: int | None = None

    base_urls: tuple[str, ...] = field(default=DEFAULT_BASE_URLS)
    #: Tick-size-derived price formatter. Starts as the magnitude fallback and
    #: is re-bound by ``cli`` (via ``dataclasses.replace``) once ``exchangeInfo``
    #: has been parsed.
    price_format: PriceFormat = field(default_factory=PriceFormat)

    #: Data provider slug (:data:`PROVIDER_BINANCE` default). The analysis
    #: pipeline is provider-agnostic; only the data source selected in ``cli``
    #: changes. Kept on the config so the banner/warnings can name the source.
    provider: str = PROVIDER_BINANCE
    #: False for providers whose candles carry no meaningful volume (OANDA's FX
    #: feeds report zero volume). It suppresses BOTH the fabricated relative
    #: volume and the delisted/zero-volume heuristic, which would otherwise fire
    #: on every such run (spec §9 warning matrix).
    volume_available: bool = True

    @property
    def provider_label(self) -> str:
        """Human-readable provider name (e.g. ``Twelve Data``)."""

        return provider_label(self.provider)

    @property
    def htf_fetch_limit(self) -> int:
        """Candles to request for HTF (table size + context buffer, capped)."""

        return min(self.htf_candles + self.context_buffer, self.fetch_limit_max)

    @property
    def mtf_fetch_limit(self) -> int:
        """Candles to request for MTF (table size + context buffer, capped)."""

        return min(self.mtf_candles + self.context_buffer, self.fetch_limit_max)

    @property
    def ltf_fetch_limit(self) -> int:
        """Candles to request for LTF (table size + context buffer, capped)."""

        return min(self.ltf_candles + self.context_buffer, self.fetch_limit_max)

    @property
    def htf_interval_label(self) -> str:
        """Prompt label for :attr:`htf_interval` (e.g. ``1d`` -> ``Daily``)."""

        return interval_label(self.htf_interval)

    @property
    def mtf_interval_label(self) -> str:
        """Prompt label for :attr:`mtf_interval` (e.g. ``4h`` -> ``4H``)."""

        return interval_label(self.mtf_interval)

    @property
    def ltf_interval_label(self) -> str:
        """Prompt label for :attr:`ltf_interval` (e.g. ``1h`` -> ``1H``)."""

        return interval_label(self.ltf_interval)


_UNSET: object = object()


def build_config(
    symbol: str,
    *,
    preset: str | None = None,
    htf_candles: int = DEFAULT_HTF_CANDLES,
    mtf_candles: int = DEFAULT_MTF_CANDLES,
    ltf_candles: int = DEFAULT_LTF_CANDLES,
    full_candles: bool = False,
    htf_render_candles: int = DEFAULT_HTF_RENDER_CANDLES,
    mtf_render_candles: int = DEFAULT_MTF_RENDER_CANDLES,
    ltf_render_candles: int = DEFAULT_LTF_RENDER_CANDLES,
    swing_lookback: int = DEFAULT_SWING_LOOKBACK,
    distance_reference: str = DISTANCE_REFERENCE_NEAREST,
    include_atr: bool = True,
    htf_interval: str | object = _UNSET,
    mtf_interval: str | object = _UNSET,
    ltf_interval: str | object = _UNSET,
    fvg_table_rows: int = DEFAULT_FVG_TABLE_ROWS,
    ob_table_rows: int = DEFAULT_OB_TABLE_ROWS,
    output_dir: str = DEFAULT_OUTPUT_DIR,
    volume_mean_period: int = DEFAULT_VOLUME_MEAN_PERIOD,
    volume_spike_mult: Decimal = DEFAULT_VOLUME_SPIKE_MULT,
    prompt_bytes_warn: int | None = PROMPT_BYTES_WARN,
    max_prompt_bytes: int | None = None,
    base_urls: Sequence[str] | None = None,
    price_format: PriceFormat | None = None,
    provider: str = PROVIDER_BINANCE,
    volume_available: bool | None = None,
) -> Config:
    """Validate raw CLI arguments and build an immutable :class:`Config`.

    Raises :class:`~smc_prompt.errors.ConfigError` on any invalid input
    (spec §9.3, exit code 2).
    """

    raw_symbol = (symbol or "").strip()
    # Simbol MT5 bisa mengandung suffix huruf kecil yang case-sensitive (mis. EURUSDm).
    normalized_symbol = raw_symbol if provider == PROVIDER_MT5 else raw_symbol.upper()
    if not normalized_symbol:
        raise ConfigError("SYMBOL is required. Example: smc-prompt BTCUSDT.")

    resolved_preset: str | None = None
    if preset is not None:
        p_htf, p_mtf, p_ltf = resolve_preset(preset)  # type: ignore[misc]
        resolved_preset = preset.strip().lower()
        resolved_htf = p_htf if htf_interval is _UNSET else str(htf_interval)
        resolved_mtf = p_mtf if mtf_interval is _UNSET else str(mtf_interval)
        resolved_ltf = p_ltf if ltf_interval is _UNSET else str(ltf_interval)
    else:
        resolved_htf = HTF_INTERVAL if htf_interval is _UNSET else str(htf_interval)
        resolved_mtf = MTF_INTERVAL if mtf_interval is _UNSET else str(mtf_interval)
        resolved_ltf = LTF_INTERVAL if ltf_interval is _UNSET else str(ltf_interval)

    if not isinstance(swing_lookback, int) or swing_lookback < MIN_SWING_LOOKBACK:
        raise ConfigError("--swing-lookback must be an odd integer >= 3.")
    if swing_lookback % 2 == 0:
        raise ConfigError("--swing-lookback must be an odd integer >= 3.")

    if not isinstance(htf_candles, int) or htf_candles < MIN_CANDLES:
        raise ConfigError("--htf-candles must be an integer >= 10.")
    if not isinstance(mtf_candles, int) or mtf_candles < MIN_CANDLES:
        raise ConfigError("--mtf-candles must be an integer >= 10.")
    if not isinstance(ltf_candles, int) or ltf_candles < MIN_CANDLES:
        raise ConfigError("--ltf-candles must be an integer >= 10.")

    if distance_reference not in DISTANCE_REFERENCES:
        raise ConfigError(
            "--distance-reference must be one of: "
            + ", ".join(DISTANCE_REFERENCES)
            + "."
        )

    validate_interval(resolved_htf, flag="--htf-interval")
    validate_interval(resolved_mtf, flag="--mtf-interval")
    validate_interval(resolved_ltf, flag="--ltf-interval")

    # The three tiers must map to three DISTINCT series. Enforcing this in
    # ``build_config`` (not only in ``LocalCsvSource``) makes the rule
    # mode-independent: identical tiers are meaningless on both the network
    # and offline paths and would otherwise emit duplicate blocks.
    if len({resolved_htf, resolved_mtf, resolved_ltf}) != 3:
        raise ConfigError(
            "--htf-interval, --mtf-interval and --ltf-interval must be three "
            "DISTINCT intervals so each tier maps to its own series "
            f"(got htf={resolved_htf}, mtf={resolved_mtf}, ltf={resolved_ltf})."
        )

    if not isinstance(volume_mean_period, int) or volume_mean_period < 1:
        raise ConfigError("volume_mean_period must be an integer >= 1.")
    if Decimal(str(volume_spike_mult)) <= 0:
        raise ConfigError("volume_spike_mult must be positive.")

    if prompt_bytes_warn is not None:
        if not isinstance(prompt_bytes_warn, int) or prompt_bytes_warn < 1:
            raise ConfigError("prompt_bytes_warn must be a positive integer.")
    if max_prompt_bytes is not None:
        if not isinstance(max_prompt_bytes, int) or max_prompt_bytes < 1:
            raise ConfigError("--max-prompt-bytes must be an integer >= 1.")

    if provider not in PROVIDERS:
        raise ConfigError(
            "--provider must be one of: " + ", ".join(PROVIDERS) + "."
        )

    hosts = tuple(base_urls) if base_urls else DEFAULT_BASE_URLS
    hosts = tuple(host.rstrip("/") for host in hosts if host and host.strip())
    if not hosts:
        raise ConfigError("At least one Binance base URL must be provided.")

    # Twelve Data and OANDA report no usable volume on their FX/metal feeds, so
    # the derived volume facts (and the zero-volume delisted heuristic) are
    # disabled unless the caller explicitly overrides it. MT5 tetap menampilkan
    # volume (real_volume jika tersedia, atau tick_volume broker sebagai konteks).
    resolved_volume_available = (
        provider in (*CRYPTO_FAILOVER_CHAIN, PROVIDER_MT5)
        if volume_available is None
        else bool(volume_available)
    )

    return Config(
        symbol=normalized_symbol,
        htf_candles=htf_candles,
        mtf_candles=mtf_candles,
        ltf_candles=ltf_candles,
        full_candles=full_candles,
        htf_render_candles=htf_render_candles,
        mtf_render_candles=mtf_render_candles,
        ltf_render_candles=ltf_render_candles,
        swing_lookback=swing_lookback,
        distance_reference=distance_reference,
        include_atr=include_atr,
        htf_interval=resolved_htf,
        mtf_interval=resolved_mtf,
        ltf_interval=resolved_ltf,
        preset=resolved_preset,
        swings_table_rows=DEFAULT_SWINGS_TABLE_ROWS,
        fvg_table_rows=fvg_table_rows,
        ob_table_rows=ob_table_rows,
        output_dir=output_dir,
        volume_mean_period=volume_mean_period,
        volume_spike_mult=Decimal(str(volume_spike_mult)),
        prompt_bytes_warn=prompt_bytes_warn,
        max_prompt_bytes=max_prompt_bytes,
        base_urls=hosts,
        price_format=price_format or PriceFormat(),
        provider=provider,
        volume_available=resolved_volume_available,
    )
