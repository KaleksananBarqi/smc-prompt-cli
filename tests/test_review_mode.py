"""Tests for post-trade review mode (--candles-only / --review).

Verifies:
  1. Statistical aggregation of candle sessions (highest, lowest, net change, range).
  2. Markdown rendering: presence of clean data & journal template, absence of prompt instructions.
  3. Output filename convention: TICKER-REVIEW-YYYY-MM-DD-HH-MM-SS-UTC.md.
  4. Integration through cli.run and Click CLI runner with offline CSV and mock feeds.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from click.testing import CliRunner

from smc_prompt import cli, config as cfg
from smc_prompt.errors import ConfigError
from smc_prompt.output import make_output_path
from smc_prompt.review_renderer import (
    TradeJournalSpec,
    compute_session_stats,
    render_review_markdown,
)
from smc_prompt.trade_plan import ExcursionResult
from tests.conftest import HTF_CSV, LTF_CSV, MTF_CSV, make_candle


def test_compute_session_stats_basic() -> None:
    candles = [
        make_candle(0, high="105", low="95", open_="100", close="102"),
        make_candle(1, high="110", low="101", open_="102", close="108"),
        make_candle(2, high="109", low="90", open_="108", close="92"),
    ]

    stats = compute_session_stats(candles)

    assert stats.candle_count == 3
    assert stats.first_open == Decimal("100")
    assert stats.last_close == Decimal("92")
    assert stats.net_change == Decimal("-8")
    assert stats.net_change_pct == Decimal("-8.0")
    assert stats.highest_price == Decimal("110")
    assert stats.highest_time == candles[1].open_time
    assert stats.lowest_price == Decimal("90")
    assert stats.lowest_time == candles[2].open_time
    assert stats.total_range == Decimal("20")


def test_compute_session_stats_empty_raises() -> None:
    with pytest.raises(ConfigError, match="no candles provided"):
        compute_session_stats([])


def test_render_review_markdown_content() -> None:
    candles = [
        make_candle(0, high="51000", low="49000", open_="50000", close="50500"),
        make_candle(1, high="52000", low="50200", open_="50500", close="51800"),
    ]

    md = render_review_markdown(
        symbol="BTCUSDT",
        interval="1h",
        candles=candles,
        provider_label="Binance",
        generated_at=datetime(2026, 9, 21, 10, 0, 0, tzinfo=timezone.utc),
    )

    # Must contain review header & session stats
    assert "# Post-Trade Review: BTCUSDT (1H)" in md
    assert "- **Symbol:** BTCUSDT" in md
    assert "- **Provider:** Binance" in md
    assert "- **Interval:** 1h (1H)" in md
    assert "- **Jumlah Candle:** 2 candle (closed)" in md
    assert "## Ringkasan Pergerakan Harga (Session Stats)" in md
    assert "- **Open Pertama:** 50000" in md
    assert "- **Close Terakhir:** 51800" in md
    assert "- **Harga Tertinggi (Highest):** 52000" in md
    assert "- **Harga Terendah (Lowest):** 49000" in md

    # Must contain journal checklist
    assert "## Catatan Jurnal & Evaluasi Trade" in md
    assert "- [ ] **Arah Posisi:** Long / Short" in md
    assert "- [ ] **Level Entry:**" in md

    # Must contain raw CSV table
    assert "## Data Candle Mentah (OHLCV)" in md
    assert "```csv" in md

    # Must NOT contain prompt instructions
    assert "Bertindaklah sebagai Senior ICT/SMC Trading Analyst" not in md
    assert "Liquidity Targeting" not in md
    assert "Trading Plan" not in md
    assert "[FAKTA]" not in md


def test_render_review_markdown_daily() -> None:
    candles = [
        make_candle(
            0,
            high="2500",
            low="2400",
            open_="2450",
            close="2480",
            step=timedelta(days=1),
        ),
    ]

    md = render_review_markdown(
        symbol="ETHUSDT",
        interval="1d",
        candles=candles,
        provider_label="Binance",
    )

    assert "(Daily)" in md
    assert "tanggal(UTC),open,high,low,close,volume" in md


def test_make_output_path_review_mode() -> None:
    moment = datetime(2026, 9, 21, 8, 30, 0, tzinfo=timezone.utc)
    path = make_output_path("BTCUSDT", "output", moment, is_review=True)

    assert path.name == "BTCUSDT-REVIEW-2026-09-21-08-30-00-UTC.md"


def test_cli_run_candles_only_offline(tmp_path: Path) -> None:
    res = cli.run(
        "BTCUSDT",
        candles_only=True,
        review_interval="1h",
        review_candles=15,
        input_csv=str(HTF_CSV),
        htf_file=str(HTF_CSV),
        mtf_file=str(MTF_CSV),
        ltf_file=str(LTF_CSV),
        output_dir=str(tmp_path),
    )

    assert res.output_path.endswith(".md")
    assert "-REVIEW-" in res.output_path
    output_file = Path(res.output_path)
    assert output_file.exists()

    content = output_file.read_text(encoding="utf-8")
    assert "# Post-Trade Review: BTCUSDT" in content
    assert "## Data Candle Mentah (OHLCV)" in content
    assert "Bertindaklah sebagai" not in content


def test_cli_run_dry_run_candles_only(capsys: pytest.CaptureFixture[str]) -> None:
    res = cli.run(
        "BTCUSDT",
        candles_only=True,
        review_interval="15m",
        review_candles=25,
        dry_run=True,
    )

    assert res.dry_run is True
    assert res.prompt == ""
    captured = capsys.readouterr()
    assert "DRY RUN — review mode" in captured.err
    assert "review_interval=15m" in captured.err
    assert "review_candles=25" in captured.err


def test_cli_runner_candles_only(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        cli.main,
        [
            "BTCUSDT",
            "--candles-only",
            "--review-interval",
            "1h",
            "--review-candles",
            "10",
            "--input-csv",
            str(HTF_CSV),
            "--output-dir",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 0
    created_files = list(tmp_path.glob("BTCUSDT-REVIEW-*.md"))
    assert len(created_files) == 1
    text = created_files[0].read_text(encoding="utf-8")
    assert "# Post-Trade Review: BTCUSDT (1H)" in text
    assert "Jumlah Candle:** 10 candle (closed)" in text


def test_validate_review_candles_bounds() -> None:
    with pytest.raises(ConfigError, match="must be >= 5"):
        cfg.validate_review_candles(4)

    with pytest.raises(ConfigError, match="must be <= 500"):
        cfg.validate_review_candles(501)

    assert cfg.validate_review_candles(30) == 30


def test_render_review_markdown_with_full_journal() -> None:
    candles = [
        make_candle(0, high="51000", low="49000", open_="50000", close="50500"),
        make_candle(1, high="52000", low="50200", open_="50500", close="51800"),
    ]
    journal = TradeJournalSpec(
        direction="long",
        entry_price=Decimal("50200"),
        sl_price=Decimal("49800"),
        tp_price=Decimal("51400"),
        outcome="Hit TP",
        notes="Reaksi sempurna di bullish FVG 1h, liquidity sell-side tersapu sebelum rally.",
    )

    md = render_review_markdown(
        symbol="BTCUSDT",
        interval="1h",
        candles=candles,
        provider_label="Binance",
        generated_at=datetime(2026, 9, 21, 10, 0, 0, tzinfo=timezone.utc),
        journal=journal,
    )

    assert "- [x] **Arah Posisi:** Long" in md
    assert "- [x] **Level Entry:** 50200.00" in md
    assert "- [x] **Stop Loss (SL):** 49800.00" in md
    assert "- [x] **Take Profit (TP):** 51400.00 (Planned R:R 1:3.00)" in md
    assert "- [x] **Hasil Akhir:** Hit TP" in md
    assert "- [x] **Evaluasi / Catatan:**" in md
    assert "> Reaksi sempurna di bullish FVG 1h" in md


def test_render_review_markdown_with_partial_journal() -> None:
    candles = [
        make_candle(0, high="51000", low="49000", open_="50000", close="50500"),
        make_candle(1, high="52000", low="50200", open_="50500", close="51800"),
    ]
    journal = TradeJournalSpec(
        direction="short",
        outcome="Hit SL",
    )

    md = render_review_markdown(
        symbol="BTCUSDT",
        interval="1h",
        candles=candles,
        provider_label="Binance",
        journal=journal,
    )

    assert "- [x] **Arah Posisi:** Short" in md
    assert "- [ ] **Level Entry:**" in md
    assert "- [ ] **Stop Loss (SL):**" in md
    assert "- [ ] **Take Profit (TP):**" in md
    assert "- [x] **Hasil Akhir:** Hit SL" in md
    assert "- [ ] **Evaluasi / Catatan:**" in md


def test_cli_review_mode_with_journal_flags(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        cli.main,
        [
            "BTCUSDT",
            "--candles-only",
            "--review-interval",
            "1h",
            "--review-candles",
            "10",
            "--direction",
            "long",
            "--entry",
            "50200",
            "--sl",
            "49800",
            "--tp",
            "51400",
            "--outcome",
            "Hit TP",
            "--notes",
            "Reaksi FVG mantap",
            "--input-csv",
            str(HTF_CSV),
            "--output-dir",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 0
    created_files = list(tmp_path.glob("BTCUSDT-REVIEW-*.md"))
    assert len(created_files) == 1
    text = created_files[0].read_text(encoding="utf-8")
    assert "- [x] **Arah Posisi:** Long" in text
    assert "- [x] **Level Entry:** 50200" in text
    assert "- [x] **Stop Loss (SL):** 49800" in text
    assert "- [x] **Take Profit (TP):** 51400" in text
    assert "- [x] **Hasil Akhir:** Hit TP" in text
    assert "- [x] **Evaluasi / Catatan:**" in text
    assert "> Reaksi FVG mantap" in text


def test_render_review_markdown_dual_entry_and_excursion() -> None:
    """Memverifikasi render review dengan dual-entry dan fakta ekskursi mekanis."""
    candles = [
        make_candle(0, high="102", low="99", open_="101", close="100"),
        make_candle(1, high="112", low="98", open_="100", close="111"),
    ]
    exc = ExcursionResult(
        mfe_price=Decimal("112.0"),
        mfe_points=Decimal("12.0"),
        mfe_r=Decimal("1.71"),
        mae_price=Decimal("98.0"),
        mae_points=Decimal("2.0"),
        mae_r=Decimal("0.29"),
        e1_filled=True,
        e2_filled=False,
        e1_fill_time=datetime(2026, 11, 6, 8, 0, tzinfo=timezone.utc),
        e2_fill_time=None,
        first_fill_time=datetime(2026, 11, 6, 8, 0, tzinfo=timezone.utc),
        first_fill_killzone="London Open Killzone (07:00-10:00 UTC)",
        first_touch_sequence=("tp1",),
        sl_touched=False,
        tp1_touched=True,
        tp2_touched=False,
    )
    journal = TradeJournalSpec(
        direction="long",
        entry_price=Decimal("100.0"),
        entry2_price=Decimal("95.0"),
        sl_price=Decimal("93.0"),
        tp_price=Decimal("110.0"),
        tp2_price=Decimal("120.0"),
        exit_price=Decimal("110.0"),
        outcome="Hit TP",
        filled_legs="e1",
        excursion=exc,
    )

    md = render_review_markdown(
        symbol="BTCUSDT",
        interval="1h",
        candles=candles,
        provider_label="Binance",
        journal=journal,
        structure_block="### Konteks Struktur Pasar Mock",
    )

    assert "Level Entry (Dual-Entry):** Entry 1 (Aggressive) = 100" in md
    assert "Entry 2 (Moderate) = 95" in md
    assert "Take Profit (TP1):** 110" in md
    assert "Take Profit (TP2 - Main DOL):** 120" in md
    assert "Fakta Ekskursi Harga Mekanis" in md
    assert "Maximum Favorable Excursion (MFE):** 112" in md
    assert "Maximum Adverse Excursion (MAE):** 98" in md
    assert "Urutan Sentuh Pertama (First-Touch):** TP1" in md
    assert "Konteks Struktur Pasar Mock" in md


def test_cli_review_mode_excursion_anchored_to_entry_not_exit(tmp_path: Path) -> None:
    """Memastikan MFE/MAE pada mode review dihitung dari entry, bukan dari exit_price."""
    res = cli.run(
        "BTCUSDT",
        candles_only=True,
        review_interval="1h",
        review_candles=15,
        direction="long",
        entry=60000.0,
        sl=59000.0,
        tp=63000.0,
        exit_price=62000.0,
        outcome="Cut Manual",
        input_csv=str(HTF_CSV),
        output_dir=str(tmp_path),
    )

    # Pada HTF_CSV, pastikan fakta ekskursi dirender dan Realized R dihitung dari entry 60000 (risk 1000) -> +2.00R
    assert "Realized: +2.00R | PnL: +2000.00 poin" in res.prompt
    assert "Fakta Ekskursi Harga Mekanis" in res.prompt


def test_review_renderer_includes_qt_and_smt_context() -> None:
    """Memastikan konteks QT (termasuk pada first_fill_killzone) dan SSMT muncul di review markdown."""
    candles = [
        make_candle(0, high="102", low="99", open_="101", close="100"),
        make_candle(1, high="112", low="98", open_="100", close="111"),
    ]
    exc = ExcursionResult(
        mfe_price=Decimal("112.0"),
        mfe_points=Decimal("12.0"),
        mfe_r=Decimal("1.71"),
        mae_price=Decimal("98.0"),
        mae_points=Decimal("2.0"),
        mae_r=Decimal("0.29"),
        e1_filled=True,
        e2_filled=False,
        e1_fill_time=datetime(2026, 12, 8, 13, 30, tzinfo=timezone.utc),
        e2_fill_time=None,
        first_fill_time=datetime(2026, 12, 8, 13, 30, tzinfo=timezone.utc),
        first_fill_killzone="New York Open Killzone (07:00-10:00 EST / 12:00-15:00 UTC)",
        first_touch_sequence=("tp1",),
        sl_touched=False,
        tp1_touched=True,
        tp2_touched=False,
    )
    journal = TradeJournalSpec(
        direction="long",
        entry_price=Decimal("100.0"),
        sl_price=Decimal("93.0"),
        tp_price=Decimal("110.0"),
        excursion=exc,
    )
    md = render_review_markdown(
        symbol="BTCUSDT",
        interval="15m",
        candles=candles,
        journal=journal,
        qt_context_block="- **Konteks Waktu QT (EST):** Daily Q3 (NY AM)",
        smt_context_line="- **Korelasi SSMT (vs ETHUSDT · Binance):** Bullish Normal Daily SSMT",
    )
    assert "QT: Daily Q3 (NY AM)" in md
    assert "**Konteks Waktu QT (EST):** Daily Q3 (NY AM)" in md
    assert "Korelasi SSMT (vs ETHUSDT · Binance)" in md

