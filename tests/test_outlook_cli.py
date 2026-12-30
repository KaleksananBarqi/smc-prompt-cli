"""Unit tests untuk integrasi CLI, --dry-run, penamaan file output, dan wizard Outlook."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from click.testing import CliRunner

from smc_prompt import cli, config as cfg, interactive
from smc_prompt.output import make_output_path
from smc_prompt.request import RunRequest


def test_cli_outlook_dry_run_crypto_fx_and_single() -> None:
    runner = CliRunner()

    res_crypto = runner.invoke(cli.main, ["crypto", "--otl", "--dry-run"])
    assert res_crypto.exit_code == 0
    assert "mode=outlook" in res_crypto.output
    assert "target_label=CRYPTO" in res_crypto.output
    assert "symbols=BTCUSDT, ETHUSDT, SOLUSDT" in res_crypto.output
    assert "asset_class=CRYPTO_PERP" in res_crypto.output
    assert "flowstate_mcp=OPTIONAL" in res_crypto.output
    assert "horizon=daily" in res_crypto.output
    assert "provider=binance" in res_crypto.output
    assert "prompt_mode=payload-only" in res_crypto.output
    assert "render_candles=6/10" in res_crypto.output

    res_fx = runner.invoke(
        cli.main, ["fx", "--otl", "--horizon", "weekly", "--dry-run"]
    )
    assert res_fx.exit_code == 0
    assert "target_label=FX" in res_fx.output
    assert "symbols=EURUSD, GBPUSD, USDCHF" in res_fx.output
    assert "asset_class=FX" in res_fx.output
    assert "flowstate_mcp=NONE" in res_fx.output
    assert "horizon=weekly" in res_fx.output
    assert "provider=bitunix-cfd" in res_fx.output
    assert "htf_interval=1w (1W) mtf_interval=1d (Daily)" in res_fx.output

    res_single = runner.invoke(
        cli.main,
        ["BTCUSDT", "--otl", "--prompt-mode", "compact", "--dry-run"],
    )
    assert res_single.exit_code == 0
    assert "target_label=BTCUSDT" in res_single.output
    assert "prompt_mode=compact" in res_single.output


def test_cli_outlook_rejects_full_prompt_mode() -> None:
    runner = CliRunner()
    res = runner.invoke(
        cli.main,
        ["crypto", "--otl", "--prompt-mode", "full", "--dry-run"],
    )
    assert res.exit_code == 2
    assert "payload-only" in res.output


def test_outlook_output_filename_convention(tmp_path: Path) -> None:
    moment = datetime(2026, 12, 30, 12, 34, 56, tzinfo=timezone.utc)
    path_daily = make_output_path(
        "crypto",
        str(tmp_path),
        moment,
        is_outlook=True,
        outlook_horizon="daily",
    )
    assert path_daily.name == "CRYPTO-OUTLOOK-DAILY-2026-12-30-12-34-56-UTC.md"

    path_weekly = make_output_path(
        "BTCUSDT",
        str(tmp_path),
        moment,
        is_outlook=True,
        outlook_horizon="weekly",
    )
    assert path_weekly.name == "BTCUSDT-OUTLOOK-WEEKLY-2026-12-30-12-34-56-UTC.md"


def test_interactive_format_cli_command_outlook() -> None:
    req = RunRequest(
        symbol="crypto",
        outlook=True,
        horizon="weekly",
        prompt_mode=cfg.PROMPT_MODE_PAYLOAD_ONLY,
    )
    assert interactive.format_cli_command(req) == "smc-prompt CRYPTO --otl --horizon weekly"

    req_compact = RunRequest(
        symbol="BTCUSDT",
        outlook=True,
        horizon="daily",
        prompt_mode=cfg.PROMPT_MODE_COMPACT,
    )
    assert (
        interactive.format_cli_command(req_compact)
        == "smc-prompt BTCUSDT --otl --horizon daily --prompt-mode compact"
    )
