"""Unit tests for the interactive wizard and interactive CLI activation."""

from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from smc_prompt import cli, config as cfg, interactive
from smc_prompt.request import RunRequest, RunResult


def _make_capture_runner() -> tuple[list[RunRequest], object]:
    """Bangun runner tiruan untuk menangkap objek ``RunRequest`` dari wizard tanpa monkeypatch CLI."""

    captured: list[RunRequest] = []

    def _runner(req: RunRequest) -> RunResult:
        captured.append(req)
        return RunResult("", "", False, req.print_stdout, ())

    return captured, _runner


def test_cli_launches_interactive_when_no_symbol() -> None:
    runner = CliRunner()
    with patch("smc_prompt.interactive.run_interactive_wizard") as mock_wizard:
        result = runner.invoke(cli.main, [])
        assert result.exit_code == 0
        mock_wizard.assert_called_once()


def test_cli_launches_interactive_with_flag() -> None:
    runner = CliRunner()
    with patch("smc_prompt.interactive.run_interactive_wizard") as mock_wizard:
        result = runner.invoke(cli.main, ["-i"])
        assert result.exit_code == 0
        mock_wizard.assert_called_once()


def test_interactive_wizard_requires_runner_fail_fast() -> None:
    """Memanggil wizard tanpa runner harus gagal seketika sebelum berinteraksi dengan user."""
    from smc_prompt.errors import ConfigError

    with patch("click.prompt") as mock_prompt:
        with pytest.raises(ConfigError, match="Runner eksekusi wizard tidak tersedia"):
            interactive.run_interactive_wizard()
        mock_prompt.assert_not_called()


