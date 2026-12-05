"""Unit & integration test untuk panduan waktu Quarterly Theory dan warning CLI."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from smc_prompt import cli, config as cfg
from smc_prompt.market_acquisition import MarketSnapshot
from smc_prompt.quarterly_theory import (
    describe_qt_moment,
    evaluate_qt_timing,
    format_qt_cli_warning,
    resolve_local_timezone,
)

from .conftest import HTF_CSV, LTF_CSV, MTF_CSV, make_candle


def test_dst_winter_vs_summer_conversion(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(cfg.ENV_LOCAL_TZ, raising=False)

    # Winter: 2026-12-04 14:15 UTC = 09:15 EST = 21:15 WIB (Best NY 90m + NY Open window)
    winter_utc = datetime(2026, 12, 4, 14, 15, tzinfo=timezone.utc)
    snap_w, warn_w = describe_qt_moment(winter_utc)
    assert warn_w is None
    assert snap_w.ny_tz_abbr == "EST"
    assert snap_w.season_label == "Winter (EST, UTC-5)"
    assert snap_w.ny_time.hour == 9 and snap_w.ny_time.minute == 15
    assert snap_w.local_tz_abbr == "WIB"
    assert snap_w.local_time.hour == 21 and snap_w.local_time.minute == 15
    assert snap_w.daily_quarter == "Q3"
    assert snap_w.daily_session == "NY AM"
    assert snap_w.cycle_90m_quarter == "Q3"
    assert snap_w.is_best_ny_90m is True
    assert snap_w.macro_window is None

    # Summer: 2026-07-08 13:50 UTC = 09:50 EDT = 20:50 WIB (Macro Window 09:45-10:15 NY)
    summer_utc = datetime(2026, 7, 8, 13, 50, tzinfo=timezone.utc)
    snap_s, warn_s = describe_qt_moment(summer_utc)
    assert warn_s is None
    assert snap_s.ny_tz_abbr == "EDT"
    assert snap_s.season_label == "Summer (EDT, UTC-4)"
    assert snap_s.ny_time.hour == 9 and snap_s.ny_time.minute == 50
    assert snap_s.local_time.hour == 20 and snap_s.local_time.minute == 50
    assert snap_s.daily_quarter == "Q3"
    assert snap_s.cycle_90m_quarter == "Q3"
    assert snap_s.macro_window == "09:45–10:15 NY"


def test_resolve_local_timezone_precedence_and_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(cfg.ENV_LOCAL_TZ, raising=False)
    zone, name, warn = resolve_local_timezone()
    assert name == "Asia/Jakarta"
    assert warn is None

    monkeypatch.setenv(cfg.ENV_LOCAL_TZ, "Asia/Makassar")
    _, name_env, warn_env = resolve_local_timezone()
    assert name_env == "Asia/Makassar"
    assert warn_env is None

    # Flag override mengalahkan env
    _, name_flag, warn_flag = resolve_local_timezone("UTC")
    assert name_flag == "UTC"
    assert warn_flag is None

    # Invalid TZ jatuh ke default WIB dengan warning
    _, name_bad, warn_bad = resolve_local_timezone("Mars/Phobos")
    assert name_bad == "Asia/Jakarta"
    assert warn_bad is not None and "Mars/Phobos" in warn_bad


def test_qt_matrix_scalp_and_sniper(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(cfg.ENV_LOCAL_TZ, raising=False)

    # Q1 Asia (Winter: 20:00 EST = 01:00 UTC) -> WARN + catatan kripto untuk scalp
    q1_asia = datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)
    res_scalp_btc, _ = evaluate_qt_timing(q1_asia, preset="scalp", provider="binance")
    assert res_scalp_btc.level == "WARN"
    assert len(res_scalp_btc.extra_notes) == 1
    assert "13:30–18:00 WIB" in res_scalp_btc.next_ideal_hint

    # Pra-True London Open (00:30 EST = 05:30 UTC) -> INFO
    pre_lon = datetime(2026, 12, 4, 5, 30, tzinfo=timezone.utc)
    res_sniper_pre, _ = evaluate_qt_timing(pre_lon, preset="sniper", provider="mt5")
    assert res_sniper_pre.level == "INFO"

    # Best NY 90m + Macro (09:50 EST = 14:50 UTC) -> IDEAL
    ny_macro = datetime(2026, 12, 4, 14, 50, tzinfo=timezone.utc)
    res_sniper_ideal, _ = evaluate_qt_timing(ny_macro, preset="sniper", provider="mt5")
    assert res_sniper_ideal.level == "IDEAL"
    assert "Macro Window 09:45–10:15 NY" in res_sniper_ideal.headline

    # Q4 NY PM (14:00 EST = 19:00 UTC) -> WARN
    q4_pm = datetime(2026, 12, 4, 19, 0, tzinfo=timezone.utc)
    res_q4, _ = evaluate_qt_timing(q4_pm, preset="sniper", provider="mt5")
    assert res_q4.level == "WARN"


def test_qt_matrix_balanced_intraday_and_swing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(cfg.ENV_LOCAL_TZ, raising=False)

    # Q1 Asia -> INFO (Peta PENDING) untuk balanced & intraday
    q1_asia = datetime(2026, 12, 4, 2, 0, tzinfo=timezone.utc)  # 21:00 EST
    res_bal, _ = evaluate_qt_timing(q1_asia, preset="balanced", provider="oanda")
    assert res_bal.level == "INFO"

    # Q2 London -> IDEAL untuk intraday
    q2_lon = datetime(2026, 12, 4, 7, 0, tzinfo=timezone.utc)  # 02:00 EST
    res_intra, _ = evaluate_qt_timing(q2_lon, preset="intraday", provider="mt5")
    assert res_intra.level == "IDEAL"

    # Q4 NY PM -> WARN untuk balanced
    q4_pm = datetime(2026, 12, 4, 19, 0, tzinfo=timezone.utc)  # 14:00 EST
    res_bal_q4, _ = evaluate_qt_timing(q4_pm, preset="balanced", provider="binance")
    assert res_bal_q4.level == "WARN"

    # Swing: Senin 10:00 EST (15:00 UTC) -> Q1 pra-True Week Open -> INFO
    mon_am = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)
    res_sw_mon, _ = evaluate_qt_timing(mon_am, preset="swing", provider="mt5")
    assert res_sw_mon.level == "INFO"

    # Swing: Selasa 09:00 EST (2026-12-08 14:00 UTC) -> Weekly Q2 -> IDEAL
    tue_ny = datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc)
    res_sw_tue, _ = evaluate_qt_timing(tue_ny, preset="swing", provider="mt5")
    assert res_sw_tue.level == "IDEAL"

    # Swing: Kamis 14:00 EST (2026-12-10 19:00 UTC) -> Kamis sore -> WARN
    thu_pm = datetime(2026, 12, 10, 19, 0, tzinfo=timezone.utc)
    res_sw_thu, _ = evaluate_qt_timing(thu_pm, preset="swing", provider="mt5")
    assert res_sw_thu.level == "WARN"
    assert "Sen " in res_sw_thu.next_ideal_hint and "Rab " in res_sw_thu.next_ideal_hint

    # Swing: Jumat malam >= 18:00 EST (2026-12-12 01:00 UTC = Jumat 20:00 EST) kripto -> tetap WARN
    fri_night_crypto = datetime(2026, 12, 12, 1, 0, tzinfo=timezone.utc)
    res_sw_fri, _ = evaluate_qt_timing(fri_night_crypto, preset="swing", provider="binance")
    assert res_sw_fri.level == "WARN"
    assert "Sen " in res_sw_fri.next_ideal_hint and "Rab " in res_sw_fri.next_ideal_hint

    # Akhir pekan FX/Logam (Sabtu 12:00 UTC) -> INFO pasar tutup
    sat_fx = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
    res_wknd, _ = evaluate_qt_timing(sat_fx, preset="sniper", provider="mt5")
    assert res_wknd.level == "INFO"
    assert "tutup" in res_wknd.headline.lower()


def _synthetic_candles(count: int, step_sec: int, end_dt: datetime):
    from datetime import timedelta

    start_dt = end_dt - timedelta(seconds=step_sec * count)
    step = timedelta(seconds=step_sec)
    out = []
    for i in range(count):
        base = Decimal("3650.00") + Decimal(str((i % 7) - 3))
        out.append(
            make_candle(
                i,
                base + Decimal("4"),
                base - Decimal("4"),
                open_=base,
                close=base + Decimal("1"),
                volume="1000",
                base=start_dt,
                step=step,
            )
        )
    return out


def test_cli_qt_warning_non_blocking_and_prompt_unchanged(tmp_path: Path) -> None:
    # Q1 Asia: 2026-12-04 02:00 UTC (= 21:00 EST / 09:00 WIB) -> WARN untuk sniper
    q1_utc = datetime(2026, 12, 4, 2, 0, tzinfo=timezone.utc)
    config = cfg.build_config(
        "XAUUSD",
        preset="sniper",
        htf_interval="4h",
        mtf_interval="1h",
        ltf_interval="5m",
        output_dir=str(tmp_path),
        provider="mt5",
    )
    snapshot = MarketSnapshot(
        mode="prompt",
        fetcher=None,
        active_config=config,
        server_time=q1_utc,
        generated_at=q1_utc,
        warnings=(),
        htf_raw=tuple(_synthetic_candles(80, 14400, q1_utc)),
        mtf_raw=tuple(_synthetic_candles(120, 3600, q1_utc)),
        ltf_raw=tuple(_synthetic_candles(150, 300, q1_utc)),
        current_price=Decimal("3651.00"),
    )

    out_with_warn = tmp_path / "with_warn"
    out_no_warn = tmp_path / "no_warn"

    with patch("smc_prompt.cli.acquire_market_snapshot", return_value=snapshot):
        res_warn = cli.run(
            "XAUUSD",
            preset="sniper",
            provider="mt5",
            output_dir=str(out_with_warn),
            local_tz="Asia/Makassar",
            emit_qt_warning=True,
        )
        res_clean = cli.run(
            "XAUUSD",
            preset="sniper",
            provider="mt5",
            output_dir=str(out_no_warn),
            local_tz="Asia/Makassar",
            emit_qt_warning=False,
        )

    assert any("[Quarterly Theory" in w and "WITA" in w for w in res_warn.warnings)
    assert not any("[Quarterly Theory" in w for w in res_clean.warnings)
    # Isi file prompt .md harus identik 100% (warning QT tidak mengubah payload LLM)
    assert res_warn.prompt == res_clean.prompt
    assert Path(res_warn.output_path).read_text(encoding="utf-8") == Path(
        res_clean.output_path
    ).read_text(encoding="utf-8")


def test_cli_main_tz_flag_passes_through_and_warns_stderr(tmp_path: Path) -> None:
    q1_utc = datetime(2026, 12, 4, 2, 0, tzinfo=timezone.utc)
    config = cfg.build_config(
        "BTCUSDT",
        preset="scalp",
        htf_interval="1h",
        mtf_interval="15m",
        ltf_interval="5m",
        output_dir=str(tmp_path),
        provider="binance",
    )
    snapshot = MarketSnapshot(
        mode="prompt",
        fetcher=None,
        active_config=config,
        server_time=q1_utc,
        generated_at=q1_utc,
        warnings=(),
        htf_raw=tuple(_synthetic_candles(80, 3600, q1_utc)),
        mtf_raw=tuple(_synthetic_candles(120, 900, q1_utc)),
        ltf_raw=tuple(_synthetic_candles(150, 300, q1_utc)),
        current_price=Decimal("3651.00"),
    )
    runner = CliRunner()
    with patch("smc_prompt.cli.acquire_market_snapshot", return_value=snapshot):
        result = runner.invoke(
            cli.main,
            [
                "BTCUSDT",
                "--preset",
                "scalp",
                "--tz",
                "Asia/Makassar",
                "--output-dir",
                str(tmp_path),
                "--no-dotenv",
            ],
        )
    assert result.exit_code == 0
    assert "WARN: [Quarterly Theory" in result.output
    assert "WITA" in result.output
    assert "Winter (EST, UTC-5)" in result.output


def test_cli_scalp_crypto_emits_extra_note_even_in_ideal_window(tmp_path: Path) -> None:
    # 09:50 EST = 14:50 UTC -> IDEAL untuk scalp, tetapi tetap beri catatan ekstra kripto LTF 5m
    ideal_utc = datetime(2026, 12, 4, 14, 50, tzinfo=timezone.utc)
    config = cfg.build_config(
        "BTCUSDT",
        preset="scalp",
        htf_interval="1h",
        mtf_interval="15m",
        ltf_interval="5m",
        output_dir=str(tmp_path),
        provider="binance",
    )
    snapshot = MarketSnapshot(
        mode="prompt",
        fetcher=None,
        active_config=config,
        server_time=ideal_utc,
        generated_at=ideal_utc,
        warnings=(),
        htf_raw=tuple(_synthetic_candles(80, 3600, ideal_utc)),
        mtf_raw=tuple(_synthetic_candles(120, 900, ideal_utc)),
        ltf_raw=tuple(_synthetic_candles(150, 300, ideal_utc)),
        current_price=Decimal("3651.00"),
    )
    with patch("smc_prompt.cli.acquire_market_snapshot", return_value=snapshot):
        res = cli.run(
            "BTCUSDT",
            preset="scalp",
            provider="binance",
            output_dir=str(tmp_path),
            emit_qt_warning=True,
        )
    assert any("Catatan Kripto (QT Video 2)" in w for w in res.warnings)
