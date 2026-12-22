"""Adapter sumber data MetaTrader 5 Lokal berbasis File-Based Bridge (MQL5 Service).

Menghubungkan ``smc-prompt-cli`` (Python di Linux/Wine atau Windows) dengan
terminal MetaTrader 5 yang sedang berjalan melalui direktori ``MQL5/Files/smc_bridge``
tanpa dependency tambahan di sisi Wine/Windows.

Kontrak data:
  * **Bar native 1:1**: candle ditarik langsung per timeframe dari MT5 (``D1``,
    ``H4``, ``H1``, dll.) tanpa re-aggregation agar bentuk body & wick 100%
    identik dengan chart broker.
  * **Timestamp UTC**: waktu bar server MT5 dikonversi ke UTC aware memakai
    ``utc_offset_seconds`` yang dihitung MT5 (``TimeTradeServer() - TimeGMT()``,
    dibulatkan ke kelipatan 15 menit).
  * **Volume**: menggunakan ``real_volume`` bila tersedia (``> 0``), atau
    fallback ke ``tick_volume`` broker dengan catatan informatif di
    ``price_notes`` sehingga tetap menjadi konteks tambahan untuk LLM.
  * **Harga saat ini**: memakai harga **Bid** agar konsisten dengan OHLC chart
    MT5, disertai catatan Ask & spread di ``price_notes``.
  * **Fail-fast**: bila MT5 mati, Service ``SmcPromptBridge`` belum aktif,
    atau request timeout, adapter langsung melempar ``NetworkError`` tanpa
    pernah diam-diam fallback ke provider pihak ketiga.
"""

from __future__ import annotations

import calendar
import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

from . import config as cfg
from .errors import ConfigError, NetworkError, SymbolNotFoundError
from .models import Candle
from .provider_base import (
    SymbolMetadata,
    candle_delta,
    closed_ltf_fallback_price,
    parse_decimal,
    price_within_band,
)

BRIDGE_SUBDIR = "smc_bridge"
HEARTBEAT_FILENAME = "bridge_heartbeat.json"
HEARTBEAT_MAX_AGE_SECONDS = 20.0
SLOW_STATUS_NOTIFY_SECONDS = 1.5
_DEFAULT_DELTA = timedelta(hours=1)