def test_interactive_wizard_default_run() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        # Step 1: Provider choice (1 -> binance)
        # Step 2: Symbol prompt (BTCUSDT)
        # Step 3: Action choice (1 -> prompt)
        mock_prompt.side_effect = [
            "1",         # Provider: Binance
            "BTCUSDT",   # Symbol
            "1",         # Action: SMC/ICT prompt
            "1",         # Step 4: Preset choice (1 -> intraday default)
            "1",         # Mode Korelasi SMT/SSMT (1 -> auto)
            "1",         # Step 5: Mode Prompt (1 -> full)
        ]
        # Step 5: Print stdout? (False)
        # Final: Execute? (True)
        mock_confirm.side_effect = [
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        req = captured[0]
        assert req.symbol == "BTCUSDT"
        assert req.provider == "binance"
        assert req.htf_interval == cfg.HTF_INTERVAL
        assert req.mtf_interval == cfg.MTF_INTERVAL
        assert req.ltf_interval == cfg.LTF_INTERVAL


def test_interactive_wizard_review_with_journal() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "1",         # Provider: Binance
            "BTCUSDT",   # Symbol
            "2",         # Action: Review Pasca-Trade
            "1",         # Arah: Long
            "65000",     # Level Entry
            "64500",     # Stop Loss
            "66500",     # Take Profit
            "1",         # Hasil: Hit TP
            "66500",     # Level Exit / Harga Hit (default TP, tekan Enter / konfirmasi)
            "Reaksi FVG mantap",  # Catatan
        ]
        mock_confirm.side_effect = [
            True,   # default review interval & candles
            True,   # fill journal?
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        req = captured[0]
        assert req.symbol == "BTCUSDT"
        assert req.candles_only is True
        assert req.direction == "long"
        assert req.entry == 65000.0
        assert req.sl == 64500.0
        assert req.tp == 66500.0
        assert req.outcome == "Hit TP"
        assert req.exit_price == 66500.0
        assert req.notes == "Reaksi FVG mantap"


def test_interactive_wizard_review_skip_journal() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "1",         # Provider: Binance
            "BTCUSDT",   # Symbol
            "2",         # Action: Review Pasca-Trade
        ]
        mock_confirm.side_effect = [
            True,   # default review interval & candles
            False,  # fill journal? (Skip)
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        req = captured[0]
        assert req.symbol == "BTCUSDT"
        assert req.candles_only is True
        assert req.direction is None
        assert req.entry is None
        assert req.sl is None
        assert req.tp is None
        assert req.outcome is None
        assert req.notes is None


def test_interactive_wizard_bitunix_selection() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "2",         # Provider: Bitunix
            "ETHUSDT",   # Symbol
            "1",         # Action: SMC/ICT prompt
            "1",         # Preset: Intraday
            "1",         # Mode SMT: auto
            "1",         # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        req = captured[0]
        assert req.symbol == "ETHUSDT"
        assert req.provider == "bitunix"


def test_interactive_wizard_abort_before_execution() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "1",
            "BTCUSDT",
            "1",
            "1",  # Preset: Intraday
            "1",  # Mode SMT: auto
            "1",  # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            False,  # print stdout
            False,  # Abort execute!
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert captured == []


def test_cli_dry_run_with_bitunix() -> None:
    runner = CliRunner()
    result = runner.invoke(cli.main, ["BTCUSDT", "--provider", "bitunix", "--dry-run"])
    assert result.exit_code == 0
    assert "provider=bitunix" in result.output


def test_cli_loads_dotenv_before_interactive() -> None:
    runner = CliRunner()
    with patch("smc_prompt.interactive.run_interactive_wizard") as mock_wizard, \
         patch("smc_prompt.cli._load_dotenv_or_warn") as mock_dotenv:
        result = runner.invoke(cli.main, [])
        assert result.exit_code == 0
        mock_dotenv.assert_called_once_with(None, no_dotenv=False)
        mock_wizard.assert_called_once()


def test_interactive_wizard_mexc_selection() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "3",         # Provider: MEXC
            "SOLUSDT",   # Symbol
            "1",         # Action: SMC/ICT prompt
            "1",         # Preset: Intraday
            "1",         # Mode SMT: auto
            "1",         # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        assert captured[0].symbol == "SOLUSDT"
        assert captured[0].provider == "mexc"


def test_interactive_wizard_gate_selection() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "4",         # Provider: Gate.io
            "DOGEUSDT",  # Symbol
            "1",         # Action: SMC/ICT prompt
            "1",         # Preset: Intraday
            "1",         # Mode SMT: auto
            "1",         # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        assert captured[0].symbol == "DOGEUSDT"
        assert captured[0].provider == "gate"


def test_interactive_wizard_twelvedata_with_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWELVEDATA_API_KEY", "mock-env-key")
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "5",         # Provider: Twelve Data
            "XAUUSD",    # Symbol
            "1",         # Action: SMC/ICT prompt
            "1",         # Preset: Intraday
            "1",         # Mode SMT: auto
            "1",         # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        assert captured[0].symbol == "XAUUSD"
        assert captured[0].provider == "twelvedata"
        assert captured[0].credentials.twelvedata_key is None


def test_interactive_wizard_twelvedata_prompts_when_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TWELVEDATA_API_KEY", raising=False)
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "5",               # Provider: Twelve Data
            "XAUUSD",          # Symbol
            "manual-td-key",   # Twelve Data API Key prompted manually
            "1",               # Action: SMC/ICT prompt
            "1",               # Preset: Intraday
            "1",               # Mode SMT: auto
            "1",               # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        assert captured[0].symbol == "XAUUSD"
        assert captured[0].provider == "twelvedata"
        assert captured[0].credentials.twelvedata_key == "manual-td-key"


def test_interactive_wizard_validate_mode_successful() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "1",         # Provider: Binance
            "BTCUSDT",   # Symbol
            "3",         # Action: Validasi Setup
            75993.8,     # Entry 1
            "76173.5",   # Entry 2
            75158.5,     # TP1
            "74909.4",   # TP2
            "76330.0",   # SL
            "1",         # Status: unfilled
            "1",         # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            True,   # default validate interval (15m, 50)
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        req = captured[0]
        assert req.symbol == "BTCUSDT"
        assert req.validate_setup is True
        assert req.entry == 75993.8
        assert req.entry2 == 76173.5
        assert req.tp == 75158.5
        assert req.tp2 == 74909.4
        assert req.sl == 76330.0
        assert req.order_status == "unfilled"


def test_interactive_wizard_validate_mode_retries_on_invalid_setup() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "1",         # Provider: Binance
            "BTCUSDT",   # Symbol
            "3",         # Action: Validasi Setup
            # Putaran 1 (invalid: SL 76330 < Entry 759938)
            759938.0,    # Entry 1 (typo)
            "",          # Entry 2 (skip)
            751585.0,    # TP1 (typo)
            "",          # TP2 (skip)
            "76330.0",   # SL
            # Putaran 2 (valid)
            75993.8,     # Entry 1
            "",          # Entry 2
            75158.5,     # TP1
            "",          # TP2
            "76330.0",   # SL
            "1",         # Status: unfilled
            "1",         # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            True,   # Masukkan ulang parameter setup? (retry = True)
            True,   # default validate interval (15m, 50)
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        assert captured[0].entry == 75993.8
        assert captured[0].tp == 75158.5
        assert captured[0].sl == 76330.0


def test_interactive_wizard_handles_smc_prompt_error() -> None:
    from smc_prompt.errors import ConfigError

    def _failing_runner(req: RunRequest) -> RunResult:
        raise ConfigError("Invalid test config")

    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "1",         # Provider: Binance
            "BTCUSDT",   # Symbol
            "1",         # Action: SMC/ICT prompt
            "1",         # Preset: Intraday
            "1",         # Mode SMT: auto
            "1",         # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            False,  # print stdout
            True,   # execute run
        ]

        with pytest.raises(SystemExit) as exc_info:
            interactive.run_interactive_wizard(runner=_failing_runner)
        assert exc_info.value.code == 2


