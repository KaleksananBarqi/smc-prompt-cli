"""Katalog provider data pasar: URL host, pemetaan simbol, dan pemetaan interval."""

from __future__ import annotations

from pathlib import Path

from .errors import ConfigError

KLINES_PATH: str = "/fapi/v1/klines"
TICKER_PRICE_PATH: str = "/fapi/v1/ticker/price"
EXCHANGE_INFO_PATH: str = "/fapi/v1/exchangeInfo"
TIME_PATH: str = "/fapi/v1/time"

DEFAULT_BASE_URLS: tuple[str, ...] = (
    "https://fapi.binance.com",
)

PROVIDER_BINANCE: str = "binance"
PROVIDER_BITUNIX: str = "bitunix"
PROVIDER_BITUNIX_CFD: str = "bitunix-cfd"
PROVIDER_MEXC: str = "mexc"
PROVIDER_GATE: str = "gate"
PROVIDER_TWELVEDATA: str = "twelvedata"
PROVIDER_OANDA: str = "oanda"
PROVIDER_MT5: str = "mt5"
PROVIDERS: tuple[str, ...] = (
    PROVIDER_BINANCE,
    PROVIDER_BITUNIX,
    PROVIDER_BITUNIX_CFD,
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

#: Nama tampilan provider untuk pesan terminal dan header prompt.
PROVIDER_LABELS: dict[str, str] = {
    PROVIDER_BINANCE: "Binance",
    PROVIDER_BITUNIX: "Bitunix",
    PROVIDER_BITUNIX_CFD: "Bitunix CFD (TradFi)",
    PROVIDER_MEXC: "MEXC",
    PROVIDER_GATE: "Gate.io",
    PROVIDER_TWELVEDATA: "Twelve Data",
    PROVIDER_OANDA: "OANDA",
    PROVIDER_MT5: "MetaTrader 5 (Local)",
}

BITUNIX_CFD_INTERVAL_MAP: dict[str, str] = {
    "1m": "1min",
    "3m": "3min",
    "5m": "5min",
    "15m": "15min",
    "30m": "30min",
    "1h": "60min",
    "2h": "2h",
    "4h": "4h",
    "6h": "6h",
    "8h": "8h",
    "12h": "12h",
    "1d": "1day",
    "1w": "1week",
    "1M": "1month",
}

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


BITUNIX_HOST: str = "https://fapi.bitunix.com"
BITUNIX_CFD_HOST: str = "https://api.bitunix.com"
MEXC_HOST: str = "https://api.mexc.com"
GATE_HOST: str = "https://api.gateio.ws"

OANDA_ENV_PRACTICE: str = "practice"
OANDA_ENV_LIVE: str = "live"
OANDA_ENVS: tuple[str, ...] = (OANDA_ENV_PRACTICE, OANDA_ENV_LIVE)
OANDA_HOSTS: dict[str, str] = {
    OANDA_ENV_PRACTICE: "https://api-fxpractice.oanda.com",
    OANDA_ENV_LIVE: "https://api-fxtrade.oanda.com",
}

TWELVEDATA_HOST: str = "https://api.twelvedata.com"

PROVIDER_SYMBOLS: dict[str, dict[str, str]] = {
    PROVIDER_TWELVEDATA: {"XAUUSD": "XAU/USD"},
    PROVIDER_OANDA: {"XAUUSD": "XAU_USD"},
    PROVIDER_BITUNIX_CFD: {
        # Indeks (terverifikasi Fase 0 trawangan: memakai suffix mata uang kuotasi)
        "US30": "US30USD",
        "DJ30": "US30USD",
        "US500": "US500USD",
        "SPX500": "US500USD",
        "NAS100": "NAS100USD",
        "US100": "NAS100USD",
        "USTEC": "NAS100USD",
        "US2000": "US2000USD",
        "GER40": "GER40EUR",
        "DAX40": "GER40EUR",
        "UK100": "UK100GBP",
        "FRA40": "FRA40EUR",
        "ESP35": "ESP35EUR",
        "SWI20": "SWI20CHF",
        "HK50": "HK50HKD",
        "JPN225": "JPN225JPY",
        # Komoditas (terverifikasi Fase 0 trawangan)
        "USOIL": "USOILUSD",
        "WTI": "USOILUSD",
        "UKOIL": "UKOILUSD",
        "BRENT": "UKOILUSD",
        "NG": "NGUSD",
        "NATGAS": "NGUSD",
        "COCOA": "COCOAUSD",
        "COFFEE": "COFFEEUSD",
        "COTTON": "COTTONUSD",
    },
}

FALLBACK_TICK_DECIMALS: int = 2


def provider_label(provider: str) -> str:
    """Kembalikan nama tampilan provider (fallback ke slug mentah)."""

    return PROVIDER_LABELS.get(provider, provider)


def provider_symbol(provider: str, symbol: str) -> str:
    """Petakan simbol kanonis huruf besar ke kode instrumen milik provider."""

    normalized = (symbol or "").strip().upper()
    if provider == PROVIDER_MT5:
        return (symbol or "").strip()
    if provider in (PROVIDER_BINANCE, PROVIDER_BITUNIX):
        return normalized
    if provider == PROVIDER_BITUNIX_CFD:
        clean = normalized.replace("/", "").replace("_", "")
        return PROVIDER_SYMBOLS[PROVIDER_BITUNIX_CFD].get(clean, clean)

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
    """Terjemahkan token interval kanonis ke token milik provider."""

    if provider == PROVIDER_BINANCE:
        return interval

    interval_maps: dict[str, dict[str, str]] = {
        PROVIDER_BITUNIX: BITUNIX_INTERVAL_MAP,
        PROVIDER_BITUNIX_CFD: BITUNIX_CFD_INTERVAL_MAP,
        PROVIDER_MEXC: MEXC_INTERVAL_MAP,
        PROVIDER_GATE: GATE_INTERVAL_MAP,
        PROVIDER_TWELVEDATA: TWELVEDATA_INTERVAL_MAP,
        PROVIDER_OANDA: OANDA_INTERVAL_MAP,
        PROVIDER_MT5: MT5_INTERVAL_MAP,
    }
    table = interval_maps.get(provider)
    if table is None:  # pragma: no cover - guarded by build_config
        return interval

    try:
        return table[interval]
    except KeyError as exc:
        raise ConfigError(
            f"Provider '{provider_label(provider)}' does not support the "
            f"interval '{interval}'. Allowed: " + ", ".join(table) + "."
        ) from exc
