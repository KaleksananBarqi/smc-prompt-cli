"""Pengujian untuk provider MetaTrader 5 Lokal (Mt5Source & integrasi CLI)."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

import pytest

from smc_prompt import cli, config as cfg
from smc_prompt.errors import ConfigError, NetworkError, SymbolNotFoundError
from smc_prompt.interactive import format_cli_command
from smc_prompt.market_acquisition import acquire_market_snapshot
from smc_prompt.mt5_source import (
    BRIDGE_SUBDIR,
    HEARTBEAT_FILENAME,
    Mt5Source,
    _next_month_utc,
    _round_offset_to_15m,
)


class _MockMt5Bridge:
    """Thread mock yang mensimulasikan MQL5 Service SmcPromptBridge di tmp_path."""

    def __init__(
        self,
        files_dir: Path,
        handler: Callable[[dict[str, Any]], dict[str, Any]],
        *,
        delay_seconds: float = 0.0,
    ) -> None:
        self.files_dir = files_dir
        self.bridge_dir = files_dir / BRIDGE_SUBDIR
        self.bridge_dir.mkdir(parents=True, exist_ok=True)
        self._handler = handler
        self._delay = delay_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self.write_heartbeat()

    def write_heartbeat(self, *, age_seconds: float = 0.0) -> None:
        hb = self.bridge_dir / HEARTBEAT_FILENAME
        hb.write_text(
            json.dumps(
                {
                    "status": "ok",
                    "gmt_time": int(time.time()),
                    "server_time": int(time.time()) + 7200,
                    "utc_offset_seconds": 7200,
                    "account_server": "MockBroker-Demo",
                }
            ),
            encoding="utf-8",
        )
        if age_seconds > 0:
            ts = time.time() - age_seconds
            os.utime(hb, (ts, ts))

    def start(self) -> "_MockMt5Bridge":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)

    def __enter__(self) -> "_MockMt5Bridge":
        return self.start()

    def __exit__(self, *args: object) -> None:
        self.stop()

    def _loop(self) -> None:
        while not self._stop.is_set():
            for req_file in sorted(self.bridge_dir.glob("req_*.json")):
                try:
                    req = json.loads(req_file.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if self._delay > 0:
                    time.sleep(self._delay)
                req_id = req.get("id", req_file.stem.replace("req_", ""))
                resp = self._handler(req)
                res_tmp = self.bridge_dir / f"res_{req_id}.tmp"
                res_fin = self.bridge_dir / f"res_{req_id}.json"
                res_tmp.write_text(json.dumps(resp), encoding="utf-8")
                os.replace(res_tmp, res_fin)
                try:
                    req_file.unlink()
                except OSError:
                    pass
            time.sleep(0.01)


def _sample_candles_payload(
    *,
    count: int = 35,
    base_utc: datetime = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc),
    step_seconds: int = 3600,
    utc_offset_seconds: int = 7200,
    real_volume: int = 0,
    tick_volume: int = 250,
    price_base: Decimal = Decimal("2650.00"),
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    # Bentuk gelombang segitiga periode 10 agar terbentuk fractal swing HIGH & LOW yang jelas
    offsets = (0, 3, 6, 9, 12, 10, 7, 4, 2, 1)
    for i in range(count):
        open_utc = base_utc + timedelta(seconds=i * step_seconds)
        server_epoch = int(open_utc.timestamp()) + utc_offset_seconds
        wave = Decimal(offsets[i % len(offsets)]) + Decimal(i // len(offsets)) * Decimal("2")
        p = price_base + wave
        rows.append(
            {
                "time": server_epoch,
                "open": f"{p:.2f}",
                "high": f"{p + Decimal('2.50'):.2f}",
                "low": f"{p - Decimal('2.00'):.2f}",
                "close": f"{p + Decimal('0.50'):.2f}",
                "real_volume": real_volume,
                "tick_volume": tick_volume + i,
            }
        )
    return rows


def test_mt5_config_and_symbol_interval_mapping() -> None:
    assert cfg.PROVIDER_MT5 in cfg.PROVIDERS
    assert cfg.PROVIDER_MT5 not in cfg.CRYPTO_FAILOVER_CHAIN
    assert cfg.provider_label(cfg.PROVIDER_MT5) == "MetaTrader 5 (Local)"
    assert cfg.provider_symbol(cfg.PROVIDER_MT5, "XAUUSD") == "XAUUSD"
    assert cfg.provider_symbol(cfg.PROVIDER_MT5, "EURUSDm") == "EURUSDm"
    assert cfg.provider_interval(cfg.PROVIDER_MT5, "1d") == "D1"
    assert cfg.provider_interval(cfg.PROVIDER_MT5, "4h") == "H4"
    assert cfg.provider_interval(cfg.PROVIDER_MT5, "15m") == "M15"
    with pytest.raises(ConfigError):
        cfg.provider_interval(cfg.PROVIDER_MT5, "3d")

    mt5_cfg = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_MT5)
    assert mt5_cfg.volume_available is True


def test_mt5_validate_symbol_with_case_sensitive_suffix(tmp_path: Path) -> None:
    seen_requests: list[dict[str, Any]] = []

    def handler(req: dict[str, Any]) -> dict[str, Any]:
        seen_requests.append(req)
        assert req["suffix"] == "m"
        return {
            "ok": True,
            "id": req["id"],
            "resolved_symbol": "EURUSDm",
            "digits": 5,
            "point": "0.0000100",
            "tick_size": "0.0000100",
            "bid": "1.05230",
            "ask": "1.05242",
            "spread_points": 12,
            "server_time": 1796000000,
            "gmt_time": 1795992800,
            "utc_offset_seconds": 7200,
        }

    config = cfg.build_config("EURUSD", provider=cfg.PROVIDER_MT5)
    with _MockMt5Bridge(tmp_path, handler):
        source = Mt5Source(
            config,
            files_dir=str(tmp_path),
            symbol_suffix="m",
            timeout_seconds=3.0,
        )
        meta = source.validate_symbol()

    assert meta.symbol == "EURUSDm"
    assert meta.tick_size == "0.00001"
    assert seen_requests[0]["action"] == "symbol_info"


def test_mt5_symbol_not_found_raises_symbol_error(tmp_path: Path) -> None:
    def handler(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": False,
            "id": req["id"],
            "error_code": "SYMBOL_NOT_FOUND",
            "error": "Simbol 'FAKESYM' tidak ditemukan.",
        }

    config = cfg.build_config("FAKESYM", provider=cfg.PROVIDER_MT5)
    with _MockMt5Bridge(tmp_path, handler):
        source = Mt5Source(config, files_dir=str(tmp_path), timeout_seconds=3.0)
        with pytest.raises(SymbolNotFoundError, match="FAKESYM"):
            source.validate_symbol()


def test_mt5_klines_utc_conversion_tick_volume_and_closed_flag(tmp_path: Path) -> None:
    # Base 00:00 UTC, broker di UTC+2 dengan drift 2 detik (7202s -> dibulatkan jadi 7200s)
    base_utc = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    rows = _sample_candles_payload(
        count=5,
        base_utc=base_utc,
        step_seconds=14400,  # 4h
        utc_offset_seconds=7200,
        real_volume=0,
        tick_volume=100,
    )
    # Bar terakhir open pada 16:00 UTC (close pada 20:00 UTC). Kita set now = 18:00 UTC -> belum closed.
    fixed_now = base_utc + timedelta(hours=18)

    def handler(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "id": req["id"],
            "resolved_symbol": "XAUUSD",
            "timeframe": req["timeframe"],
            "digits": 2,
            "bar_period_seconds": 14400,
            "server_time": int(fixed_now.timestamp()) + 7202,
            "gmt_time": int(fixed_now.timestamp()),
            "utc_offset_seconds": 7202,
            "candles": rows,
        }

    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_MT5)
    with _MockMt5Bridge(tmp_path, handler):
        source = Mt5Source(
            config,
            files_dir=str(tmp_path),
            timeout_seconds=3.0,
            now=lambda: fixed_now,
        )
        candles = source.fetch_klines("4h", 5)
        candles_again = source.fetch_klines("4h", 5)

    assert len(candles) == 5
    assert len(candles_again) == 5
    assert candles[0].open_time == base_utc
    assert candles[0].close_time == base_utc + timedelta(hours=4)
    assert candles[0].volume == Decimal("100")
    assert all(c.is_closed for c in candles[:-1])
    assert candles[-1].is_closed is False
    # Catatan tick_volume tidak boleh terduplikasi meski fetch_klines dipanggil berkali-kali
    assert len([n for n in source.price_notes if "tick_volume" in n]) == 1


def test_mt5_klines_prefers_real_volume_when_nonzero(tmp_path: Path) -> None:
    rows = _sample_candles_payload(
        count=3,
        real_volume=540,
        tick_volume=120,
    )
    fixed_now = datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc)

    def handler(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "id": req["id"],
            "resolved_symbol": "EURUSD",
            "timeframe": "H1",
            "digits": 5,
            "bar_period_seconds": 3600,
            "server_time": int(fixed_now.timestamp()),
            "gmt_time": int(fixed_now.timestamp()),
            "utc_offset_seconds": 0,
            "candles": rows,
        }

    config = cfg.build_config("EURUSD", provider=cfg.PROVIDER_MT5)
    with _MockMt5Bridge(tmp_path, handler):
        source = Mt5Source(config, files_dir=str(tmp_path), now=lambda: fixed_now)
        candles = source.fetch_klines("1h", 3)

    assert candles[0].volume == Decimal("540")
    assert not any("tick_volume" in n for n in source.price_notes)


def test_mt5_current_price_uses_bid_and_records_spread(tmp_path: Path) -> None:
    def handler(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "id": req["id"],
            "resolved_symbol": "XAUUSD",
            "bid": "2655.40",
            "ask": "2655.75",
            "spread_points": 35,
            "server_time": 1796000000,
            "gmt_time": 1795992800,
            "utc_offset_seconds": 7200,
        }

    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_MT5)
    with _MockMt5Bridge(tmp_path, handler):
        source = Mt5Source(config, files_dir=str(tmp_path), timeout_seconds=3.0)
        price = source.fetch_current_price()

    assert price == Decimal("2655.40")
    assert any("Bid=2655.40" in note and "spread=35 pts" in note for note in source.price_notes)


def test_mt5_fail_fast_when_bridge_dead_or_timeout_without_failover(tmp_path: Path) -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_MT5)

    # 1. Heartbeat belum ada sama sekali
    source_no_hb = Mt5Source(config, files_dir=str(tmp_path), timeout_seconds=0.5)
    with pytest.raises(NetworkError, match="Bridge MetaTrader 5 belum aktif"):
        source_no_hb.validate_symbol()

    # 2. Heartbeat sudah basi (> 20 detik)
    bridge_dir = tmp_path / BRIDGE_SUBDIR
    bridge_dir.mkdir(parents=True, exist_ok=True)
    hb_path = bridge_dir / HEARTBEAT_FILENAME
    hb_path.write_text('{"status":"ok"}', encoding="utf-8")
    stale_ts = time.time() - 60.0
    os.utime(hb_path, (stale_ts, stale_ts))

    with pytest.raises(NetworkError, match="kedaluwarsa"):
        source_no_hb.validate_symbol()

    # 3. Heartbeat hidup tapi bridge tidak membalas -> timeout & bersihkan req file
    os.utime(hb_path, None)
    statuses: list[str] = []
    source_timeout = Mt5Source(
        config,
        files_dir=str(tmp_path),
        timeout_seconds=0.2,
        poll_interval=0.02,
        status_callback=statuses.append,
    )
    with pytest.raises(NetworkError, match="Timeout"):
        source_timeout.validate_symbol()

    assert list(bridge_dir.glob("req_*.json")) == []
    assert any("Mengambil data" in msg for msg in statuses)

    # 4. Pastikan acquire_market_snapshot tidak pernah failover ke provider lain
    attempts: list[str] = []

    def tracking_factory(provider_name: str, active_cfg: cfg.Config, **kwargs: Any) -> Mt5Source:
        attempts.append(provider_name)
        return Mt5Source(active_cfg, files_dir=str(tmp_path), timeout_seconds=0.15, poll_interval=0.02)

    with pytest.raises(NetworkError):
        acquire_market_snapshot(config, mode="prompt", source_factory=tracking_factory)

    assert attempts == ["mt5"]


def test_mt5_status_callback_notifies_slow_sync(tmp_path: Path) -> None:
    statuses: list[str] = []

    def handler(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "id": req["id"],
            "resolved_symbol": "XAUUSD",
            "digits": 2,
            "point": "0.01",
            "tick_size": "0.01",
            "bid": "2650.00",
            "ask": "2650.25",
            "spread_points": 25,
            "server_time": 1796000000,
            "gmt_time": 1795992800,
            "utc_offset_seconds": 7200,
        }

    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_MT5)
    # Simulasi delay 1.65s agar pesan sinkronisasi history terpanggil
    with _MockMt5Bridge(tmp_path, handler, delay_seconds=1.65):
        source = Mt5Source(
            config,
            files_dir=str(tmp_path),
            timeout_seconds=4.0,
            poll_interval=0.05,
            status_callback=statuses.append,
        )
        source.validate_symbol()

    assert any("Mengambil data" in msg for msg in statuses)
    assert any("Menunggu sinkronisasi history MT5" in msg for msg in statuses)


def test_mt5_cli_run_end_to_end(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    files_dir = tmp_path / "mt5_files"
    now_utc = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)

    def handler(req: dict[str, Any]) -> dict[str, Any]:
        action = req["action"]
        if action == "symbol_info":
            return {
                "ok": True,
                "id": req["id"],
                "resolved_symbol": "XAUUSD",
                "digits": 2,
                "point": "0.01",
                "tick_size": "0.01",
                "bid": "2710.50",
                "ask": "2710.80",
                "spread_points": 30,
                "server_time": int(now_utc.timestamp()) + 7200,
                "gmt_time": int(now_utc.timestamp()),
                "utc_offset_seconds": 7200,
            }
        if action == "price":
            return {
                "ok": True,
                "id": req["id"],
                "resolved_symbol": "XAUUSD",
                "bid": "2696.50",
                "ask": "2696.80",
                "spread_points": 30,
                "server_time": int(now_utc.timestamp()) + 7200,
                "gmt_time": int(now_utc.timestamp()),
                "utc_offset_seconds": 7200,
            }
        if action == "klines":
            tf = req["timeframe"]
            step = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900}[tf]
            limit = int(req["limit"])
            base = now_utc - timedelta(seconds=step * limit)
            rows = _sample_candles_payload(
                count=limit,
                base_utc=base,
                step_seconds=step,
                utc_offset_seconds=7200,
                real_volume=0,
                tick_volume=300,
                price_base=Decimal("2680.00"),
            )
            return {
                "ok": True,
                "id": req["id"],
                "resolved_symbol": "XAUUSD",
                "timeframe": tf,
                "digits": 2,
                "bar_period_seconds": step,
                "server_time": int(now_utc.timestamp()) + 7200,
                "gmt_time": int(now_utc.timestamp()),
                "utc_offset_seconds": 7200,
                "candles": rows,
            }
        raise AssertionError(f"Unexpected action: {action}")

    with _MockMt5Bridge(files_dir, handler):
        result = cli.run(
            "XAUUSD",
            provider=cfg.PROVIDER_MT5,
            mt5_files_dir=str(files_dir),
            mt5_timeout_seconds=3.0,
            htf_candles=20,
            mtf_candles=25,
            ltf_candles=30,
            output_dir=str(out_dir),
        )

    assert Path(result.output_path).exists()
    assert "MetaTrader 5 (Local)" in result.prompt
    assert "XAUUSD" in result.prompt
    assert any("tick_volume" in w for w in result.warnings)
    assert any("Bid=2696.50" in w for w in result.warnings)


def test_format_cli_command_with_mt5_options() -> None:
    cmd = format_cli_command(
        "eurusd",
        provider="mt5",
        mt5_files_dir="/opt/mt5/Files",
        mt5_symbol_suffix="m",
    )
    assert cmd == 'smc-prompt eurusd --provider mt5 --mt5-files-dir "/opt/mt5/Files" --mt5-symbol-suffix m'
    assert format_cli_command("EURUSDm", provider="mt5") == "smc-prompt EURUSDm --provider mt5"


def test_mt5_preserves_symbol_case_and_negative_offset_and_monthly_edge(tmp_path: Path) -> None:
    # 1. Simbol MT5 harus mempertahankan huruf kecil suffix di build_config
    mt5_cfg = cfg.build_config("EURUSDm", provider=cfg.PROVIDER_MT5)
    assert mt5_cfg.symbol == "EURUSDm"

    # 2. Pembulatan offset simetris terhadap nol untuk offset & drift negatif
    assert _round_offset_to_15m(7202) == 7200
    assert _round_offset_to_15m(-1) == 0
    assert _round_offset_to_15m(-3600) == -3600
    assert _round_offset_to_15m(-18002) == -18000
    assert _round_offset_to_15m(-5400) == -5400

    # 3. Timeframe 1M pada broker UTC+2: 1 Feb 00:00 server == 31 Jan 22:00 UTC -> 28 Feb 22:00 UTC
    jan31_utc = datetime(2026, 1, 31, 22, 0, tzinfo=timezone.utc)
    feb_close = _next_month_utc(jan31_utc, 7200)
    assert feb_close == datetime(2026, 2, 28, 22, 0, tzinfo=timezone.utc)

    server_epoch = int(datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc).timestamp())
    fixed_now = datetime(2026, 3, 2, 0, 0, tzinfo=timezone.utc)

    def handler(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "id": req["id"],
            "resolved_symbol": "EURUSDm",
            "timeframe": "MN1",
            "digits": 5,
            "bar_period_seconds": 2592000,
            "server_time": int(fixed_now.timestamp()) + 7200,
            "gmt_time": int(fixed_now.timestamp()),
            "utc_offset_seconds": 7200,
            "candles": [
                {
                    "time": server_epoch,
                    "open": "1.04000",
                    "high": "1.06000",
                    "low": "1.03000",
                    "close": "1.05000",
                    "real_volume": 0,
                    "tick_volume": 1000,
                }
            ],
        }

    with _MockMt5Bridge(tmp_path, handler):
        source = Mt5Source(mt5_cfg, files_dir=str(tmp_path), now=lambda: fixed_now)
        candles = source.fetch_klines("1M", 1)

    assert len(candles) == 1
    assert candles[0].open_time == jan31_utc
    assert candles[0].close_time == datetime(2026, 2, 28, 22, 0, tzinfo=timezone.utc)
    assert candles[0].is_closed is True


def test_mt5_execution_context_note_and_fx_cfd_cost_model_in_prompt(tmp_path: Path) -> None:
    """Memastikan MT5 menyuntikkan MARKET_EXECUTION_NOTE_LINE dan memakai profil biaya FX/CFD."""
    files_dir = tmp_path / "mt5_files"
    files_dir.mkdir()
    out_dir = tmp_path / "out"
    now_utc = datetime.now(timezone.utc)

    def handler(req: dict[str, Any]) -> dict[str, Any]:
        action = req["action"]
        if action == "symbol_info":
            return {
                "ok": True,
                "id": req["id"],
                "resolved_symbol": "EURUSDm",
                "digits": 5,
                "point": "0.00001",
                "tick_size": "0.00001",
                "bid": "1.08450",
                "ask": "1.08458",
                "spread_points": 8,
                "server_time": int(now_utc.timestamp()) + 7200,
                "gmt_time": int(now_utc.timestamp()),
                "utc_offset_seconds": 7200,
            }
        if action == "price":
            return {
                "ok": True,
                "id": req["id"],
                "resolved_symbol": "EURUSDm",
                "bid": "1.08450",
                "ask": "1.08458",
                "spread_points": 8,
                "server_time": int(now_utc.timestamp()) + 7200,
                "gmt_time": int(now_utc.timestamp()),
                "utc_offset_seconds": 7200,
            }
        if action == "klines":
            tf = req["timeframe"]
            step = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900}[tf]
            limit = int(req["limit"])
            base = now_utc - timedelta(seconds=step * limit)
            rows = _sample_candles_payload(
                count=limit,
                base_utc=base,
                step_seconds=step,
                utc_offset_seconds=7200,
                real_volume=0,
                tick_volume=120,
                price_base=Decimal("1.08000"),
            )
            # Skala agar selaras dengan Bid 1.08450
            for idx, row in enumerate(rows):
                p = Decimal("1.08000") + Decimal(idx % 5) * Decimal("0.00100")
                row["open"] = f"{p:.5f}"
                row["high"] = f"{p + Decimal('0.00200'):.5f}"
                row["low"] = f"{p - Decimal('0.00150'):.5f}"
                row["close"] = f"{p + Decimal('0.00050'):.5f}"
            return {
                "ok": True,
                "id": req["id"],
                "resolved_symbol": "EURUSDm",
                "timeframe": tf,
                "digits": 5,
                "bar_period_seconds": step,
                "server_time": int(now_utc.timestamp()) + 7200,
                "gmt_time": int(now_utc.timestamp()),
                "utc_offset_seconds": 7200,
                "candles": rows,
            }
        raise AssertionError(f"Unexpected action: {action}")

    with _MockMt5Bridge(files_dir, handler):
        result = cli.run(
            "EURUSDm",
            provider=cfg.PROVIDER_MT5,
            mt5_files_dir=str(files_dir),
            mt5_timeout_seconds=3.0,
            htf_candles=20,
            mtf_candles=25,
            ltf_candles=30,
            output_dir=str(out_dir),
            no_smt=True,
        )

    assert (
        "- **Konteks Eksekusi MT5:** Bid=1.08450 | Ask=1.08458 | Spread=8 pts; "
        "kolom volume memakai tick_volume broker (bukan volume transaksi terpusat)."
    ) in result.prompt
    assert "spread aktual broker + komisi ECN" in result.prompt
    assert "BEP + buffer spread/komisi" in result.prompt
    assert "bukan** persentase *taker fee* kripto `0.10%`" in result.prompt
    assert "SSMT & Cracks in Correlation (QT)" not in result.prompt


def test_mt5_validate_setup_includes_bid_ask_spread_and_tick_volume(tmp_path: Path) -> None:
    """Mode validate_setup MT5 live tetap memuat Bid/Ask/Spread meski tidak memanggil fetch_current_price()."""
    files_dir = tmp_path / "mt5_files"
    files_dir.mkdir()
    out_dir = tmp_path / "out"
    now_utc = datetime.now(timezone.utc)

    def handler(req: dict[str, Any]) -> dict[str, Any]:
        action = req["action"]
        if action in ("symbol_info", "price"):
            return {
                "ok": True,
                "id": req["id"],
                "resolved_symbol": "EURUSDm",
                "digits": 5,
                "point": "0.00001",
                "tick_size": "0.00001",
                "bid": "1.08450",
                "ask": "1.08459",
                "spread_points": 9,
                "server_time": int(now_utc.timestamp()) + 7200,
                "gmt_time": int(now_utc.timestamp()),
                "utc_offset_seconds": 7200,
            }
        if action == "klines":
            step = 900
            limit = int(req["limit"])
            base = now_utc - timedelta(seconds=step * limit)
            rows = _sample_candles_payload(
                count=limit,
                base_utc=base,
                step_seconds=step,
                utc_offset_seconds=7200,
                real_volume=0,
                tick_volume=100,
                price_base=Decimal("1.08000"),
            )
            for idx, row in enumerate(rows):
                p = Decimal("1.08000") + Decimal(idx % 5) * Decimal("0.00100")
                row["open"] = f"{p:.5f}"
                row["high"] = f"{p + Decimal('0.00150'):.5f}"
                row["low"] = f"{p - Decimal('0.00120'):.5f}"
                row["close"] = f"{p + Decimal('0.00040'):.5f}"
            return {
                "ok": True,
                "id": req["id"],
                "resolved_symbol": "EURUSDm",
                "timeframe": req["timeframe"],
                "digits": 5,
                "bar_period_seconds": step,
                "server_time": int(now_utc.timestamp()) + 7200,
                "gmt_time": int(now_utc.timestamp()),
                "utc_offset_seconds": 7200,
                "candles": rows,
            }
        raise AssertionError(f"Unexpected action: {action}")

    with _MockMt5Bridge(files_dir, handler):
        result = cli.run(
            "EURUSDm",
            provider=cfg.PROVIDER_MT5,
            mt5_files_dir=str(files_dir),
            mt5_timeout_seconds=3.0,
            validate_setup=True,
            entry=1.08000,
            tp=1.09000,
            sl=1.07500,
            unfilled=True,
            output_dir=str(out_dir),
            no_smt=True,
        )

    assert (
        "- **Konteks Eksekusi MT5:** Bid=1.08450 | Ask=1.08459 | Spread=9 pts; "
        "kolom volume memakai tick_volume broker (bukan volume transaksi terpusat)."
    ) in result.prompt
