"""Unit tests untuk renderer Outlook, graceful degradation, dan parity skill smc-outlook."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from smc_prompt import cli, config as cfg
from smc_prompt.errors import SymbolNotFoundError
from smc_prompt.models import Candle
from smc_prompt.outlook_pipeline import acquire_outlook_basket, render_outlook_prompt
from smc_prompt.pipeline import prepare_plan
from smc_prompt.request import RunRequest
from smc_prompt.skill_exporter import export_skill_file, render_outlook_skill

REPO_ROOT = Path(__file__).resolve().parent.parent
INTEGRATION_OUTLOOK_SKILL_PATH = (
    REPO_ROOT / "integrations" / "skill" / "smc-outlook" / "SKILL.md"
)


def _make_candles(count: int, *, interval_minutes: int, base: float, drift: float = 1.0) -> list[Candle]:
    import math

    start = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    candles: list[Candle] = []
    for idx in range(count):
        open_t = start + timedelta(minutes=idx * interval_minutes)
        close_t = open_t + timedelta(minutes=interval_minutes)
        # Gelombang zigzag dengan variasi wick agar puncak/lembah Williams Fractal (N=5) tegas & unik.
        mid = base + math.sin(idx * 0.45) * (drift * 16.0) + idx * (drift * 0.15)
        body = drift * (1.2 if (idx % 2 == 0) else -1.0)
        o = Decimal(f"{mid - body * 0.5:.2f}")
        c = Decimal(f"{mid + body * 0.5:.2f}")
        wick_up = Decimal(f"{abs(drift) * (1.2 + (idx % 3) * 0.35):.2f}")
        wick_dn = Decimal(f"{abs(drift) * (1.1 + ((idx + 1) % 3) * 0.35):.2f}")
        h = max(o, c) + wick_up
        lo = min(o, c) - wick_dn
        candles.append(
            Candle(
                open_time=open_t,
                close_time=close_t,
                open=o,
                high=h,
                low=lo,
                close=c,
                volume=Decimal(f"{1000 + idx * 10}"),
                is_closed=True,
            )
        )
    return candles


class _FakeOutlookFetcher:
    def __init__(self, symbol: str, *, fail: bool = False) -> None:
        self.symbol = symbol
        self.fail = fail
        self._now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)

    def validate_symbol(self) -> dict[str, Any]:
        if self.fail:
            raise SymbolNotFoundError(f"Symbol {self.symbol} not found")
        return {"symbol": self.symbol, "status": "TRADING", "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.01"}]}

    def fetch_server_time(self) -> datetime:
        return self._now

    def with_now(self, moment: datetime) -> "_FakeOutlookFetcher":
        self._now = moment
        return self

    def fetch_klines(self, interval: str, limit: int) -> list[Candle]:
        mins = 1440 if interval == "1d" else (10080 if interval == "1w" else 60)
        base = 90000.0 if "BTC" in self.symbol else (3000.0 if "ETH" in self.symbol else 180.0)
        drift = 250.0 if "BTC" in self.symbol else (15.0 if "ETH" in self.symbol else 1.5)
        return _make_candles(limit, interval_minutes=mins, base=base, drift=drift)

    def fetch_current_price(self, reference_candle: Candle | None = None, tolerance: Decimal | None = None) -> Decimal:
        if reference_candle is not None:
            return reference_candle.close
        return Decimal("90000.00")


def test_acquire_and_render_outlook_payload_only_and_compact() -> None:
    def _factory(provider_name: str, active_config: cfg.Config, **kwargs: Any) -> Any:
        return _FakeOutlookFetcher(active_config.symbol)

    plan = prepare_plan(RunRequest(symbol="crypto", outlook=True, horizon="daily"))
    assert plan.outlook_target is not None
    snapshot = acquire_outlook_basket(
        plan.outlook_target,
        plan.config,
        request=plan.request,
        horizon="daily",
        source_factory=_factory,
    )
    assert len(snapshot.symbols) == 3
    assert snapshot.failed_symbols == ()
    assert snapshot.basket_smt_block.startswith("- Cross-Asset SSMT Basket")

    text = render_outlook_prompt(snapshot, plan.config)
    expected_header = (
        f"> Protocol: {cfg.OUTLOOK_PROTOCOL_VERSION} | Mode: OUTLOOK | "
        f"Horizon: DAILY | Asset-Class: CRYPTO_PERP | FlowState-MCP: OPTIONAL"
    )
    assert text.startswith(expected_header)
    assert "### HTF (Daily)" in text
    assert "### MTF (1H)" in text
    assert "### LTF (" not in text
    assert "CSV (6c," in text
    assert "CSV (10c," in text
    assert "## BTCUSDT" in text
    assert "## ETHUSDT" in text
    assert "## SOLUSDT" in text
    assert "## FAILED_SYMBOLS" not in text
    assert "\r" not in text
    assert text.endswith("\n") and not text.endswith("\n\n")

    # Mode compact memuat instruksi 5 bagian + pagar anti-setup + FlowState MCP.
    plan_compact = prepare_plan(
        RunRequest(symbol="crypto", outlook=True, horizon="weekly", prompt_mode="compact")
    )
    snap_weekly = acquire_outlook_basket(
        plan_compact.outlook_target,  # type: ignore[arg-type]
        plan_compact.config,
        request=plan_compact.request,
        horizon="weekly",
        source_factory=_factory,
    )
    compact_text = render_outlook_prompt(snap_weekly, plan_compact.config)
    assert "5 Bagian Output Wajib" in compact_text
    assert "DILARANG KERAS" in compact_text
    assert "FlowState-MCP (OPTIONAL):" in compact_text
    assert "window: 24h" in compact_text
    assert "Horizon: WEEKLY" in compact_text


def test_outlook_graceful_degradation_and_all_fail() -> None:
    def _partial_fail(provider_name: str, active_config: cfg.Config, **kwargs: Any) -> Any:
        return _FakeOutlookFetcher(
            active_config.symbol, fail=(active_config.symbol == "SOLUSDT")
        )

    plan = prepare_plan(RunRequest(symbol="crypto", outlook=True, horizon="daily"))
    assert plan.outlook_target is not None
    snapshot = acquire_outlook_basket(
        plan.outlook_target,
        plan.config,
        request=plan.request,
        horizon="daily",
        source_factory=_partial_fail,
    )
    assert [s.symbol for s in snapshot.symbols] == ["BTCUSDT", "ETHUSDT"]
    assert len(snapshot.failed_symbols) == 1
    assert snapshot.failed_symbols[0][0] == "SOLUSDT"
    text = render_outlook_prompt(snapshot, plan.config)
    assert "## FAILED_SYMBOLS" in text
    assert "- SOLUSDT:" in text

    # Jika seluruh simbol gagal, lempar error aslinya.
    def _all_fail(provider_name: str, active_config: cfg.Config, **kwargs: Any) -> Any:
        return _FakeOutlookFetcher(active_config.symbol, fail=True)

    with pytest.raises(SymbolNotFoundError):
        acquire_outlook_basket(
            plan.outlook_target,
            plan.config,
            request=plan.request,
            horizon="daily",
            source_factory=_all_fail,
        )


def test_outlook_skill_artifact_parity_and_export(tmp_path: Path) -> None:
    assert INTEGRATION_OUTLOOK_SKILL_PATH.is_file()
    rendered = render_outlook_skill(include_frontmatter=True)
    assert rendered.startswith("---\nname: smc-outlook\n")
    assert cfg.OUTLOOK_PROTOCOL_VERSION in rendered
    assert "FlowState-MCP: OPTIONAL|NONE" in rendered
    assert "LARANGAN KERAS" in rendered
    assert "5 Bagian Output Wajib" in rendered
    assert INTEGRATION_OUTLOOK_SKILL_PATH.read_text(encoding="utf-8") == rendered

    no_fm = render_outlook_skill(include_frontmatter=False)
    assert not no_fm.startswith("---")
    assert no_fm.startswith(
        f"# SMC & Quarterly Theory Market Outlook Analyst (Protocol: {cfg.OUTLOOK_PROTOCOL_VERSION})"
    )

    runner = CliRunner()
    target = tmp_path / "smc-outlook" / "SKILL.md"
    res = runner.invoke(cli.main, ["--export-skill", str(target), "--outlook"])
    assert res.exit_code == 0
    assert target.read_text(encoding="utf-8") == rendered

    res_stdout = runner.invoke(
        cli.main, ["--export-skill", "--outlook", "--no-frontmatter", "--stdout"]
    )
    assert res_stdout.exit_code == 0
    assert res_stdout.output == no_fm

    written = export_skill_file(f"{tmp_path / 'dir_out'}/", include_frontmatter=True, skill_kind="outlook")
    assert written == tmp_path / "dir_out" / "SKILL.md"
    assert written.read_text(encoding="utf-8") == rendered
