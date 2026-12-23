"""Adapter sumber data Bitunix CFD / TradFi (endpoint publik internal web).

Endpoint (tanpa login, cookie, atau API key):
  * ``GET /b/cfd-kline/api/protected/v1/agg/realtime`` — candlestick OHLC (bid/ask)

Catatan kontrak empiris Fase 0 (2026-12-23):
  * Interval memakai token khusus (mis. ``1h -> 60min``, ``1d -> 1day``,
    ``1w -> 1week``, ``1M -> 1month``); lihat
    :data:`smc_prompt.providers_catalog.BITUNIX_CFD_INTERVAL_MAP`.
  * Validasi envelope wajib mengecek **keduanya**: ``code == "0"`` DAN
    ``msg.upper() == "SUCCESS"`` (server mengembalikan HTTP 200 + ``code="0"``
    dengan ``msg="invalid parameters..."`` untuk parameter yang tidak valid).
  * Baris berupa array 5 elemen ``[ts_detik, open, high, low, close]`` tanpa
    volume, berurutan kronologis (*oldest-first*), dan elemen terakhir adalah
    forming candle.
  * Server memotong trailing zero desimal, sehingga ``validate_symbol()``
    memindai sampel 20 candle untuk menurunkan ``tick_size``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Sequence

import requests

from . import config as cfg
from .errors import ConfigError, NetworkError, SymbolNotFoundError
from .models import Candle
from .provider_base import (
    ProviderHttp,
    SymbolMetadata,
    candle_delta,
    closed_ltf_fallback_price,
    parse_decimal,
    price_sanity_warning,
)

KLINES_PATH = "/b/cfd-kline/api/protected/v1/agg/realtime"

#: Batas jumlah candle aman per request (server terverifikasi hingga 1500).
_BITUNIX_CFD_PAGE_LIMIT = 1000
_DEFAULT_PRICE_TYPE = "bid"
_FALLBACK_HINT = (
    "Endpoint internal web Bitunix CFD mungkin dibatasi atau berubah; "
    "coba fallback dengan --provider oanda atau --provider mt5."
)
_VALIDATE_SAMPLE_LIMIT = 20
_DEFAULT_DELTA = timedelta(hours=1)
_STALE_QUOTE_MAX_AGE = timedelta(days=2)
_AUTH_OR_LIMIT_STATUSES = ("HTTP 401", "HTTP 403", "HTTP 429")


_METAL_PREFIXES = ("XAU", "XAG", "XPT", "XPD")


def _format_spread_label(symbol: str, spread: Decimal) -> str:
    """Format nilai spread dengan ekuivalen pips untuk pair Forex atau satuan harga non-FX."""

    clean = (symbol or "").strip().upper().replace("/", "").replace("_", "")
    is_fx_pair = (
        len(clean) == 6
        and clean.isalpha()
        and not clean.startswith(_METAL_PREFIXES)
    )
    if is_fx_pair:
        multiplier = Decimal("100") if clean.endswith("JPY") else Decimal("10000")
        pips = (spread * multiplier).quantize(Decimal("0.1"))
        return f"{spread} (~{pips} pips)"
    return f"{spread} (satuan harga)"


def _derive_max_decimals(rows: Sequence[Any]) -> int:
    """Pindai jumlah digit desimal maksimum di seluruh kolom O/H/L/C sampel."""

    max_decimals = 0
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            continue
        for raw_val in row[1:5]:
            text = str(raw_val).strip()
            if "." in text:
                frac = text.split(".", 1)[1]
                max_decimals = max(max_decimals, len(frac))
    return max_decimals if max_decimals > 0 else cfg.FALLBACK_TICK_DECIMALS


class BitunixCfdSource:
    """Mengambil dan menormalisasi data OHLC Forex & Logam dari Bitunix CFD."""

    def __init__(
        self,
        config: cfg.Config,
        *,
        base_urls: Sequence[str] = (cfg.BITUNIX_CFD_HOST,),
        price_type: str = _DEFAULT_PRICE_TYPE,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] | None = None,
        rand: Callable[[], float] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._config = config
        self._hosts = tuple(host.rstrip("/") for host in base_urls) or (
            cfg.BITUNIX_CFD_HOST,
        )
        normalized_price_type = (price_type or _DEFAULT_PRICE_TYPE).strip().lower()
        if normalized_price_type not in ("bid", "ask"):
            raise ConfigError(
                f"price_type Bitunix CFD tidak valid: '{price_type}'. Gunakan 'bid' atau 'ask'."
            )
        self._price_type = normalized_price_type
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._price_notes: list[str] = []
        self._last_bid: Decimal | None = None
        self._last_ask: Decimal | None = None
        self._last_spread: Decimal | None = None
        self._used_price_fallback: bool = False

        http_kwargs: dict[str, Any] = {"session": session}
        if sleep is not None:
            http_kwargs["sleep"] = sleep
        if rand is not None:
            http_kwargs["rand"] = rand
        self._http = ProviderHttp(config, **http_kwargs)

    @property
    def price_notes(self) -> tuple[str, ...]:
        """Catatan non-fatal dari pemanggilan :meth:`fetch_current_price` terakhir."""

        return tuple(self._price_notes)

    @property
    def execution_context_note(self) -> str:
        """Ringkasan 1 baris konteks Bid/Ask/Spread, anchor 00:00 UTC, & OHLC-only untuk prompt LLM."""

        if self._last_bid is None and self._last_ask is None:
            return ""
        bid_text = str(self._last_bid) if self._last_bid is not None else "N/A"
        ask_text = str(self._last_ask) if self._last_ask is not None else "N/A"
        resolved_symbol = cfg.provider_symbol(
            cfg.PROVIDER_BITUNIX_CFD, self._config.symbol
        )
        spread_text = (
            _format_spread_label(resolved_symbol, self._last_spread)
            if self._last_spread is not None
            else "N/A"
        )
        fallback_tag = ", fallback close" if self._used_price_fallback else ""
        return (
            f"- **Konteks Eksekusi Bitunix CFD:** Bid={bid_text} | "
            f"Ask={ask_text} | Spread={spread_text} "
            f"(candle={self._price_type}{fallback_tag}); "
            f"candle 1d/1w berpatokan 00:00 UTC; "
            f"feed OHLC-only tanpa volume (abaikan syarat Volume Spike)."
        )

    @property
    def http_session(self) -> requests.Session:
        """Sesi HTTP bersama untuk reuse koneksi saat cloning adapter."""

        return self._http.session

    @property
    def clock(self) -> Callable[[], datetime]:
        """Fungsi jam UTC yang terikat pada adapter ini."""

        return self._now

    def with_now(self, moment: datetime) -> "BitunixCfdSource":
        """Kembalikan salinan adapter yang terikat pada waktu ``moment``."""

        clone = BitunixCfdSource(
            self._config,
            base_urls=self._hosts,
            price_type=self._price_type,
            session=self._http.session,
            sleep=self._http.sleep_fn,
            rand=self._http.rand_fn,
            now=lambda: moment,
        )
        clone._last_bid = self._last_bid
        clone._last_ask = self._last_ask
        clone._last_spread = self._last_spread
        clone._used_price_fallback = self._used_price_fallback
        clone._price_notes = list(self._price_notes)
        return clone

    def with_config(
        self,
        config: cfg.Config,
        *,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> "BitunixCfdSource":
        """Kembalikan salinan adapter untuk ``config`` baru (mis. peer SMT)."""

        return BitunixCfdSource(
            config,
            base_urls=self._hosts,
            price_type=self._price_type,
            session=session or self._http.session,
            sleep=sleep if sleep is not None else self._http.sleep_fn,
            rand=self._http.rand_fn,
            now=self._now,
        )

    def _request(self, params: dict[str, Any], *, context: str) -> list[Any]:
        """GET endpoint agg/realtime dengan validasi envelope ganda."""

        try:
            payload = self._http.get_json(
                self._hosts,
                KLINES_PATH,
                params,
                context=context,
            )
        except ConfigError as exc:
            raise NetworkError(f"{exc} {_FALLBACK_HINT}") from exc
        except NetworkError as exc:
            message = str(exc)
            if any(token in message for token in _AUTH_OR_LIMIT_STATUSES):
                raise NetworkError(f"{message} {_FALLBACK_HINT}") from exc
            raise

        if not isinstance(payload, dict):
            raise NetworkError(
                f"Bitunix CFD mengembalikan payload non-objek untuk {context}. "
                f"{_FALLBACK_HINT}"
            )

        code_str = str(payload.get("code", "")).strip()
        msg_str = str(payload.get("msg", "")).strip()

        if "symbol not enabled" in msg_str.lower() or code_str == "1":
            raise SymbolNotFoundError(
                f"Simbol tidak tersedia pada Bitunix CFD ({context}): {msg_str or 'code 1'}. "
                f"Pastikan penulisan simbol benar (contoh: EURUSD, GBPUSD, XAUUSD)."
            )

        if code_str != "0" or msg_str.upper() != "SUCCESS":
            raise NetworkError(
                f"Bitunix CFD menolak request {context} (code={code_str!r}, msg={msg_str!r}). "
                f"{_FALLBACK_HINT}"
            )

        data = payload.get("data")
        if not isinstance(data, list):
            raise NetworkError(
                f"Bitunix CFD mengembalikan field 'data' tidak valid untuk {context}."
            )
        return data

    def _candle_from_row(
        self,
        row: Sequence[Any],
        *,
        canonical_interval: str,
        context: str,
    ) -> Candle:
        """Konversi satu baris 5-kolom ``[ts_sec, O, H, L, C]`` menjadi :class:`Candle`."""

        if len(row) < 5:
            raise NetworkError(
                f"Bitunix CFD mengembalikan baris tidak lengkap (< 5 kolom) untuk {context}."
            )

        try:
            open_ts = int(str(row[0]).strip())
        except (TypeError, ValueError) as exc:
            raise NetworkError(
                f"Bitunix CFD mengembalikan timestamp tidak valid {row[0]!r} untuk {context}."
            ) from exc

        open_time = datetime.fromtimestamp(open_ts, tz=timezone.utc)
        delta = candle_delta(canonical_interval, _DEFAULT_DELTA)
        close_time = open_time + delta

        return Candle(
            open_time=open_time,
            open=parse_decimal(row[1], field="open", context=context),
            high=parse_decimal(row[2], field="high", context=context),
            low=parse_decimal(row[3], field="low", context=context),
            close=parse_decimal(row[4], field="close", context=context),
            volume=Decimal("0"),
            close_time=close_time,
            is_closed=self._now() >= close_time,
        )

    def validate_symbol(self) -> SymbolMetadata:
        """Validasi simbol CFD dan turunkan ``tick_size`` dari sampel 20 candle."""

        target = cfg.provider_symbol(cfg.PROVIDER_BITUNIX_CFD, self._config.symbol)
        context = f"{target} validasi simbol"
        data = self._request(
            {
                "symbol": target,
                "interval": "15min",
                "limit": _VALIDATE_SAMPLE_LIMIT,
                "end": 0,
                "price_type": self._price_type,
            },
            context=context,
        )
        if not data:
            raise SymbolNotFoundError(
                f"Simbol '{target}' tidak mengembalikan data pada Bitunix CFD."
            )

        max_decimals = _derive_max_decimals(data)
        tick_size = Decimal(10) ** -max_decimals
        return SymbolMetadata(
            symbol=target,
            status="TRADING",
            tick_size=str(tick_size),
        )

    def fetch_klines(
        self, interval: str, limit: int, *, symbol: str | None = None
    ) -> list[Candle]:
        """Tarik ``limit`` candle kronologis dengan pagination mundur ``end`` eksklusif."""

        canonical = cfg.validate_interval(interval)
        api_interval = cfg.provider_interval(cfg.PROVIDER_BITUNIX_CFD, canonical)
        target = cfg.provider_symbol(
            cfg.PROVIDER_BITUNIX_CFD, symbol or self._config.symbol
        )
        context = f"{target} {canonical} candles"

        by_open_time: dict[int, Candle] = {}
        end_cursor = 0
        prev_oldest_ts: int | None = None

        while len(by_open_time) < limit:
            remaining = limit - len(by_open_time)
            page_limit = min(max(remaining, 1), _BITUNIX_CFD_PAGE_LIMIT)
            data = self._request(
                {
                    "symbol": target,
                    "interval": api_interval,
                    "limit": page_limit,
                    "end": end_cursor,
                    "price_type": self._price_type,
                },
                context=context,
            )
            if not data:
                break

            page_timestamps: list[int] = []
            for row in data:
                if not isinstance(row, (list, tuple)):
                    continue
                candle = self._candle_from_row(
                    row, canonical_interval=canonical, context=context
                )
                ts_sec = int(candle.open_time.timestamp())
                page_timestamps.append(ts_sec)
                by_open_time.setdefault(ts_sec, candle)

            if not page_timestamps:
                break

            oldest_ts = min(page_timestamps)
            if oldest_ts <= 0 or (
                prev_oldest_ts is not None and oldest_ts >= prev_oldest_ts
            ):
                break
            if len(data) < page_limit:
                break

            prev_oldest_ts = oldest_ts
            end_cursor = oldest_ts

        if not by_open_time:
            return []

        ordered = [by_open_time[ts] for ts in sorted(by_open_time)]
        return ordered[-limit:] if len(ordered) > limit else ordered

    def _fetch_latest_quote_bar(
        self, target: str, *, price_type: str, context: str
    ) -> tuple[Decimal | None, datetime | None]:
        """Ambil ``(close, open_time)`` dari 1 candle ``1min`` terbaru untuk ``price_type``."""

        data = self._request(
            {
                "symbol": target,
                "interval": "1min",
                "limit": 1,
                "end": 0,
                "price_type": price_type,
            },
            context=context,
        )
        if not data or not isinstance(data[-1], (list, tuple)) or len(data[-1]) < 5:
            return None, None
        row = data[-1]
        close_val = parse_decimal(row[4], field=price_type, context=context)
        try:
            open_time = datetime.fromtimestamp(int(str(row[0]).strip()), tz=timezone.utc)
        except (TypeError, ValueError):
            open_time = None
        return close_val, open_time

    def fetch_current_price(
        self,
        symbol: str | None = None,
        *,
        reference_candle: Candle | None = None,
        tolerance: Decimal | None = None,
    ) -> Decimal:
        """Ambil harga sesuai ``price_type`` plus sisi pasangan (best-effort) untuk spread live."""

        self._price_notes = []
        self._last_bid = None
        self._last_ask = None
        self._last_spread = None
        self._used_price_fallback = False

        target = cfg.provider_symbol(
            cfg.PROVIDER_BITUNIX_CFD, symbol or self._config.symbol
        )
        primary_type = self._price_type
        other_type = "ask" if primary_type == "bid" else "bid"
        context = f"{target} harga terkini"

        primary_price: Decimal | None = None
        primary_time: datetime | None = None
        primary_error: str | None = None
        try:
            primary_price, primary_time = self._fetch_latest_quote_bar(
                target, price_type=primary_type, context=context
            )
        except (NetworkError, SymbolNotFoundError) as exc:
            primary_error = str(exc)

        is_stale_weekend = (
            reference_candle is not None
            and primary_time is not None
            and primary_time < reference_candle.open_time
            and (self._now() - primary_time) > _STALE_QUOTE_MAX_AGE
        )

        if primary_price is None or primary_price <= 0 or is_stale_weekend:
            if reference_candle is not None:
                fallback = closed_ltf_fallback_price(
                    [reference_candle], interval=self._config.ltf_interval
                )
                self._used_price_fallback = True
                if primary_type == "bid":
                    self._last_bid = fallback
                else:
                    self._last_ask = fallback
                if primary_error:
                    self._price_notes.append(
                        f"Harga {primary_type.capitalize()} live gagal diambil ({primary_error}); "
                        f"memakai close candle terakhir {fallback}."
                    )
                elif is_stale_weekend:
                    self._price_notes.append(
                        f"Harga {primary_type.capitalize()} 1m lebih tua dari candle referensi "
                        f"(kemungkinan pasar tutup/weekend); memakai close candle terakhir {fallback}."
                    )
                return fallback
            raise NetworkError(
                primary_error
                or f"Harga {primary_type.capitalize()} terkini tidak tersedia untuk {target} dari Bitunix CFD."
            )

        other_price: Decimal | None = None
        try:
            other_candidate, _ = self._fetch_latest_quote_bar(
                target, price_type=other_type, context=f"{target} {other_type} terkini"
            )
            if other_candidate is not None and other_candidate > 0:
                other_price = other_candidate
        except (NetworkError, SymbolNotFoundError):
            other_price = None

        bid = primary_price if primary_type == "bid" else other_price
        ask = other_price if primary_type == "bid" else primary_price
        self._last_bid = bid
        self._last_ask = ask
        self._last_spread = (
            (ask - bid) if bid is not None and ask is not None else None
        )

        warning = price_sanity_warning(
            primary_price,
            reference_candle,
            tolerance,
            symbol=target,
            price_format=self._config.price_format,
        )
        if warning:
            self._price_notes.append(warning)

        return primary_price

    def fetch_server_time(self) -> datetime:
        """Kembalikan waktu saat ini dari jam host (selaras dengan Twelve Data/OANDA)."""

        return self._now()