def test_format_cli_command_scenarios() -> None:
    from smc_prompt.interactive import format_cli_command

    # 1. Default prompt mode
    cmd = format_cli_command("btcusdt")
    assert cmd == "smc-prompt BTCUSDT"

    # 2. Prompt mode dengan custom timeframe dan provider
    cmd_custom = format_cli_command(
        "ethusdt",
        provider="bitunix",
        htf_interval="1w",
        mtf_interval="1d",
        ltf_interval="4h",
        swing_lookback=7,
        print_stdout=True,
    )
    assert cmd_custom == (
        "smc-prompt ETHUSDT --provider bitunix --htf-interval 1w "
        "--mtf-interval 1d --ltf-interval 4h --swing-lookback 7 --stdout"
    )

    # 3. CSV provider
    cmd_csv = format_cli_command("solusdt", provider="csv", input_csv="/tmp/sol.csv")
    assert cmd_csv == "smc-prompt SOLUSDT --input-csv /tmp/sol.csv"

    # 4. Review mode dengan dual-entry dan exit
    cmd_review = format_cli_command(
        "btcusdt",
        action="review",
        review_interval="15m",
        review_candles=100,
        review_direction="long",
        review_entry=65000.0,
        review_entry2=64800.0,
        review_sl=64000.0,
        review_tp=67000.0,
        review_tp2=68000.0,
        review_outcome="Hit TP",
        review_exit=67000.0,
        review_notes='Sweep liquidity "Asia low"',
    )
    assert "--candles-only" in cmd_review
    assert "--review-interval 15m" in cmd_review
    assert "--review-candles 100" in cmd_review
    assert "--direction long" in cmd_review
    assert "--entry 65000.0" in cmd_review
    assert "--entry2 64800.0" in cmd_review
    assert "--sl 64000.0" in cmd_review
    assert "--tp 67000.0" in cmd_review
    assert "--tp2 68000.0" in cmd_review
    assert '--outcome "Hit TP"' in cmd_review
    assert "--exit 67000.0" in cmd_review
    assert r'--notes "Sweep liquidity \"Asia low\""' in cmd_review

    # 5. Validate mode dengan dual entry dan status
    cmd_val = format_cli_command(
        "btcusdt",
        action="validate",
        entry_price=65000.0,
        entry2_price=64800.0,
        tp_price=67000.0,
        tp2_price=68000.0,
        sl_price=64000.0,
        order_status="unfilled",
        validate_interval="5m",
        validate_candles=40,
    )
    assert "--validate-setup" in cmd_val
    assert "--entry 65000.0" in cmd_val
    assert "--entry2 64800.0" in cmd_val
    assert "--tp 67000.0" in cmd_val
    assert "--tp2 68000.0" in cmd_val
    assert "--sl 64000.0" in cmd_val
    assert "--unfilled" in cmd_val
    assert "--validate-interval 5m" in cmd_val
    assert "--validate-candles 40" in cmd_val


