"""Pengujian integrasi in-memory untuk deep module ``smc_prompt.pipeline``."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from smc_prompt import config as cfg
from smc_prompt.csv_source import load_csv_series
from smc_prompt.errors import ConfigError
from smc_prompt.models import Candle
from smc_prompt.pipeline import ExecutionPlan, PipelineOutput, execute_plan, prepare_plan
from smc_prompt.provider_factory import ProviderCredentials
from smc_prompt.request import RunRequest
from tests.conftest import HTF_CSV, LTF_CSV, MTF_CSV


class _InMemorySource:
    """Adapter sumber data in-memory untuk menguji pipeline 3 mode tanpa jaringan/disk."""

    def __init__(self, active_cfg: cfg.Config) -> None:
        self._cfg = active_cfg
        self.price_notes = ()
        self._htf = load_csv_series(str(HTF_CSV), interval="1d").candles
        self._mtf = load_csv_series(str(MTF_CSV), interval="4h").candles
        self._ltf = load_csv_series(str(LTF_CSV), interval="1h").candles

    def validate_symbol(self) -> dict:
        return {
            "symbol": self._cfg.symbol,
            "status": "TRADING",
            "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.1"}],
        }

    def fetch_server_time(self) -> datetime:
        return datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)

    def with_now(self, moment: datetime) -> "_InMemorySource":
        return self

    def fetch_klines(self, interval: str, limit: int) -> list[Candle]:
        if interval == self._cfg.htf_interval:
            return self._htf[-limit:]
        if interval == self._cfg.mtf_interval:
            return self._mtf[-limit:]
        return self._ltf[-limit:]

    def fetch_current_price(self, *args, **kwargs) -> Decimal:
        return self._ltf[-1].close


def test_prepare_plan_resolves_execution_plan_and_validates_conflicts() -> None:
    """Memastikan prepare_plan menghasilkan ExecutionPlan terstruktur dan menolak konflik mode."""
    plan = prepare_plan(
        RunRequest(
            symbol="BTCUSDT",
            preset="intraday",
            validate_setup=True,
            unfilled=True,
            entry=60000.0,
            tp=62000.0,
            sl=59000.0,
        )
    )
    assert isinstance(plan, ExecutionPlan)
    assert plan.inferred_direction == "long"
    assert plan.resolved_order_status == "unfilled"
    assert plan.offline_mode is False

    with pytest.raises(ConfigError, match="Cannot specify both --candles-only and --validate-setup"):
        prepare_plan(RunRequest(symbol="BTCUSDT", candles_only=True, validate_setup=True))


def test_execute_plan_prompt_mode_in_memory() -> None:
    """Memastikan mode prompt berjalan penuh di memori via SourceFactory tanpa menyentuh disk."""
    plan = prepare_plan(
        RunRequest(
            symbol="BTCUSDT",
            htf_interval="1d",
            mtf_interval="4h",
            ltf_interval="1h",
            emit_qt_warning=False,
        )
    )
    out = execute_plan(plan, source_factory=lambda p, c, **kw: _InMemorySource(c))
    assert isinstance(out, PipelineOutput)
    assert out.mode == "prompt"
    assert "BTCUSDT" in out.text
    assert "**Konteks Waktu QT" in out.text


def test_execute_plan_validate_setup_mode_in_memory() -> None:
    """Memastikan mode validate_setup merender struktur & QT di memori via SourceFactory."""
    ltf_candles = load_csv_series(str(LTF_CSV), interval="1h").candles
    ref_close = float(ltf_candles[-1].close)
    plan = prepare_plan(
        RunRequest(
            symbol="BTCUSDT",
            validate_setup=True,
            unfilled=True,
            validate_interval="1h",
            validate_candles=40,
            entry=ref_close - 100.0,
            sl=ref_close - 300.0,
            tp=ref_close + 400.0,
        )
    )
    out = execute_plan(plan, source_factory=lambda p, c, **kw: _InMemorySource(c))
    assert out.mode == "validate_setup"
    assert "BTCUSDT" in out.text
    assert "**Konteks Waktu QT" in out.text
    assert "Konteks Struktur Pasar" in out.text


def test_execute_plan_review_mode_syncs_qt_and_offline_smt_and_exports_bridge(
    tmp_path: Path,
) -> None:
    """Memastikan mode candles_only menyinkronkan QT, offline --smt-csv, struktur, dan ekspor QT JSON."""
    export_path = tmp_path / "qt_state.json"
    plan = prepare_plan(
        RunRequest(
            symbol="BTCUSDT",
            htf_interval="1d",
            mtf_interval="4h",
            ltf_interval="1h",
            candles_only=True,
            review_interval="1h",
            review_candles=40,
            input_csv=str(LTF_CSV),
            htf_file=str(HTF_CSV),
            mtf_file=str(MTF_CSV),
            ltf_file=str(LTF_CSV),
            smt_pair="ETHUSDT",
            smt_csv=str(LTF_CSV),
            export_qt_json=str(export_path),
            credentials=ProviderCredentials(),
        )
    )
    info_logs: list[str] = []
    out = execute_plan(plan, info_callback=info_logs.append)
    assert out.mode == "candles_only"
    assert "**Konteks Waktu QT" in out.text
    assert "Korelasi SSMT (vs ETHUSDT · Offline CSV)" in out.text
    assert "Konteks Struktur Pasar" in out.text
    assert export_path.exists()
    assert str(export_path) in out.exported_qt_paths
    assert any("QT JSON state exported to" in m for m in info_logs)
