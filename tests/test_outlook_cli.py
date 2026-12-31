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


def test_cli_outlook_state_dry_run_statuses_and_validation(tmp_path: Path) -> None:
    import json

    runner = CliRunner()

    # 1. File tidak ada -> graceful skip status missing.
    missing_path = tmp_path / "missing.json"
    res_missing = runner.invoke(
        cli.main,
        ["crypto", "--otl", "--dry-run", "--outlook-state", str(missing_path)],
    )
    assert res_missing.exit_code == 0
    assert f"outlook_state={missing_path} (missing)" in res_missing.output
    assert "WARN:" in res_missing.output

    # 2. File valid -> status ok.
    valid_path = tmp_path / "valid.json"
    valid_path.write_text(
        json.dumps(
            {
                "schema_version": "smc_outlook_state.v1",
                "target": "crypto",
                "horizon": "daily",
                "outlook_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "symbols": {},
            }
        ),
        encoding="utf-8",
    )
    res_ok = runner.invoke(
        cli.main,
        ["crypto", "--otl", "--dry-run", "--outlook-state", str(valid_path)],
    )
    assert res_ok.exit_code == 0
    assert f"outlook_state={valid_path} (ok)" in res_ok.output

    # 3. File kedaluwarsa -> status expired.
    expired_path = tmp_path / "expired.json"
    expired_path.write_text(
        json.dumps(
            {
                "schema_version": "smc_outlook_state.v1",
                "target": "crypto",
                "horizon": "daily",
                "outlook_at_utc": "2020-01-01T00:00:00Z",
                "expires_at_utc": "2020-01-02T00:00:00Z",
                "symbols": {},
            }
        ),
        encoding="utf-8",
    )
    res_exp = runner.invoke(
        cli.main,
        ["crypto", "--otl", "--dry-run", "--outlook-state", str(expired_path)],
    )
    assert res_exp.exit_code == 0
    assert f"outlook_state={expired_path} (expired)" in res_exp.output

    # 4. JSON rusak -> exit code 2 (ConfigError).
    bad_path = tmp_path / "bad.json"
    bad_path.write_text("{corrupt", encoding="utf-8")
    res_bad = runner.invoke(
        cli.main,
        ["crypto", "--otl", "--dry-run", "--outlook-state", str(bad_path)],
    )
    assert res_bad.exit_code == 2

    # 5. --outlook-state tanpa --outlook -> exit code 2.
    res_no_otl = runner.invoke(
        cli.main,
        ["BTCUSDT", "--dry-run", "--outlook-state", str(valid_path)],
    )
    assert res_no_otl.exit_code == 2
    assert "--outlook-state" in res_no_otl.output