def test_interactive_wizard_review_dual_entry_support() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "1",                 # Provider: Binance
            "BTCUSDT",           # Symbol
            "2",                 # Action: Review
            "1",                 # Arah: Long
            "65000, 64800",      # Level Entry (dual entry)
            "64000",             # Stop Loss
            "67000, 68000",      # Take Profit (dual TP)
            "1",                 # Hasil: Hit TP
            "67000",             # Exit level
            "Catatan review",    # Notes
        ]
        mock_confirm.side_effect = [
            True,   # default review interval & candles
            True,   # fill journal?
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        req = captured[0]
        assert req.entry == 65000.0
        assert req.entry2 == 64800.0
        assert req.tp == 67000.0
        assert req.tp2 == 68000.0
        assert req.sl == 64000.0
        assert req.direction == "long"


def test_interactive_wizard_preset_sniper_selection() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "1",         # Provider: Binance
            "BTCUSDT",   # Symbol
            "1",         # Action: SMC/ICT prompt
            "2",         # Preset: 2 (sniper -> 4h / 1h / 5m)
            "1",         # Mode SMT: auto
            "1",         # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        req = captured[0]
        assert req.symbol == "BTCUSDT"
        assert req.preset == "sniper"
        assert req.htf_interval == "4h"
        assert req.mtf_interval == "1h"
        assert req.ltf_interval == "5m"


def test_interactive_wizard_custom_timeframe_selection() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:

        mock_prompt.side_effect = [
            "1",         # Provider: Binance
            "BTCUSDT",   # Symbol
            "1",         # Action: SMC/ICT prompt
            "6",         # Preset: 6 (custom)
            "1w",        # HTF
            "1d",        # MTF
            "4h",        # LTF
            "7",         # Swing lookback
            "1",         # Mode SMT: auto
            "1",         # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]
        assert len(captured) == 1
        req = captured[0]
        assert req.symbol == "BTCUSDT"
        assert req.preset is None
        assert req.htf_interval == "1w"
        assert req.mtf_interval == "1d"
        assert req.ltf_interval == "4h"
        assert req.swing_lookback == 7


def test_format_cli_command_with_presets() -> None:
    from smc_prompt.interactive import format_cli_command

    # Default preset (intraday) tidak menambahkan flag --preset
    cmd_default = format_cli_command("BTCUSDT", preset="intraday")
    assert cmd_default == "smc-prompt BTCUSDT"

    # Non-default preset menambahkan --preset <nama>
    cmd_sniper = format_cli_command(
        "BTCUSDT",
        preset="sniper",
        htf_interval="4h",
        mtf_interval="1h",
        ltf_interval="5m",
    )
    assert cmd_sniper == "smc-prompt BTCUSDT --preset sniper"

    # Preset dengan interval yang di-override
    cmd_override = format_cli_command(
        "BTCUSDT",
        preset="sniper",
        htf_interval="4h",
        mtf_interval="1h",
        ltf_interval="15m",
    )
    assert cmd_override == "smc-prompt BTCUSDT --preset sniper --ltf-interval 15m"


def test_cli_preset_flags_dry_run() -> None:
    runner = CliRunner()

    # 1. Default (tanpa flag): 1d, 1h, 15m
    res_def = runner.invoke(cli.main, ["BTCUSDT", "--dry-run"])
    assert res_def.exit_code == 0
    assert "htf_interval=1d" in res_def.output
    assert "mtf_interval=1h" in res_def.output
    assert "ltf_interval=15m" in res_def.output

    # 2. Preset sniper: 4h, 1h, 5m
    res_sniper = runner.invoke(cli.main, ["BTCUSDT", "--preset", "sniper", "--dry-run"])
    assert res_sniper.exit_code == 0
    assert "htf_interval=4h" in res_sniper.output
    assert "mtf_interval=1h" in res_sniper.output
    assert "ltf_interval=5m" in res_sniper.output

    # 3. Preset swing: 1d, 4h, 1h
    res_swing = runner.invoke(cli.main, ["BTCUSDT", "--preset", "swing", "--dry-run"])
    assert res_swing.exit_code == 0
    assert "htf_interval=1d" in res_swing.output
    assert "mtf_interval=4h" in res_swing.output
    assert "ltf_interval=1h" in res_swing.output

    # 4. Preset scalp: 1h, 15m, 5m
    res_scalp = runner.invoke(cli.main, ["BTCUSDT", "--preset", "scalp", "--dry-run"])
    assert res_scalp.exit_code == 0
    assert "htf_interval=1h" in res_scalp.output
    assert "mtf_interval=15m" in res_scalp.output
    assert "ltf_interval=5m" in res_scalp.output

    # 5. Preset sniper dengan override --ltf-interval 15m
    res_override = runner.invoke(cli.main, ["BTCUSDT", "--preset", "sniper", "--ltf-interval", "15m", "--dry-run"])
    assert res_override.exit_code == 0
    assert "htf_interval=4h" in res_override.output
    assert "mtf_interval=1h" in res_override.output
    assert "ltf_interval=15m" in res_override.output

    # 6. Alias --style
    res_style = runner.invoke(cli.main, ["BTCUSDT", "--style", "balanced", "--dry-run"])
    assert res_style.exit_code == 0
    assert "htf_interval=4h" in res_style.output
    assert "mtf_interval=1h" in res_style.output
    assert "ltf_interval=15m" in res_style.output


def _make_fixed_datetime(fixed_utc):
    """Bangun kelas ``datetime`` tiruan yang mengembalikan waktu tetap untuk test Wizard."""
    from datetime import datetime

    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return fixed_utc if tz is None else fixed_utc.astimezone(tz)

    return _FixedDatetime


def test_interactive_wizard_shows_qt_badges_and_hours_in_menu(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from datetime import datetime, timezone

    # Q1 Asia Senin (23:00 EST / 11:00 WIB -> 12:00 WITA): sniper WARN, intraday INFO
    fixed_utc = datetime(2026, 12, 7, 4, 0, tzinfo=timezone.utc)
    captured, fake_runner = _make_capture_runner()

    with patch("smc_prompt.interactive.datetime", _make_fixed_datetime(fixed_utc)), \
         patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:
        mock_prompt.side_effect = [
            "1",        # Provider: Binance
            "BTCUSDT",  # Symbol
            "1",        # Action: prompt
            "2",        # Preset: sniper (WARN saat Q1 Asia)
            "1",        # Mode SMT: auto
            "1",        # Mode Prompt: full
        ]
        mock_confirm.side_effect = [False, False]  # stdout=False, abort execute
        interactive.run_interactive_wizard(local_tz="Asia/Makassar", runner=fake_runner)  # type: ignore[arg-type]
        assert captured == []

    captured = capsys.readouterr().out
    # Menu sebelum memilih memuat badge live dan jam WITA
    assert "[INFO]" in captured
    assert "[WARN]" in captured
    assert "Jam pas (WITA): 14:31, 20:31, 22:01" in captured
    # Kotak assessment sesudah memilih sniper memuat jam pas, terdekat, dan alternatif
    assert "Jam pas SNIPER (WITA): 14:31, 20:31, 22:01" in captured
    assert "Terdekat:" in captured
    assert "Alternatif saat ini" in captured


def test_interactive_wizard_csv_hides_live_badges_and_custom_stays_plain(
    tmp_path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from datetime import datetime, timezone

    csv_file = tmp_path / "sample.csv"
    csv_file.write_text("open_time,open,high,low,close,volume\n", encoding="utf-8")
    fixed_utc = datetime(2026, 12, 7, 4, 0, tzinfo=timezone.utc)
    captured, fake_runner = _make_capture_runner()

    with patch("smc_prompt.interactive.datetime", _make_fixed_datetime(fixed_utc)), \
         patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:
        mock_prompt.side_effect = [
            "9",              # Provider: csv
            str(csv_file),    # Path CSV
            "BTCUSDT",        # Symbol label
            "1",              # Action: prompt
            "6",              # Preset: custom
            "1w",             # HTF
            "1d",             # MTF
            "4h",             # LTF
            "5",              # Swing lookback
            "1",              # Mode Prompt: full
        ]
        mock_confirm.side_effect = [False, False]  # stdout=False, abort execute
        interactive.run_interactive_wizard(local_tz="Asia/Jakarta", runner=fake_runner)  # type: ignore[arg-type]
        assert captured == []

    captured = capsys.readouterr().out
    # Mode CSV tetap tampilkan jam pas referensi, tanpa badge live [IDEAL]/[INFO]/[WARN]
    assert "Jam pas (WIB): 13:31, 19:31, 21:01" in captured
    assert "[IDEAL]" not in captured
    assert "[WARN]" not in captured
    assert "[INFO]" not in captured
    assert "6. custom - Kustom Timeframe - Tentukan HTF, MTF, dan LTF sendiri" in captured


class _FakeWizardIO:
    """Adapter in-memory untuk menguji WizardIO seam tanpa monkeypatch global click."""

    def __init__(self, *, prompts: list[object], confirms: list[bool]) -> None:
        self._prompts = iter(prompts)
        self._confirms = iter(confirms)
        self.lines: list[str] = []

    def prompt(self, text: object, **kwargs: object) -> object:
        return next(self._prompts)

    def confirm(self, text: object, **kwargs: object) -> bool:
        return next(self._confirms)

    def echo(self, message: object = "", **kwargs: object) -> None:
        self.lines.append(str(message))

    def secho(self, message: object = "", **kwargs: object) -> None:
        self.lines.append(str(message))

    def style(self, text: str, **kwargs: object) -> str:
        return text


def test_interactive_wizard_via_injected_wizard_io_seam() -> None:
    """Memastikan wizard dapat diuji bersih melalui adapter WizardIO tanpa patch click."""
    captured, fake_runner = _make_capture_runner()
    fake_io = _FakeWizardIO(
        prompts=[
            "2",          # Provider: bitunix
            "ETHUSDT",    # Symbol
            "3",          # Action: validate
            "3400",       # Entry1
            "3350",       # Entry2
            "3600",       # TP1
            "",           # TP2
            "3300",       # SL
            "2",          # Order status: partial
            "1",          # Mode Prompt: full
        ],
        confirms=[
            True,   # interval validate default
            True,   # stdout=True
            True,   # execute=True
        ],
    )
    interactive.run_interactive_wizard(
        local_tz="Asia/Jakarta",
        runner=fake_runner,  # type: ignore[arg-type]
        io=fake_io,
    )
    assert len(captured) == 1
    req = captured[0]
    assert req.provider == cfg.PROVIDER_BITUNIX
    assert req.symbol == "ETHUSDT"
    assert req.validate_setup is True
    assert req.entry == 3400.0
    assert req.entry2 == 3350.0
    assert req.order_status == "partial"
    assert req.print_stdout is True
    assert any("RINGKASAN PENGATURAN" in line for line in fake_io.lines)


@pytest.mark.parametrize(
    ("smt_choice", "extra_prompts", "extra_confirms", "expected"),
    [
        ("1", [], [], (False, None, False, False)),
        ("2", [], [], (True, None, False, False)),
        ("3", ["GBPUSD,DXY"], [True], (False, "GBPUSD,DXY", True, False)),
        ("3", ["GBPUSD"], [False], (False, "GBPUSD", False, False)),
        ("4", [], [], (False, None, False, True)),
    ],
)
def test_interactive_wizard_smt_mode_options(
    smt_choice: str,
    extra_prompts: list[object],
    extra_confirms: list[bool],
    expected: tuple[bool, str | None, bool, bool],
) -> None:
    """Memastikan pilihan mode SMT/SSMT pada alur prompt live dipetakan tepat ke RunRequest."""
    captured, fake_runner = _make_capture_runner()
    fake_io = _FakeWizardIO(
        prompts=["1", "BTCUSDT", "1", "1", smt_choice, *extra_prompts, "1"],
        confirms=[*extra_confirms, False, True],
    )
    interactive.run_interactive_wizard(
        local_tz="Asia/Jakarta",
        runner=fake_runner,  # type: ignore[arg-type]
        io=fake_io,
    )
    assert len(captured) == 1
    req = captured[0]
    assert (req.smt_triad, req.smt_pair, req.smt_inverse, req.no_smt) == expected


def test_format_cli_command_with_smt_options() -> None:
    assert "--smt-triad" in interactive.format_cli_command(RunRequest(symbol="EURUSD", provider="mt5", smt_triad=True))
    custom_cmd = interactive.format_cli_command(
        RunRequest(symbol="EURUSD", provider="mt5", smt_pair="GBPUSD,DXY", smt_inverse=True)
    )
    assert "--smt-pair GBPUSD,DXY" in custom_cmd
    assert "--smt-inverse" in custom_cmd
    assert "--no-smt" in interactive.format_cli_command(RunRequest(symbol="BTCUSDT", no_smt=True))


def test_interactive_wizard_bitunix_cfd_no_api_key_prompt() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:
        mock_prompt.side_effect = [
            "8",         # Provider: bitunix-cfd
            "EURUSD",    # Symbol
            "1",         # Action: SMC/ICT prompt
            "1",         # Preset: Intraday
            "1",         # Mode SMT: auto
            "1",         # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(runner=fake_runner)  # type: ignore[arg-type]

    assert len(captured) == 1
    assert captured[0].provider == cfg.PROVIDER_BITUNIX_CFD
    assert captured[0].symbol == "EURUSD"
    assert captured[0].credentials.twelvedata_key is None
    assert captured[0].credentials.oanda_token is None


@pytest.mark.parametrize(
    "args",
    [
        ["--output-dir", "/tmp/custom-out"],
        ["-i", "--output-dir", "/tmp/custom-out"],
    ],
)
def test_cli_forwards_output_dir_to_interactive_wizard(args: list[str]) -> None:
    runner = CliRunner()
    with patch("smc_prompt.interactive.run_interactive_wizard") as mock_wizard:
        result = runner.invoke(cli.main, args)
        assert result.exit_code == 0
        mock_wizard.assert_called_once()
        assert mock_wizard.call_args.kwargs["output_dir"] == "/tmp/custom-out"


def test_interactive_wizard_respects_output_dir() -> None:
    captured, fake_runner = _make_capture_runner()
    with patch("click.prompt") as mock_prompt, \
         patch("click.confirm") as mock_confirm:
        mock_prompt.side_effect = [
            "1",         # Provider: Binance
            "BTCUSDT",   # Symbol
            "1",         # Action: SMC/ICT prompt
            "1",         # Preset: Intraday
            "1",         # Mode Korelasi SMT/SSMT: auto
            "1",         # Mode Prompt: full
        ]
        mock_confirm.side_effect = [
            False,  # print stdout
            True,   # execute run
        ]

        interactive.run_interactive_wizard(
            output_dir="/tmp/custom-out",
            runner=fake_runner,  # type: ignore[arg-type]
        )

    assert len(captured) == 1
    assert captured[0].output_dir == "/tmp/custom-out"


@pytest.mark.parametrize(
    ("mode_choice", "expected_mode"),
    [("2", "compact"), ("3", "payload-only")],
)
def test_interactive_wizard_prompt_mode_selection_and_size_summary(
    mode_choice: str,
    expected_mode: str,
) -> None:
    """Memastikan pilihan mode prompt di wizard diteruskan & estimasi ukuran tercetak."""
    captured: list[RunRequest] = []

    def _runner(req: RunRequest) -> RunResult:
        captured.append(req)
        return RunResult("A" * 4000, "", False, req.print_stdout, ())

    fake_io = _FakeWizardIO(
        prompts=["1", "BTCUSDT", "1", "1", "1", mode_choice],
        confirms=[False, True],
    )
    interactive.run_interactive_wizard(
        local_tz="Asia/Jakarta",
        runner=_runner,
        io=fake_io,
    )
    assert len(captured) == 1
    assert captured[0].prompt_mode == expected_mode
    assert any(f"Mode Prompt    : {expected_mode}" in line for line in fake_io.lines)
    assert any("Ukuran output: 4,000 bytes (~1,000 token" in line for line in fake_io.lines)


def test_format_cli_command_with_prompt_mode() -> None:
    assert "--prompt-mode" not in interactive.format_cli_command(
        RunRequest(symbol="BTCUSDT", prompt_mode="full")
    )
    assert "--prompt-mode compact" in interactive.format_cli_command(
        RunRequest(symbol="BTCUSDT", prompt_mode="compact")
    )
    assert "--prompt-mode payload-only" in interactive.format_cli_command(
        RunRequest(symbol="BTCUSDT", prompt_mode="payload-only")
    )
    # Review mode tidak menambahkan --prompt-mode.
    assert "--prompt-mode" not in interactive.format_cli_command(
        RunRequest(symbol="BTCUSDT", candles_only=True, prompt_mode="compact")
    )