def _round_offset_to_15m(raw_offset: int) -> int:
    """Bulatkan offset UTC (detik) ke kelipatan 900 detik terdekat (simetris terhadap 0)."""

    sign = -1 if raw_offset < 0 else 1
    return sign * (((abs(raw_offset) + 450) // 900) * 900)


def _next_month_utc(moment: datetime, utc_offset_seconds: int = 0) -> datetime:
    """Hitung awal bulan berikutnya untuk timeframe bulanan (1M) di jam server broker."""

    server_dt = moment + timedelta(seconds=utc_offset_seconds)
    if server_dt.month == 12:
        next_year, next_month = server_dt.year + 1, 1
    else:
        next_year, next_month = server_dt.year, server_dt.month + 1
    max_day = calendar.monthrange(next_year, next_month)[1]
    next_server = server_dt.replace(
        year=next_year,
        month=next_month,
        day=min(server_dt.day, max_day),
    )
    return next_server - timedelta(seconds=utc_offset_seconds)


def check_mt5_heartbeat(files_dir: str | Path) -> tuple[bool, Path, float | None]:
    """Periksa status file heartbeat Service ``SmcPromptBridge`` di direktori MT5.

    Mengembalikan tuple ``(is_active, heartbeat_path, age_seconds)``.
    """

    hb_path = Path(files_dir).expanduser() / BRIDGE_SUBDIR / HEARTBEAT_FILENAME
    if not hb_path.exists():
        return False, hb_path, None
    age = time.time() - hb_path.stat().st_mtime
    return age <= HEARTBEAT_MAX_AGE_SECONDS, hb_path, age


class Mt5Source:
    """Mengambil dan menormalisasi data candlestick & kuotasi dari MT5 lokal."""

    def __init__(
        self,
        config: cfg.Config,
        *,
        files_dir: str | None = None,
        symbol_suffix: str | None = None,
        timeout_seconds: float | None = None,
        status_callback: Callable[[str], None] | None = None,
        now: Callable[[], datetime] | None = None,
        poll_interval: float = 0.05,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        raw_dir = (files_dir or "").strip() or cfg.default_mt5_files_dir()
        files_path = Path(raw_dir).expanduser()
        if not files_path.exists() or not files_path.is_dir():
            raise ConfigError(
                f"Direktori MQL5/Files MT5 tidak ditemukan di '{files_path}'. "
                f"Atur path yang benar melalui --mt5-files-dir atau MT5_FILES_DIR di .env."
            )

        resolved_timeout = (
            cfg.DEFAULT_MT5_TIMEOUT_SECONDS
            if timeout_seconds is None
            else float(timeout_seconds)
        )
        if resolved_timeout <= 0:
            raise ConfigError("--mt5-timeout / MT5_TIMEOUT_SECONDS harus lebih dari 0 detik.")

        self._config = config
        self._files_dir = files_path
        self._bridge_dir = files_path / BRIDGE_SUBDIR
        # Suffix broker bersifat case-sensitive (mis. 'm' pada EURUSDm), jangan di-.upper().
        self._symbol_suffix = (symbol_suffix or "").strip()
        self._timeout_seconds = resolved_timeout
        self._status_callback = status_callback
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._poll_interval = max(0.01, float(poll_interval))
        self._sleep = sleep or time.sleep

        self._resolved_symbol: str | None = None
        self._digits: int | None = None
        self._volume_note: str | None = None
        self._price_notes: list[str] = []
        self._last_quote: tuple[Decimal, str, str] | None = None

    @property
    def bridge_dir(self) -> Path:
        """Direktori kerja bridge ``MQL5/Files/smc_bridge``."""

        return self._bridge_dir

    @property
    def price_notes(self) -> tuple[str, ...]:
        """Catatan non-fatal untuk ditampilkan pada prompt/peringatan."""

        notes: list[str] = []
        if self._volume_note:
            notes.append(self._volume_note)
        for item in self._price_notes:
            if item not in notes:
                notes.append(item)
        return tuple(notes)

    @property
    def execution_context_note(self) -> str:
        """Ringkasan 1 baris konteks eksekusi MT5 (kuotasi & tick_volume) untuk disisipkan ke prompt."""

        parts: list[str] = []
        if self._last_quote is not None:
            bid, ask_str, spread_str = self._last_quote
            parts.append(f"Bid={bid} | Ask={ask_str} | Spread={spread_str} pts")
        if self._volume_note:
            parts.append(
                "kolom volume memakai tick_volume broker (bukan volume transaksi terpusat)"
            )
        if not parts:
            return ""
        return f"- **Konteks Eksekusi MT5:** {'; '.join(parts)}."

    def with_now(self, moment: datetime) -> "Mt5Source":
        """Kembalikan salinan sumber data yang terikat pada waktu ``moment``."""

        clone = Mt5Source(
            self._config,
            files_dir=str(self._files_dir),
            symbol_suffix=self._symbol_suffix,
            timeout_seconds=self._timeout_seconds,
            status_callback=self._status_callback,
            now=lambda: moment,
            poll_interval=self._poll_interval,
            sleep=self._sleep,
        )
        clone._resolved_symbol = self._resolved_symbol
        clone._digits = self._digits
        clone._volume_note = self._volume_note
        clone._price_notes = list(self._price_notes)
        clone._last_quote = self._last_quote
        return clone

    def with_config(
        self,
        config: cfg.Config,
        *,
        session: Any = None,
        sleep: Callable[[float], None] | None = None,
    ) -> "Mt5Source":
        """Kembalikan salinan adapter MT5 untuk ``config`` baru (simbol pair korelasi)."""

        return Mt5Source(
            config,
            files_dir=str(self._files_dir),
            symbol_suffix=self._symbol_suffix,
            timeout_seconds=self._timeout_seconds,
            status_callback=self._status_callback,
            now=self._now,
            poll_interval=self._poll_interval,
            sleep=sleep if sleep is not None else self._sleep,
        )

    def _emit_status(self, message: str) -> None:
        if self._status_callback is not None:
            self._status_callback(message)

    def _check_bridge_alive(self) -> None:
        """Pastikan Service SmcPromptBridge di MT5 sedang aktif sebelum kirim request."""

        heartbeat_path = self._bridge_dir / HEARTBEAT_FILENAME
        if not self._bridge_dir.exists() or not heartbeat_path.exists():
            raise NetworkError(
                f"Bridge MetaTrader 5 belum aktif (tidak ditemukan '{heartbeat_path}'). "
                f"Pastikan MetaTrader 5 terbuka dan Service 'SmcPromptBridge' sudah "
                f"di-compile serta dijalankan dari panel Navigator -> Services."
            )

        try:
            stat = heartbeat_path.stat()
            age = time.time() - stat.st_mtime
        except OSError as exc:
            raise NetworkError(
                f"Gagal membaca heartbeat MT5 bridge '{heartbeat_path}': {exc}."
            ) from exc

        if age > HEARTBEAT_MAX_AGE_SECONDS:
            raise NetworkError(
                f"Heartbeat bridge MetaTrader 5 sudah kedaluwarsa ({age:.0f}s lalu). "
                f"Kemungkinan MetaTrader 5 sudah ditutup atau Service 'SmcPromptBridge' terhenti."
            )

    def _send_request(
        self,
        action: str,
        payload: dict[str, Any],
        *,
        status_label: str,
    ) -> dict[str, Any]:
        """Kirim satu request atomik ke MQL5 Service dan tunggu respons JSON."""

        self._check_bridge_alive()

        req_id = uuid.uuid4().hex[:12]
        req_body = {"id": req_id, "action": action, **payload}
        req_tmp = self._bridge_dir / f"req_{req_id}.tmp"
        req_fin = self._bridge_dir / f"req_{req_id}.json"
        res_fin = self._bridge_dir / f"res_{req_id}.json"

        self._emit_status(
            f"[MT5] Mengambil data {status_label} dari MetaTrader 5..."
        )

        try:
            req_tmp.write_text(
                json.dumps(req_body, separators=(",", ":")),
                encoding="utf-8",
            )
            os.replace(req_tmp, req_fin)
        except OSError as exc:
            raise NetworkError(
                f"Gagal menulis permintaan ke bridge MT5 '{req_fin}': {exc}."
            ) from exc

        started = time.monotonic()
        notified_slow = False

        try:
            while True:
                if res_fin.exists():
                    try:
                        raw_text = res_fin.read_text(encoding="utf-8")
                        data = json.loads(raw_text)
                        break
                    except (OSError, json.JSONDecodeError):
                        # File mungkin baru saja dalam proses selesai ditulis; coba sebentar lagi.
                        pass

                elapsed = time.monotonic() - started
                if not notified_slow and elapsed >= SLOW_STATUS_NOTIFY_SECONDS:
                    notified_slow = True
                    self._emit_status(
                        f"[MT5] Menunggu sinkronisasi history MT5 untuk {status_label} "
                        f"(batas timeout {self._timeout_seconds:g}s)..."
                    )

                if elapsed >= self._timeout_seconds:
                    raise NetworkError(
                        f"Timeout ({self._timeout_seconds:g}s) menunggu respons MetaTrader 5 "
                        f"untuk {status_label}. Pastikan MT5 tersambung ke server broker dan "
                        f"Service 'SmcPromptBridge' berjalan."
                    )

                self._sleep(self._poll_interval)
        finally:
            for orphan in (res_fin, req_fin, req_tmp):
                try:
                    if orphan.exists():
                        orphan.unlink()
                except OSError:
                    pass

        if not isinstance(data, dict):
            raise NetworkError(
                f"Respons bridge MT5 untuk {status_label} tidak valid (bukan objek JSON)."
            )

        if not data.get("ok", False):
            err_code = str(data.get("error_code") or "")
            err_msg = str(data.get("error") or "Kesalahan tidak diketahui dari MT5.")
            if err_code == "SYMBOL_NOT_FOUND":
                raise SymbolNotFoundError(err_msg)
            raise NetworkError(err_msg)

        return data

    @staticmethod
    def _derive_tick_size(data: dict[str, Any]) -> str:
        """Hitung string tickSize dari metadata MT5 (``tick_size`` atau ``digits``)."""

        raw_tick = data.get("tick_size") or data.get("point")
        if raw_tick is not None:
            try:
                tick_dec = Decimal(str(raw_tick).strip())
                if tick_dec > 0:
                    return str(tick_dec.normalize())
            except Exception:
                pass

        raw_digits = data.get("digits")
        try:
            digits = int(raw_digits) if raw_digits is not None else cfg.FALLBACK_TICK_DECIMALS
        except (TypeError, ValueError):
            digits = cfg.FALLBACK_TICK_DECIMALS
        digits = max(0, min(digits, cfg.MAX_PRICE_DECIMALS))
        return str(Decimal(1).scaleb(-digits))

    # ------------------------------------------------------------------
    # API Publik (kompatibel penuh dengan MarketDataSource)
    # ------------------------------------------------------------------

    def _capture_quote(self, data: dict[str, Any]) -> None:
        """Simpan kuotasi Bid/Ask/spread terbaru dari respons MT5 bila valid."""

        raw_bid = data.get("bid")
        ask_raw = data.get("ask")
        spread_raw = data.get("spread_points")
        if raw_bid is None or ask_raw is None or spread_raw is None:
            return
        try:
            bid = parse_decimal(raw_bid, field="bid", context="kuotasi MT5")
        except NetworkError:
            return
        if bid <= 0:
            return
        self._last_quote = (bid, str(ask_raw), str(spread_raw))

    def validate_symbol(self) -> SymbolMetadata:
        """Validasi ketersediaan simbol di MT5 dan ekstrak presisi harga."""

        raw_symbol = cfg.provider_symbol(cfg.PROVIDER_MT5, self._config.symbol)
        data = self._send_request(
            "symbol_info",
            {"symbol": raw_symbol, "suffix": self._symbol_suffix},
            status_label=f"{raw_symbol} (validasi simbol)",
        )

        resolved = str(data.get("resolved_symbol") or raw_symbol)
        self._resolved_symbol = resolved
        try:
            self._digits = int(data.get("digits")) if data.get("digits") is not None else None
        except (TypeError, ValueError):
            self._digits = None
        self._capture_quote(data)

        tick_size = self._derive_tick_size(data)
        return SymbolMetadata(
            symbol=resolved,
            status="TRADING",
            tick_size=tick_size,
        )

    def fetch_server_time(self) -> datetime:
        """Ambil waktu GMT/UTC otoritatif dari terminal MT5."""

        target_symbol = self._resolved_symbol or cfg.provider_symbol(
            cfg.PROVIDER_MT5, self._config.symbol
        )
        data = self._send_request(
            "price",
            {"symbol": target_symbol, "suffix": self._symbol_suffix},
            status_label=f"{target_symbol} (sinkronisasi waktu)",
        )
        self._capture_quote(data)
        gmt_epoch = data.get("gmt_time")
        if gmt_epoch is None:
            return datetime.now(timezone.utc)
        return datetime.fromtimestamp(int(gmt_epoch), tz=timezone.utc)

    def fetch_klines(
        self, interval: str, limit: int, *, symbol: str | None = None
    ) -> list[Candle]:
        """Tarik ``limit`` candlestick native dari MT5 dan konversi ke UTC."""

        canonical = cfg.validate_interval(interval)
        mt5_tf = cfg.provider_interval(cfg.PROVIDER_MT5, canonical)
        target_symbol = (
            cfg.provider_symbol(cfg.PROVIDER_MT5, symbol)
            if symbol
            else (
                self._resolved_symbol
                or cfg.provider_symbol(cfg.PROVIDER_MT5, self._config.symbol)
            )
        )
        context = f"{target_symbol} {canonical}"

        data = self._send_request(
            "klines",
            {
                "symbol": target_symbol,
                "suffix": self._symbol_suffix,
                "timeframe": mt5_tf,
                "limit": int(limit),
            },
            status_label=f"{target_symbol} ({canonical})",
        )

        if data.get("resolved_symbol"):
            self._resolved_symbol = str(data["resolved_symbol"])

        rows = data.get("candles")
        if not isinstance(rows, list) or not rows:
            raise NetworkError(
                f"MetaTrader 5 tidak mengembalikan candle untuk {context}."
            )

        raw_offset = int(data.get("utc_offset_seconds", 0))
        utc_offset = _round_offset_to_15m(raw_offset)
        period_seconds = int(data.get("bar_period_seconds") or 0)
        fallback_delta = (
            timedelta(seconds=period_seconds) if period_seconds > 0 else _DEFAULT_DELTA
        )
        step_delta = candle_delta(canonical, fallback_delta)

        # Cek apakah instrumen memiliki real_volume (> 0); jika tidak (forex/CFD biasa),
        # gunakan tick_volume agar tetap memberi konteks aktivitas pasar bagi LLM.
        has_real_volume = any(
            isinstance(row, dict)
            and Decimal(str(row.get("real_volume") or 0)) > 0
            for row in rows
        )
        if not has_real_volume and self._volume_note is None:
            self._volume_note = (
                "Volume MT5 menggunakan tick_volume broker (real_volume=0 pada "
                "instrumen forex/CFD) sebagai konteks tambahan aktivitas pasar."
            )

        now = self._now()
        candles: list[Candle] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_time = row.get("time")
            if raw_time is None:
                raise NetworkError(
                    f"MetaTrader 5 mengembalikan candle tanpa field time untuk {context}."
                )

            open_time = datetime.fromtimestamp(
                int(raw_time) - utc_offset, tz=timezone.utc
            )
            close_time = (
                _next_month_utc(open_time, utc_offset)
                if canonical == "1M"
                else open_time + step_delta
            )
            is_closed = now >= close_time + timedelta(seconds=1)

            vol_raw = row.get("real_volume") if has_real_volume else row.get("tick_volume")
            candles.append(
                Candle(
                    open_time=open_time,
                    open=parse_decimal(row.get("open"), field="open", context=context),
                    high=parse_decimal(row.get("high"), field="high", context=context),
                    low=parse_decimal(row.get("low"), field="low", context=context),
                    close=parse_decimal(row.get("close"), field="close", context=context),
                    volume=parse_decimal(
                        0 if vol_raw is None else vol_raw,
                        field="volume",
                        context=context,
                    ),
                    close_time=close_time,
                    is_closed=is_closed,
                )
            )

        if not candles:
            raise NetworkError(
                f"MetaTrader 5 mengembalikan daftar candle kosong untuk {context}."
            )

        candles.sort(key=lambda candle: candle.open_time)
        return candles

    def fetch_current_price(
        self,
        *,
        reference_candle: Candle | None = None,
        tolerance: Decimal | None = None,
    ) -> Decimal:
        """Ambil harga Bid terkini dari MT5 (konsisten dengan OHLC chart MT5)."""

        self._price_notes = []
        self._last_quote = None
        target_symbol = self._resolved_symbol or cfg.provider_symbol(
            cfg.PROVIDER_MT5, self._config.symbol
        )
        context = f"{target_symbol} Bid terkini"
        ticker_error: str | None = None
        data = self._send_request(
            "price",
            {"symbol": target_symbol, "suffix": self._symbol_suffix},
            status_label=f"{target_symbol} (harga Bid)",
        )

        try:
            bid = parse_decimal(data.get("bid"), field="bid", context=context)
            if bid <= 0:
                raise NetworkError(
                    f"MetaTrader 5 mengembalikan harga Bid tidak valid ({bid})."
                )
            if not price_within_band(bid, reference_candle, tolerance):
                raise NetworkError(
                    f"Harga Bid MT5 {bid} berada di luar rentang candle closed terakhir ± ATR."
                )

            self._capture_quote(data)
            ask_raw = data.get("ask")
            spread_raw = data.get("spread_points")
            if ask_raw is not None and spread_raw is not None:
                self._price_notes.append(
                    f"Harga MT5 memakai Bid={bid} (Ask={ask_raw}, spread={spread_raw} pts)."
                )
            return bid
        except NetworkError as exc:
            ticker_error = str(exc)

        fallback = closed_ltf_fallback_price(
            self.fetch_klines(self._config.ltf_interval, cfg.MIN_CANDLES),
            interval=self._config.ltf_interval,
        )
        if ticker_error is not None:
            self._price_notes.append(
                f"Harga Bid live ditolak ({ticker_error}) Menggunakan close candle "
                f"{self._config.ltf_interval} tertutup terakhir "
                f"{self._config.price_format.fmt(fallback)} sebagai pengganti."
            )
        return fallback
