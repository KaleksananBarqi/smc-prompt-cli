"""Immutable defaults, configuration dataclass and byte-stable formatting rules.

Values come from ``docs/DESIGN_SPEC.md`` §11 (defaults) and §8.1 (formatting
primitives). This module is a leaf: it must not import any other smc_prompt
module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal, Sequence

from .errors import ConfigError
from .formatting import (
    MAX_PRICE_DECIMALS,
    PriceFormat,
    decimals_from_tick_size,
    fmt_atr,
    fmt_atr_distance,
    fmt_atr_pct,
    fmt_distance,
    fmt_generated_at,
    fmt_htf_date,
    fmt_ltf_datetime,
    fmt_output_stamp,
    fmt_output_stamp_hyphen,
    fmt_price,
    fmt_ratio,
    fmt_relative_volume,
    fmt_status_with_recency,
    fmt_volume,
    price_decimals,
)
from .providers_catalog import (
    BITUNIX_CFD_HOST,
    BITUNIX_CFD_INTERVAL_MAP,
    BITUNIX_HOST,
    BITUNIX_INTERVAL_MAP,
    CRYPTO_FAILOVER_CHAIN,
    DEFAULT_BASE_URLS,
    DEFAULT_MT5_TIMEOUT_SECONDS,
    EXCHANGE_INFO_PATH,
    FALLBACK_TICK_DECIMALS,
    GATE_HOST,
    GATE_INTERVAL_MAP,
    KLINES_PATH,
    MEXC_HOST,
    MEXC_INTERVAL_MAP,
    MT5_INTERVAL_MAP,
    OANDA_ENV_LIVE,
    OANDA_ENV_PRACTICE,
    OANDA_ENVS,
    OANDA_HOSTS,
    OANDA_INTERVAL_MAP,
    PROVIDER_BINANCE,
    PROVIDER_BITUNIX,
    PROVIDER_BITUNIX_CFD,
    PROVIDER_GATE,
    PROVIDER_LABELS,
    PROVIDER_MEXC,
    PROVIDER_MT5,
    PROVIDER_OANDA,
    PROVIDER_SYMBOLS,
    PROVIDER_TWELVEDATA,
    PROVIDERS,
    TICKER_PRICE_PATH,
    TIME_PATH,
    TWELVEDATA_HOST,
    TWELVEDATA_INTERVAL_MAP,
    default_mt5_files_dir,
    provider_interval,
    provider_label,
    provider_symbol,
)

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


# --------------------------------------------------------------------------
# Numeric defaults
# --------------------------------------------------------------------------

DEFAULT_HTF_CANDLES: int = 90
DEFAULT_MTF_CANDLES: int = 186
DEFAULT_LTF_CANDLES: int = 192
DEFAULT_HTF_RENDER_CANDLES: int = 20
DEFAULT_MTF_RENDER_CANDLES: int = 30
DEFAULT_LTF_RENDER_CANDLES: int = 40

#: Mode rendering prompt untuk optimasi token.
PROMPT_MODE_FULL: str = "full"
PROMPT_MODE_COMPACT: str = "compact"
PROMPT_MODE_PAYLOAD_ONLY: str = "payload-only"
PROMPT_MODES: tuple[str, ...] = (
    PROMPT_MODE_FULL,
    PROMPT_MODE_COMPACT,
    PROMPT_MODE_PAYLOAD_ONLY,
)
#: Variabel environment opsional untuk menetapkan default --prompt-mode.
ENV_PROMPT_MODE: str = "SMC_PROMPT_MODE"
#: Versi protokol sinkronisasi antara payload-only dan template SKILL.md.
SKILL_PROTOCOL_VERSION: str = "smc-analyst/v2"

#: Jendela render CSV ringkas (Smart Tiered Candle Windowing) khusus mode compact/payload-only.
COMPACT_HTF_RENDER_CANDLES: int = 8
COMPACT_MTF_RENDER_CANDLES: int = 12
COMPACT_LTF_RENDER_CANDLES: int = 20
COMPACT_VALIDATE_CANDLES: int = 25

# --------------------------------------------------------------------------
# Konstanta Mode Market Outlook (--outlook / --otl)
# --------------------------------------------------------------------------

#: Versi protokol sinkronisasi antara payload Outlook dan skill smc-outlook.
OUTLOOK_PROTOCOL_VERSION: str = "smc-outlook/v1"
OUTLOOK_HORIZON_DAILY: str = "daily"
OUTLOOK_HORIZON_WEEKLY: str = "weekly"
OUTLOOK_HORIZONS: tuple[str, ...] = (
    OUTLOOK_HORIZON_DAILY,
    OUTLOOK_HORIZON_WEEKLY,
)
#: Pemetaan horizon Outlook ke pasangan interval 2-tier (HTF, MTF) tanpa LTF.
OUTLOOK_HORIZON_INTERVALS: dict[str, tuple[str, str]] = {
    OUTLOOK_HORIZON_DAILY: ("1d", "1h"),
    OUTLOOK_HORIZON_WEEKLY: ("1w", "1d"),
}
#: Jendela render CSV ramping khusus Outlook (fetch window kalkulasi tetap penuh).
OUTLOOK_HTF_RENDER_CANDLES: int = 6
OUTLOOK_MTF_RENDER_CANDLES: int = 10
OUTLOOK_MAX_SYMBOLS: int = 5


@dataclass(frozen=True)
class OutlookBasketDef:
    """Definisi statis satu asset-class basket bawaan untuk mode Market Outlook."""

    label: str
    symbols: tuple[str, ...]
    asset_class: str
    default_provider: str


#: 4 asset-class basket bawaan beserta auto-provider bebas API key.
OUTLOOK_ASSET_BASKETS: dict[str, OutlookBasketDef] = {
    "crypto": OutlookBasketDef(
        label="CRYPTO",
        symbols=("BTCUSDT", "ETHUSDT", "SOLUSDT"),
        asset_class="CRYPTO_PERP",
        default_provider=PROVIDER_BINANCE,
    ),
    "fx": OutlookBasketDef(
        label="FX",
        symbols=("EURUSD", "GBPUSD", "USDCHF"),
        asset_class="FX",
        default_provider=PROVIDER_BITUNIX_CFD,
    ),
    "metals": OutlookBasketDef(
        label="METALS",
        symbols=("XAUUSD", "XAGUSD"),
        asset_class="METALS",
        default_provider=PROVIDER_BITUNIX_CFD,
    ),
    "indices": OutlookBasketDef(
        label="INDICES",
        symbols=("NAS100", "US500", "US30"),
        asset_class="INDICES",
        default_provider=PROVIDER_BITUNIX_CFD,
    ),
}


@dataclass(frozen=True)
class OutlookTargetSpec:
    """Hasil resolusi target Market Outlook (basket, simbol tunggal, atau daftar kustom)."""

    label: str
    symbols: tuple[str, ...]
    asset_class: str
    resolved_provider: str
    flowstate_mcp_hint: str
    is_basket: bool = False


_OUTLOOK_METAL_PREFIXES: tuple[str, ...] = ("XAU", "XAG", "GOLD", "SILVER")
_OUTLOOK_INDEX_PREFIXES: tuple[str, ...] = (
    "NAS100",
    "US100",
    "US500",
    "SPX500",
    "US30",
    "DJ30",
    "USTEC",
    "GER40",
    "DAX",
)
_OUTLOOK_CRYPTO_QUOTES: tuple[str, ...] = ("USDT", "USDC", "BUSD")


def validate_outlook_horizon(horizon: str | None) -> str:
    """Validasi dan normalisasi nilai ``--horizon`` (``daily`` atau ``weekly``)."""

    if horizon is None or not str(horizon).strip():
        return OUTLOOK_HORIZON_DAILY
    clean = str(horizon).strip().lower()
    if clean not in OUTLOOK_HORIZONS:
        allowed = ", ".join(OUTLOOK_HORIZONS)
        raise ConfigError(
            f"--horizon must be one of: {allowed} (got '{horizon}')."
        )
    return clean


def _infer_outlook_asset_class(
    symbol: str,
    explicit_provider: str | None,
) -> tuple[str, str]:
    """Tebak ``(asset_class, default_provider)`` untuk simbol non-basket."""

    upper = symbol.upper()
    if upper.startswith(_OUTLOOK_METAL_PREFIXES):
        return "METALS", PROVIDER_BITUNIX_CFD
    if upper.startswith(_OUTLOOK_INDEX_PREFIXES):
        return "INDICES", PROVIDER_BITUNIX_CFD
    if upper.endswith(_OUTLOOK_CRYPTO_QUOTES) or (
        explicit_provider is not None and explicit_provider in CRYPTO_FAILOVER_CHAIN
    ):
        return "CRYPTO_PERP", PROVIDER_BINANCE
    return "FX", PROVIDER_BITUNIX_CFD


def resolve_outlook_target(
    raw_target: str,
    explicit_provider: str | None = None,
) -> OutlookTargetSpec:
    """Resolusi target posisional mode Outlook ke :class:`OutlookTargetSpec`."""

    cleaned = (raw_target or "").strip()
    if not cleaned:
        baskets = ", ".join(OUTLOOK_ASSET_BASKETS.keys())
        raise ConfigError(
            f"Target Market Outlook wajib diisi (basket: {baskets}, simbol tunggal, atau daftar dipisah koma)."
        )

    if explicit_provider is not None and explicit_provider not in PROVIDERS:
        raise ConfigError(
            "--provider must be one of: " + ", ".join(PROVIDERS) + "."
        )

    basket_key = cleaned.lower()
    if basket_key in OUTLOOK_ASSET_BASKETS:
        basket = OUTLOOK_ASSET_BASKETS[basket_key]
        resolved_provider = explicit_provider or basket.default_provider
        mcp_hint = (
            "OPTIONAL"
            if (
                basket.asset_class == "CRYPTO_PERP"
                or resolved_provider in CRYPTO_FAILOVER_CHAIN
            )
            else "NONE"
        )
        return OutlookTargetSpec(
            label=basket.label,
            symbols=basket.symbols,
            asset_class=basket.asset_class,
            resolved_provider=resolved_provider,
            flowstate_mcp_hint=mcp_hint,
            is_basket=True,
        )

    # Pisahkan daftar simbol kustom dipisah koma dan deduplikasi sambil menjaga urutan.
    preserve_case = explicit_provider == PROVIDER_MT5
    seen: set[str] = set()
    symbols: list[str] = []
    for part in cleaned.split(","):
        token = part.strip()
        if not token:
            continue
        norm = token if preserve_case else token.upper()
        dedup_key = norm.upper()
        if dedup_key not in seen:
            seen.add(dedup_key)
            symbols.append(norm)

    if not symbols:
        raise ConfigError(
            "Target Market Outlook tidak mengandung simbol yang valid."
        )
    if len(symbols) > OUTLOOK_MAX_SYMBOLS:
        raise ConfigError(
            f"Mode Market Outlook maksimal mendukung {OUTLOOK_MAX_SYMBOLS} simbol per eksekusi "
            f"(diterima {len(symbols)}: {', '.join(symbols)})."
        )

    asset_class, inferred_provider = _infer_outlook_asset_class(
        symbols[0], explicit_provider
    )
    resolved_provider = explicit_provider or inferred_provider
    mcp_hint = (
        "OPTIONAL"
        if (
            asset_class == "CRYPTO_PERP"
            or resolved_provider in CRYPTO_FAILOVER_CHAIN
        )
        else "NONE"
    )
    label = symbols[0].upper() if len(symbols) == 1 else "CUSTOM"
    return OutlookTargetSpec(
        label=label,
        symbols=tuple(symbols),
        asset_class=asset_class,
        resolved_provider=resolved_provider,
        flowstate_mcp_hint=mcp_hint,
        is_basket=False,
    )


def normalize_prompt_mode(mode: str | None) -> str:
    """Normalisasi nilai ``prompt_mode`` ke salah satu dari ``PROMPT_MODES``."""

    if mode is None or not str(mode).strip():
        return PROMPT_MODE_FULL
    clean = str(mode).strip().lower()
    if clean not in PROMPT_MODES:
        allowed = ", ".join(PROMPT_MODES)
        raise ConfigError(
            f"--prompt-mode must be one of: {allowed} (got '{mode}')."
        )
    return clean


def is_compact_prompt_mode(mode: str | None) -> bool:
    """Kembalikan ``True`` jika mode memakai format ringkas (``compact`` / ``payload-only``)."""

    return normalize_prompt_mode(mode) in (
        PROMPT_MODE_COMPACT,
        PROMPT_MODE_PAYLOAD_ONLY,
    )


def cost_model_label(is_fx_cfd: bool) -> str:
    """Kembalikan label profil biaya eksekusi untuk header protokol & template."""

    return "FX_CFD" if is_fx_cfd else "CRYPTO_PERP"


def resolve_flowstate_mcp_hint(
    cost_model: str,
    provider_name: str = "",
    *,
    is_offline: bool = False,
) -> Literal["OPTIONAL", "NONE"]:
    """Tentukan penanda ``FlowState-MCP`` (``OPTIONAL`` atau ``NONE``).

    Mengembalikan ``OPTIONAL`` hanya untuk kripto perpetual live
    (``cost_model == "CRYPTO_PERP"``, bukan mode offline CSV, dan bukan
    provider/label offline CSV). Selainnya mengembalikan ``NONE``.
    """

    if is_offline:
        return "NONE"
    norm_cost = (cost_model or "").strip().upper()
    norm_provider = (provider_name or "").strip().lower()
    if norm_cost != "CRYPTO_PERP":
        return "NONE"
    if norm_provider in ("offline-csv", "offline_csv", "offline csv", "offline", "csv"):
        return "NONE"
    return "OPTIONAL"


def format_flowstate_mcp_note_line(
    pair: str,
    *,
    flowstate_mcp_hint: str,
    has_smt_context: bool,
) -> str:
    """Bangun satu baris instruksi ``FlowState-MCP (OPTIONAL)`` untuk template."""

    if flowstate_mcp_hint != "OPTIONAL":
        return ""
    corr_suffix = "" if has_smt_context else " (plus `correlation` karena tanpa SMT manual)"
    return (
        f"> **FlowState-MCP (OPTIONAL):** Jika MCP tersedia, panggil `coin` dan `hyperliquid` "
        f"untuk {pair}{corr_suffix} sebagai `[FAKTA-MCP]` (*Confluence Modifier*, cek "
        f"*SL Magnet Risk*, *order flow* `taker_delta`, & `volume_zscore`). "
        f"Jika tidak tersedia, lanjutkan 100% dari payload."
    )


def estimate_prompt_size(text: str) -> tuple[int, int]:
    """Hitung ukuran byte UTF-8 dan estimasi kasar jumlah token dari teks prompt."""

    size_bytes = len(text.encode("utf-8"))
    approx_tokens = max(1, size_bytes // PROMPT_BYTES_PER_TOKEN) if size_bytes else 0
    return size_bytes, approx_tokens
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
    prompt_mode: str = PROMPT_MODE_FULL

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
#: Sentinel publik untuk menandai argumen interval CLI yang belum diisi eksplisit.
UNSET: object = _UNSET


def build_config(
    symbol: str,
    *,
    preset: str | None = None,
    htf_candles: int = DEFAULT_HTF_CANDLES,
    mtf_candles: int = DEFAULT_MTF_CANDLES,
    ltf_candles: int = DEFAULT_LTF_CANDLES,
    full_candles: bool = False,
    htf_render_candles: int | object = _UNSET,
    mtf_render_candles: int | object = _UNSET,
    ltf_render_candles: int | object = _UNSET,
    prompt_mode: str = PROMPT_MODE_FULL,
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

    resolved_prompt_mode = normalize_prompt_mode(prompt_mode)
    use_compact_window = (
        is_compact_prompt_mode(resolved_prompt_mode) and not full_candles
    )
    resolved_htf_render = (
        (COMPACT_HTF_RENDER_CANDLES if use_compact_window else DEFAULT_HTF_RENDER_CANDLES)
        if htf_render_candles is _UNSET
        else int(htf_render_candles)
    )
    resolved_mtf_render = (
        (COMPACT_MTF_RENDER_CANDLES if use_compact_window else DEFAULT_MTF_RENDER_CANDLES)
        if mtf_render_candles is _UNSET
        else int(mtf_render_candles)
    )
    resolved_ltf_render = (
        (COMPACT_LTF_RENDER_CANDLES if use_compact_window else DEFAULT_LTF_RENDER_CANDLES)
        if ltf_render_candles is _UNSET
        else int(ltf_render_candles)
    )

    return Config(
        symbol=normalized_symbol,
        htf_candles=htf_candles,
        mtf_candles=mtf_candles,
        ltf_candles=ltf_candles,
        full_candles=full_candles,
        htf_render_candles=resolved_htf_render,
        mtf_render_candles=resolved_mtf_render,
        ltf_render_candles=resolved_ltf_render,
        prompt_mode=resolved_prompt_mode,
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
