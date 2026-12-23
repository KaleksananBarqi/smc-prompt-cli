"""Factory tunggal untuk membangun dan mengkloning adapter sumber data pasar.

Memusatkan konstruksi seluruh adapter konkret (Binance, Bitunix, MEXC, Gate,
OANDA, Twelve Data, MetaTrader 5, dan CSV lokal) di satu *seam* agar modul
orkestrasi (`cli.py`, `market_acquisition.py`, `market_context.py`) tidak
mengimpor kelas adapter konkret secara langsung.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

import requests

from . import config as cfg
from .bitunix_cfd_source import BitunixCfdSource
from .bitunix_source import BitunixSource
from .csv_source import LocalCsvSource
from .data_fetcher import DataFetcher
from .errors import ConfigError
from .gate_source import GateSource
from .mexc_source import MexcSource
from .mt5_source import Mt5Source
from .oanda_source import OandaSource
from .provider_base import MarketDataSource
from .twelvedata_source import TwelveDataSource


@dataclass(frozen=True)
class ProviderCredentials:
    """Bundel kredensial dan konfigurasi koneksi penyedia data."""

    twelvedata_key: str | None = None
    oanda_token: str | None = None
    oanda_account_id: str | None = None
    oanda_env: str = cfg.OANDA_ENV_PRACTICE
    mt5_files_dir: str | None = None
    mt5_symbol_suffix: str | None = None
    mt5_timeout_seconds: float | None = None


def is_standard_crypto_adapter(fetcher: Any) -> bool:
    """Kembalikan True jika ``fetcher`` merupakan salah satu adapter bursa kripto bawaan."""

    return isinstance(fetcher, (DataFetcher, BitunixSource, MexcSource, GateSource))


def build_crypto_source(
    provider_name: str,
    config: cfg.Config,
    *,
    session: requests.Session | None = None,
    sleep: Callable[[float], None] | None = None,
    now: Callable[[], datetime] | None = None,
) -> MarketDataSource | None:
    """Bangun adapter bursa kripto untuk pengayaan konteks tambahan (fail-open)."""

    kwargs: dict[str, Any] = {}
    if session is not None:
        kwargs["session"] = session
    if sleep is not None:
        kwargs["sleep"] = sleep
    if now is not None:
        kwargs["now"] = now

    if provider_name == cfg.PROVIDER_BINANCE:
        return DataFetcher(config, **kwargs)
    if provider_name == cfg.PROVIDER_BITUNIX:
        return BitunixSource(config, **kwargs)
    if provider_name == cfg.PROVIDER_MEXC:
        return MexcSource(config, **kwargs)
    if provider_name == cfg.PROVIDER_GATE:
        return GateSource(config, **kwargs)
    return None


def make_provider_source(
    config: cfg.Config,
    *,
    credentials: ProviderCredentials | None = None,
    twelvedata_key: str | None = None,
    oanda_token: str | None = None,
    oanda_account_id: str | None = None,
    oanda_env: str = cfg.OANDA_ENV_PRACTICE,
    mt5_files_dir: str | None = None,
    mt5_symbol_suffix: str | None = None,
    mt5_timeout_seconds: float | None = None,
    status_callback: Callable[[str], None] | None = None,
) -> (
    TwelveDataSource
    | OandaSource
    | BitunixSource
    | BitunixCfdSource
    | MexcSource
    | GateSource
    | Mt5Source
):
    """Membangun adapter sumber data jaringan non-Binance berdasarkan ``config.provider``."""

    creds = credentials or ProviderCredentials(
        twelvedata_key=twelvedata_key,
        oanda_token=oanda_token,
        oanda_account_id=oanda_account_id,
        oanda_env=oanda_env,
        mt5_files_dir=mt5_files_dir,
        mt5_symbol_suffix=mt5_symbol_suffix,
        mt5_timeout_seconds=mt5_timeout_seconds,
    )

    if config.provider == cfg.PROVIDER_BITUNIX:
        return BitunixSource(config)
    if config.provider == cfg.PROVIDER_BITUNIX_CFD:
        return BitunixCfdSource(config)
    if config.provider == cfg.PROVIDER_MEXC:
        return MexcSource(config)
    if config.provider == cfg.PROVIDER_GATE:
        return GateSource(config)
    if config.provider == cfg.PROVIDER_TWELVEDATA:
        return TwelveDataSource(config, api_key=creds.twelvedata_key or "")
    if config.provider == cfg.PROVIDER_OANDA:
        return OandaSource(
            config,
            token=creds.oanda_token or "",
            environment=creds.oanda_env,
            account_id=creds.oanda_account_id,
        )
    if config.provider == cfg.PROVIDER_MT5:
        return Mt5Source(
            config,
            files_dir=creds.mt5_files_dir,
            symbol_suffix=creds.mt5_symbol_suffix,
            timeout_seconds=creds.mt5_timeout_seconds,
            status_callback=status_callback,
        )
    raise ConfigError(f"Unsupported provider '{config.provider}'.")


def build_provider_fetcher(
    provider_name: str,
    active_config: cfg.Config,
    *,
    offline_mode: bool,
    offline_htf: str | None,
    offline_mtf: str | None,
    offline_ltf: str | None,
    key: str | None,
    token: str | None,
    account_id: str | None,
    oanda_env: str,
    mt5_files_dir: str | None = None,
    mt5_symbol_suffix: str | None = None,
    mt5_timeout_seconds: float | None = None,
    status_callback: Callable[[str], None] | None = None,
) -> (
    DataFetcher
    | LocalCsvSource
    | TwelveDataSource
    | OandaSource
    | BitunixSource
    | BitunixCfdSource
    | MexcSource
    | GateSource
    | Mt5Source
):
    """Implementasi default ``SourceFactory`` untuk membuat instance adapter fetcher."""

    if offline_mode:
        return LocalCsvSource(
            active_config,
            htf_file=offline_htf or "",
            mtf_file=offline_mtf or "",
            ltf_file=offline_ltf or "",
        )
    if provider_name == cfg.PROVIDER_BINANCE:
        return DataFetcher(active_config)
    return make_provider_source(
        active_config,
        twelvedata_key=key,
        oanda_token=token,
        oanda_account_id=account_id,
        oanda_env=oanda_env,
        mt5_files_dir=mt5_files_dir,
        mt5_symbol_suffix=mt5_symbol_suffix,
        mt5_timeout_seconds=mt5_timeout_seconds,
        status_callback=status_callback,
    )
