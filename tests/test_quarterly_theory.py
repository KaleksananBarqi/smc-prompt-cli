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


def test_extract_qt_price_context_and_format_full_winter() -> None:
    from datetime import timedelta
    from smc_prompt.quarterly_theory import (
        detect_sequential_smt,
        extract_qt_price_context,
        format_qt_context_block,
    )

    # Hari Selasa 2026-12-08 09:50 EST = 14:50 UTC (Macro Window 09:45-10:15 NY)
    now_utc = datetime(2026, 12, 8, 14, 50, tzinfo=timezone.utc)
    # Buat candle 15m dari Senin 18:00 EST (23:00 UTC) s/d Selasa 09:45 EST
    start_15m = datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc)
    candles_15m = []
    t = start_15m
    idx = 0
    while t < now_utc:
        # Harga dasar 100, Asia Q1 (18:00-00:00 EST = 23:00-05:00 UTC) berada di [98..102]
        # True Week Open Senin 18:00 EST = 100.0
        # TDO 00:00 EST (05:00 UTC) = 101.0
        # TLO 01:30 EST (06:30 UTC) = 100.5
        # TNYO 07:30 EST (12:30 UTC) = 101.5
        open_p = "100.0"
        high_p = "101.5"
        low_p = "99.0"
        close_p = "100.5"
        if t == datetime(2026, 12, 8, 5, 0, tzinfo=timezone.utc):  # TDO 00:00 EST
            open_p, high_p, low_p, close_p = "101.0", "101.4", "100.8", "101.2"
        elif t == datetime(2026, 12, 8, 6, 30, tzinfo=timezone.utc):  # TLO 01:30 EST
            open_p, high_p, low_p, close_p = "100.5", "100.8", "97.5", "100.2"  # sweep Asia Low 98!
        elif t == datetime(2026, 12, 8, 12, 30, tzinfo=timezone.utc):  # TNYO 07:30 EST
            open_p, high_p, low_p, close_p = "101.5", "102.2", "101.3", "102.0"
        elif t < datetime(2026, 12, 8, 5, 0, tzinfo=timezone.utc):
            open_p, high_p, low_p, close_p = "100.0", "102.0", "98.0", "101.0"
        candles_15m.append(
            make_candle(
                idx,
                high_p,
                low_p,
                open_=open_p,
                close=close_p,
                base=start_15m,
                step=timedelta(minutes=15),
            )
        )
        t += timedelta(minutes=15)
        idx += 1

    # 1h series untuk cek fallback dan barometer
    candles_1h = [
        make_candle(
            0,
            "102.0",
            "98.0",
            open_="100.0",
            close="101.0",
            base=start_15m,
            step=timedelta(hours=1),
        )
    ]
    candles_1d = [make_candle(0, "105", "95", base=start_15m, step=timedelta(days=1))]

    ctx = extract_qt_price_context(
        now_utc,
        current_price=Decimal("102.5"),
        htf_candles=candles_1d,
        mtf_candles=candles_1h,
        ltf_candles=candles_15m,
        htf_interval="1d",
        mtf_interval="1h",
        ltf_interval="15m",
        htf_atr=Decimal("12.0"),  # Asia width = 4.0 -> 0.33x ATR_1d = Tight
        ltf_turtle_soup="Bullish Turtle Soup @ 98.0 (2c lalu)",
    )

    opens = {lvl.code: lvl for lvl in ctx.true_opens}
    assert opens["TWO"].price == Decimal("100.0")
    assert opens["TDO"].price == Decimal("101.0")
    assert opens["TDO"].relation == "DI ATAS"
    assert "reclaim dr bawah" in (opens["TDO"].cross_note or "")
    assert opens["TLO"].price == Decimal("100.5")
    assert opens["TNYO"].price == Decimal("101.5")

    assert ctx.asia_q1 is not None
    assert ctx.asia_q1.high == Decimal("102.0")
    assert ctx.asia_q1.low == Decimal("98.0")
    assert ctx.asia_q1.barometer == "Tight"
    assert ctx.asia_q1.low_status.startswith("wick_sweep(")

    block = format_qt_context_block(ctx, price_format=cfg.PriceFormat(tick_decimals=1))
    assert "Macro: 09:45–10:15 NY" in block
    assert "TDO (00:00): 101.0" in block
    assert "**Asia Q1 Range (18:00–00:00 NY):** 98.0–102.0" in block
    assert "Tight" in block
    assert "Sinyal Turtle Soup Segar" in block


def test_detect_sequential_smt_normal_and_hidden() -> None:
    from datetime import timedelta
    from smc_prompt.quarterly_theory import detect_sequential_smt

    # Q1 Asia (23:00-05:00 UTC Winter) & Q2 London (05:00-11:00 UTC) pada 2026-12-08
    q1_start = datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc)
    q2_start = datetime(2026, 12, 8, 5, 0, tzinfo=timezone.utc)

    # 1) Hidden Bearish SSMT:
    # Aset: Q1 high=100, max_close=98 | Q2 high=102 (sweep!), max_close=101 (close tembus!)
    # BTC : Q1 high=500, max_close=495 | Q2 high=505 (sweep!), max_close=494 (GAGAL close tembus!)
    asset_hidden = [
        make_candle(0, "100", "90", open_="92", close="98", base=q1_start, step=timedelta(minutes=15)),
        make_candle(1, "99", "91", open_="98", close="97", base=q1_start, step=timedelta(minutes=15)),
        make_candle(0, "102", "95", open_="97", close="101", base=q2_start, step=timedelta(minutes=15)),
    ]
    btc_hidden = [
        make_candle(0, "500", "480", open_="485", close="495", base=q1_start, step=timedelta(minutes=15)),
        make_candle(1, "498", "482", open_="495", close="490", base=q1_start, step=timedelta(minutes=15)),
        make_candle(0, "505", "488", open_="490", close="494", base=q2_start, step=timedelta(minutes=15)),
    ]
    res_h = detect_sequential_smt(asset_hidden, btc_hidden, timeframe="15m", cycle="Daily")
    assert any(r.direction == "Bearish" and r.kind == "Hidden SSMT" for r in res_h)

    # 2) Normal Bullish SSMT:
    # Aset: Q1 low=90 | Q2 low=88 (sweep low!)
    # BTC : Q1 low=480 | Q2 low=482 (gagal sweep low!)
    asset_norm = [
        make_candle(0, "100", "90", open_="98", close="92", base=q1_start, step=timedelta(minutes=15)),
        make_candle(1, "96", "91", open_="92", close="95", base=q1_start, step=timedelta(minutes=15)),
        make_candle(0, "95", "88", open_="95", close="94", base=q2_start, step=timedelta(minutes=15)),
    ]
    btc_norm = [
        make_candle(0, "500", "480", open_="495", close="485", base=q1_start, step=timedelta(minutes=15)),
        make_candle(1, "495", "483", open_="485", close="490", base=q1_start, step=timedelta(minutes=15)),
        make_candle(0, "496", "482", open_="490", close="495", base=q2_start, step=timedelta(minutes=15)),
    ]
    res_n = detect_sequential_smt(asset_norm, btc_norm, timeframe="15m", cycle="Daily")
    assert any(r.direction == "Bullish" and r.kind == "Normal SSMT" for r in res_n)


def test_qt_fallback_swing_sniper_and_weekly_friday_ssmt() -> None:
    from datetime import timedelta
    from smc_prompt.quarterly_theory import (
        detect_sequential_smt,
        extract_qt_price_context,
    )

    # 1) Swing (1d/4h/1h): TLO & TNYO harus n/a (butuh <=30m), sedangkan TDO & Asia Q1 tetap terbaca via 1h
    now_utc = datetime(2026, 12, 8, 14, 50, tzinfo=timezone.utc)  # Selasa 09:50 EST
    start_1h = datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc)  # Senin 18:00 EST
    candles_1h = [
        make_candle(
            i,
            "105",
            "99",
            open_="100" if i == 0 else "102",
            close="103",
            base=start_1h,
            step=timedelta(hours=1),
        )
        for i in range(16)
    ]
    ctx_swing = extract_qt_price_context(
        now_utc,
        current_price=Decimal("104"),
        htf_candles=[make_candle(0, "110", "95", base=start_1h, step=timedelta(days=1))],
        mtf_candles=candles_1h,
        ltf_candles=candles_1h,
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        htf_atr=Decimal("10"),
    )
    opens_s = {lvl.code: lvl for lvl in ctx_swing.true_opens}
    assert opens_s["TLO"].status == "n/a (butuh <=30m)"
    assert opens_s["TNYO"].status == "n/a (butuh <=30m)"
    assert opens_s["TDO"].price == Decimal("102")
    assert ctx_swing.asia_q1 is not None

    # 2) Weekly SSMT antara Kamis (2026-12-03) dan Jumat (2026-12-04)
    thu_start = datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc)  # QT Kamis mulai Rabu 18:00 EST
    fri_start = datetime(2026, 12, 3, 23, 0, tzinfo=timezone.utc)  # QT Jumat mulai Kamis 18:00 EST
    a_wk = [
        make_candle(0, "100", "90", open_="92", close="95", base=thu_start, step=timedelta(hours=1)),
        make_candle(1, "98", "91", open_="95", close="96", base=thu_start, step=timedelta(hours=1)),
        make_candle(0, "103", "94", open_="96", close="97", base=fri_start, step=timedelta(hours=1)),  # sweep thu high 100
    ]
    b_wk = [
        make_candle(0, "500", "480", open_="485", close="490", base=thu_start, step=timedelta(hours=1)),
        make_candle(1, "495", "482", open_="490", close="492", base=thu_start, step=timedelta(hours=1)),
        make_candle(0, "498", "485", open_="492", close="495", base=fri_start, step=timedelta(hours=1)),  # gagal sweep 500
    ]
    res_wk = detect_sequential_smt(a_wk, b_wk, timeframe="1h", cycle="Weekly")
    assert any(r.cycle == "Weekly" and r.direction == "Bearish" and r.kind == "Normal SSMT" for r in res_wk)


def test_detect_sequential_smt_90m_cycle_and_custom_benchmark_label() -> None:
    from datetime import timedelta
    from smc_prompt.quarterly_theory import detect_sequential_smt

    # 90m Q2 NY AM (07:30-09:00 EST = 12:30-14:00 UTC) -> 90m Q3 NY AM (09:00-10:30 EST = 14:00-15:30 UTC)
    q90_2 = datetime(2026, 12, 8, 12, 30, tzinfo=timezone.utc)
    q90_3 = datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc)

    # Normal Bullish 90m SSMT: XAU sweep low Q2, XAG gagal sweep low Q2
    xau_5m = [
        make_candle(0, "2650", "2640", open_="2648", close="2642", base=q90_2, step=timedelta(minutes=5)),
        make_candle(1, "2646", "2641", open_="2642", close="2645", base=q90_2, step=timedelta(minutes=5)),
        make_candle(0, "2647", "2638", open_="2645", close="2646", base=q90_3, step=timedelta(minutes=5)),
    ]
    xag_5m = [
        make_candle(0, "31.50", "31.10", open_="31.40", close="31.20", base=q90_2, step=timedelta(minutes=5)),
        make_candle(1, "31.35", "31.15", open_="31.20", close="31.30", base=q90_2, step=timedelta(minutes=5)),
        make_candle(0, "31.40", "31.12", open_="31.30", close="31.38", base=q90_3, step=timedelta(minutes=5)),
    ]
    res_norm = detect_sequential_smt(
        xau_5m, xag_5m, timeframe="5m", cycle="90m", benchmark_label="XAGUSD"
    )
    assert any(
        r.cycle == "90m"
        and r.direction == "Bullish"
        and r.kind == "Normal SSMT"
        and "Aset sweep prev Q-Low" in r.detail
        for r in res_norm
    )

    # Hidden Bearish 90m SSMT: keduanya sweep wick high Q2, tapi hanya XAGUSD close menembus max close Q2
    xau_h = [
        make_candle(0, "2650", "2640", open_="2642", close="2648", base=q90_2, step=timedelta(minutes=5)),
        make_candle(1, "2649", "2641", open_="2648", close="2645", base=q90_2, step=timedelta(minutes=5)),
        make_candle(0, "2652", "2644", open_="2645", close="2647", base=q90_3, step=timedelta(minutes=5)),
    ]
    xag_h = [
        make_candle(0, "31.50", "31.10", open_="31.20", close="31.40", base=q90_2, step=timedelta(minutes=5)),
        make_candle(1, "31.45", "31.15", open_="31.40", close="31.35", base=q90_2, step=timedelta(minutes=5)),
        make_candle(0, "31.55", "31.30", open_="31.35", close="31.52", base=q90_3, step=timedelta(minutes=5)),
    ]
    res_hid = detect_sequential_smt(
        xau_h, xag_h, timeframe="5m", cycle="90m", benchmark_label="XAGUSD"
    )
    assert any(
        r.cycle == "90m"
        and r.direction == "Bearish"
        and r.kind == "Hidden SSMT"
        and "XAGUSD close tembus" in r.detail
        for r in res_hid
    )


def test_p0_silver_bullet_pdh_pdl_session_ranges_and_extended_opens() -> None:
    from datetime import timedelta
    from smc_prompt.models import FVG, FVGDirection
    from smc_prompt.quarterly_theory import (
        _interval_minutes,
        describe_qt_moment,
        extract_qt_price_context,
        format_qt_context_block,
        qt_silver_bullet_tag,
    )
    from smc_prompt.template_renderer import _render_fvg_table

    assert _interval_minutes("1M") == 43200

    # 10:15 EST pada 2026-12-08 = 15:15 UTC -> NY AM Silver Bullet
    now_utc = datetime(2026, 12, 8, 15, 15, tzinfo=timezone.utc)
    snap, _ = describe_qt_moment(now_utc)
    assert snap.silver_bullet_window == "10:00–11:00 NY (NY AM Silver Bullet)"
    assert qt_silver_bullet_tag(now_utc) == "SB-AM"
    assert qt_silver_bullet_tag(datetime(2026, 12, 8, 8, 30, tzinfo=timezone.utc)) == "SB-LDN"  # 03:30 EST
    assert qt_silver_bullet_tag(datetime(2026, 12, 8, 19, 30, tzinfo=timezone.utc)) == "SB-PM"  # 14:30 EST

    # Tagging Silver Bullet di _render_fvg_table hanya aktif pada timeframe <= 30m
    sb_fvg = FVG(
        direction=FVGDirection.BULLISH,
        lower=Decimal("100.0"),
        upper=Decimal("102.0"),
        birth_time=datetime(2026, 12, 8, 15, 15, tzinfo=timezone.utc),
        filled=False,
    )
    pf = cfg.PriceFormat(tick_decimals=1)
    assert "[SB-AM]" in _render_fvg_table([sb_fvg], htf=False, limit=5, price_format=pf, timeframe="15m")
    assert "[SB-AM]" not in _render_fvg_table([sb_fvg], htf=False, limit=5, price_format=pf, timeframe="1h")

    # Data 15m dari 2 hari lalu (hari trading 2026-12-06 18:00 EST s/d 2026-12-08 10:15 EST)
    # untuk menguji PDH/PDL, London Q2, NY AM Q3, TAO (19:30), NY 08:30, NY 09:30
    start = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)  # Minggu 18:00 EST
    candles_15m = []
    t = start
    idx = 0
    while t < now_utc:
        hi, lo, op, cl = "105.0", "95.0", "100.0", "101.0"
        if datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc) <= t < datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc):
            # Hari kemarin -> PDH = 112.0, PDL = 92.0
            hi, lo, op, cl = "112.0", "92.0", "100.0", "102.0"
        elif t == datetime(2026, 12, 8, 0, 30, tzinfo=timezone.utc):  # TAO 19:30 EST
            op = "101.5"
        elif t == datetime(2026, 12, 8, 5, 0, tzinfo=timezone.utc):  # London Q2 start (00:00 EST)
            hi, lo, op, cl = "113.0", "99.0", "102.0", "103.0"  # sweep PDH 112!
        elif t == datetime(2026, 12, 8, 13, 30, tzinfo=timezone.utc):  # NY 08:30 EST
            op = "104.0"
        elif t == datetime(2026, 12, 8, 14, 30, tzinfo=timezone.utc):  # NY 09:30 EST
            op = "105.0"
        candles_15m.append(
            make_candle(idx, hi, lo, open_=op, close=cl, base=start, step=timedelta(minutes=15))
        )
        t += timedelta(minutes=15)
        idx += 1

    candles_1d = [make_candle(0, "112.0", "92.0", base=start, step=timedelta(days=1))]
    ctx = extract_qt_price_context(
        now_utc,
        current_price=Decimal("106.0"),
        htf_candles=candles_1d,
        mtf_candles=candles_15m,
        ltf_candles=candles_15m,
        htf_interval="1d",
        mtf_interval="1h",
        ltf_interval="15m",
        htf_atr=Decimal("20.0"),
    )
    ext = {lvl.code: lvl for lvl in ctx.extended_true_opens}
    assert ext["TAO"].price == Decimal("101.5")
    assert ext["NY0830"].price == Decimal("104.0")
    assert ext["NY0930"].price == Decimal("105.0")
    assert ctx.london_q2 is not None and ctx.london_q2.high == Decimal("113.0")
    assert ctx.ny_am_q3 is not None
    pd = next(k for k in ctx.key_liquidity if k.code == "PD")
    assert pd.high == Decimal("112.0")
    assert pd.low == Decimal("92.0")
    assert pd.high_status.startswith("wick_sweep(") or pd.high_status == "broken"

    block = format_qt_context_block(ctx, price_format=pf)
    assert "Silver Bullet: 10:00–11:00 NY" in block
    assert "Open Tambahan & Siklus (NY):" in block
    assert "Range Sesi QT:" in block
    assert "Level Likuiditas Harian/Mingguan:" in block
    assert "PDH: 112.0" in block


def test_p1_seven_qt_cycles_monthly_ssmt_and_inverse_dxy() -> None:
    from datetime import timedelta
    from smc_prompt.market_context import (
        _ssmt_cycle_for_interval,
        compute_offline_smt_context,
        is_inverse_smt_symbol,
    )
    from smc_prompt.quarterly_theory import describe_qt_moment, detect_sequential_smt

    assert _ssmt_cycle_for_interval("4h") == "Monthly"
    assert _ssmt_cycle_for_interval("1h") == "Weekly"
    assert is_inverse_smt_symbol("DXY") is True
    assert is_inverse_smt_symbol("XAGUSD") is False

    # 2026-12-08 09:50 EST = 14:50 UTC -> Yearly Q4, Quarterly Q3 (Des), Monthly Q1 (Sen 2026-12-07), Micro Q2
    dt = datetime(2026, 12, 8, 14, 50, tzinfo=timezone.utc)
    snap, _ = describe_qt_moment(dt)
    assert snap.yearly_quarter == "Q4"
    assert snap.quarterly_quarter == "Q3"
    assert snap.monthly_quarter == "Q1"  # Mon=7 -> (7-1)//7 + 1 = 1
    assert snap.micro_quarter in ("Q1", "Q2", "Q3", "Q4")

    # Bug-fix test: minggu lintas-bulan (Senin 30 Nov -> Kamis 3 Des 2026) harus tetap di Nov minggu ke-5, bukan Q4 Desember!
    from datetime import date
    from zoneinfo import ZoneInfo
    from smc_prompt.quarterly_theory import _quarter_bucket_key

    ny_tz = ZoneInfo(cfg.NY_TZ_NAME)
    cross_month_dt = datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc)  # Kamis 3 Des (Senin = 30 Nov)
    snap_cm, _ = describe_qt_moment(cross_month_dt)
    assert snap_cm.monthly_quarter == "Minggu ke-5 (Non-Q)"
    assert _quarter_bucket_key(cross_month_dt, "Monthly", ny_tz) == (date(2026, 11, 1), 5)
    assert _quarter_bucket_key(dt, "Monthly", ny_tz) == (date(2026, 12, 1), 1)

    # Monthly SSMT di 4h: Minggu Q1 (Sen 2026-12-07) vs Minggu Q2 (Sen 2026-12-14)
    w1 = datetime(2026, 12, 7, 1, 0, tzinfo=timezone.utc)
    w2 = datetime(2026, 12, 14, 1, 0, tzinfo=timezone.utc)
    eur_4h = [
        make_candle(0, "1.100", "1.090", open_="1.092", close="1.098", base=w1, step=timedelta(hours=4)),
        make_candle(1, "1.099", "1.091", open_="1.098", close="1.095", base=w1, step=timedelta(hours=4)),
        make_candle(0, "1.105", "1.094", open_="1.095", close="1.096", base=w2, step=timedelta(hours=4)),  # sweep Q1 high 1.100
    ]
    gbp_4h = [
        make_candle(0, "1.280", "1.260", open_="1.265", close="1.275", base=w1, step=timedelta(hours=4)),
        make_candle(1, "1.278", "1.262", open_="1.275", close="1.270", base=w1, step=timedelta(hours=4)),
        make_candle(0, "1.279", "1.268", open_="1.270", close="1.272", base=w2, step=timedelta(hours=4)),  # gagal sweep 1.280
    ]
    res_m = detect_sequential_smt(eur_4h, gbp_4h, timeframe="4h", cycle="Monthly", benchmark_label="GBPUSD")
    assert any(r.cycle == "Monthly" and r.direction == "Bearish" and r.kind == "Normal SSMT" for r in res_m)

    # Inverse SSMT (EURUSD vs DXY):
    # EURUSD sweep Q1 High (1.105 > 1.100), sementara DXY ikut sweep Q1 Low (99.0 < 100.0) => simetris (NO Bearish Normal SSMT)!
    # Sebaliknya jika DXY gagal sweep Q1 Low (100.5 >= 100.0) saat EURUSD sweep Q1 High => Bearish Normal SSMT [Invers]!
    dxy_fail_low = [
        make_candle(0, "102.0", "100.0", open_="101.5", close="100.5", base=w1, step=timedelta(hours=4)),
        make_candle(1, "101.8", "100.2", open_="100.5", close="101.0", base=w1, step=timedelta(hours=4)),
        make_candle(0, "101.9", "100.5", open_="101.0", close="101.5", base=w2, step=timedelta(hours=4)),
    ]
    res_inv = detect_sequential_smt(
        eur_4h, dxy_fail_low, timeframe="4h", cycle="Monthly", benchmark_label="DXY", inverse=True
    )
    assert any(r.direction == "Bearish" and r.kind == "Normal SSMT" and "[Invers]" in r.detail for r in res_inv)

    off_line = compute_offline_smt_context(
        pair_label="DXY", interval="4h", asset_candles=eur_4h, pair_candles=dxy_fail_low, inverse=True
    )
    assert "Offline CSV · Invers" in off_line and "Bearish Normal Monthly SSMT" in off_line


def test_p1_sync_qt_ssmt_to_validate_review_and_offline_smt_csv(tmp_path: Path) -> None:
    from tests.conftest import HTF_CSV, LTF_CSV, MTF_CSV

    # 1) Offline --input-csv + --smt-csv pada mode prompt (tanpa jaringan)
    res_prompt = cli.run(
        "BTCUSDT",
        htf_candles=60,
        mtf_candles=120,
        ltf_candles=100,
        output_dir=str(tmp_path / "p"),
        input_csv=str(HTF_CSV),
        htf_file=str(HTF_CSV),
        mtf_file=str(MTF_CSV),
        ltf_file=str(LTF_CSV),
        smt_pair="ETHUSDT",
        smt_csv=str(MTF_CSV),
    )
    assert "Korelasi SSMT (vs ETHUSDT · Offline CSV)" in res_prompt.prompt

    # 2) --validate-setup memuat QT_CONTEXT_BLOCK & SMT_CONTEXT_LINE (via --smt-csv)
    res_val = cli.run(
        "BTCUSDT",
        output_dir=str(tmp_path / "v"),
        input_csv=str(HTF_CSV),
        htf_file=str(HTF_CSV),
        mtf_file=str(MTF_CSV),
        ltf_file=str(LTF_CSV),
        validate_setup=True,
        unfilled=True,
        direction="long",
        entry=60000.0,
        tp=75000.0,
        sl=55000.0,
        validate_interval="4h",
        validate_candles=60,
        smt_pair="ETHUSDT",
        smt_csv=str(MTF_CSV),
    )
    assert "**Konteks Waktu QT" in res_val.prompt
    assert "Korelasi SSMT (vs ETHUSDT · Offline CSV)" in res_val.prompt

    # 3) --candles-only (--review) memuat konteks QT
    res_rev = cli.run(
        "BTCUSDT",
        output_dir=str(tmp_path / "r"),
        input_csv=str(HTF_CSV),
        htf_file=str(HTF_CSV),
        mtf_file=str(MTF_CSV),
        ltf_file=str(LTF_CSV),
        candles_only=True,
        review_interval="1h",
        review_candles=50,
    )
    assert "**Konteks Waktu QT" in res_rev.prompt
    assert "Yearly Q" in res_rev.prompt
    assert "Quarterly Q" in res_rev.prompt
    assert "Monthly Q" in res_rev.prompt


def test_p2_advanced_smt_cracks_psp_pg_pc_smt_fill_and_smt_mss() -> None:
    from datetime import timedelta
    from smc_prompt.quarterly_theory import detect_advanced_smt_cracks

    base = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    step = timedelta(minutes=15)

    # 1) PG (Precision Gap) + PSP:
    # Kedua aset membentuk 3-bar swing low di candle 1, tetapi Aset down-close & Pasangan up-close (PSP!),
    # sekaligus Pasangan membentuk Bull FVG (> candle 0 high) sementara Aset tidak (PG!)
    a_pg = [
        make_candle(0, "104", "100", open_="103", close="101", base=base, step=step),
        make_candle(1, "102", "97", open_="101", close="99", base=base, step=step),
        make_candle(2, "103", "98", open_="99", close="102", base=base, step=step),
    ]
    b_pg = [
        make_candle(0, "202", "198", open_="201", close="199", base=base, step=step),
        make_candle(1, "201", "196", open_="198", close="200", base=base, step=step),
        make_candle(2, "208", "203", open_="203", close="207", base=base, step=step),  # low 203 > high[0] 202 -> FVG!
    ]
    cracks_pg = detect_advanced_smt_cracks(a_pg, b_pg, timeframe="15m", benchmark_label="GBPUSD")
    assert any(c.kind == "PG" and c.direction == "Bullish" for c in cracks_pg)

    # Jika hanya satu aset membentuk swing low (bukan pivot di kedua aset), PSP/PG tidak boleh terpicu
    b_no_pivot = [
        make_candle(0, "202", "195", open_="201", close="199", base=base, step=step),
        make_candle(1, "201", "196", open_="198", close="200", base=base, step=step),  # low 196 > 195 -> bukan swing low
        make_candle(2, "208", "203", open_="203", close="207", base=base, step=step),
    ]
    cracks_no_psp = detect_advanced_smt_cracks(a_pg, b_no_pivot, timeframe="15m", benchmark_label="GBPUSD")
    assert not any(c.kind in ("PSP", "PG") for c in cracks_no_psp)

    # 2) PC (Precision Candle) tanpa PSP
    a_pc = [
        make_candle(0, "102", "98", open_="99", close="101", base=base, step=step),
        make_candle(1, "103", "99", open_="101", close="102", base=base, step=step),
        make_candle(2, "104", "100", open_="101", close="103", base=base, step=step),  # up
    ]
    b_pc = [
        make_candle(0, "202", "198", open_="199", close="201", base=base, step=step),
        make_candle(1, "203", "199", open_="201", close="202", base=base, step=step),
        make_candle(2, "203", "199", open_="202", close="200", base=base, step=step),  # down
    ]
    cracks_pc = detect_advanced_smt_cracks(a_pc, b_pc, timeframe="15m", benchmark_label="GBPUSD")
    assert any(c.kind == "PC" for c in cracks_pc)

    # 3) SMT Fill: keduanya punya Bullish FVG di idx 2, tapi hanya Aset yg ter-fill di idx 3
    a_fill = [
        make_candle(0, "102", "98", open_="99", close="101", base=base, step=step),
        make_candle(1, "107", "101", open_="101", close="106", base=base, step=step),
        make_candle(2, "109", "105", open_="106", close="108", base=base, step=step),
        make_candle(3, "108", "101", open_="107", close="104", base=base, step=step),  # fill [102..105]
    ]
    b_fill = [
        make_candle(0, "202", "198", open_="199", close="201", base=base, step=step),
        make_candle(1, "207", "201", open_="201", close="206", base=base, step=step),
        make_candle(2, "209", "205", open_="206", close="208", base=base, step=step),
        make_candle(3, "209", "206", open_="208", close="207", base=base, step=step),  # tidak menyentuh 205
    ]
    cracks_fill = detect_advanced_smt_cracks(a_fill, b_fill, timeframe="15m", benchmark_label="GBPUSD")
    assert any(c.kind == "SMT Fill" and "Aset filled" in c.detail for c in cracks_fill)


def test_fvg_killzone_and_silver_bullet_tags_dst_aware() -> None:
    """FVG intraday menandai Killzone aktif (KZ-LDN/KZ-NYO/KZ-LC) dan Silver Bullet secara DST-aware."""

    from decimal import Decimal
    from smc_prompt.models import FVG, FVGDirection
    from smc_prompt.template_renderer import _render_fvg_table

    # Winter (EST, UTC-5): 2026-12-08
    # 03:30 EST (08:30 UTC) -> KZ-LDN + SB-LDN
    ldn_sb = datetime(2026, 12, 8, 8, 30, tzinfo=timezone.utc)
    assert cfg.qt_killzone_tag(ldn_sb) == "KZ-LDN"
    assert cfg.qt_silver_bullet_tag(ldn_sb) == "SB-LDN"
    assert cfg.format_fvg_session_tags(ldn_sb) == "[KZ-LDN][SB-LDN]"

    # 08:45 EST (13:45 UTC) -> KZ-NYO saja (belum SB-AM)
    nyo_only = datetime(2026, 12, 8, 13, 45, tzinfo=timezone.utc)
    assert cfg.qt_killzone_tag(nyo_only) == "KZ-NYO"
    assert cfg.format_fvg_session_tags(nyo_only) == "[KZ-NYO]"

    # 10:15 EST (15:15 UTC) -> KZ-LC + SB-AM
    lc_sb = datetime(2026, 12, 8, 15, 15, tzinfo=timezone.utc)
    assert cfg.format_fvg_session_tags(lc_sb) == "[KZ-LC][SB-AM]"

    # 14:15 EST (19:15 UTC) -> SB-PM saja
    pm_sb = datetime(2026, 12, 8, 19, 15, tzinfo=timezone.utc)
    assert cfg.qt_killzone_tag(pm_sb) is None
    assert cfg.format_fvg_session_tags(pm_sb) == "[SB-PM]"

    # 20:30 EST (01:30 UTC hari berikutnya) -> Asia Session (tidak di-tag agar hemat token)
    asia = datetime(2026, 12, 9, 1, 30, tzinfo=timezone.utc)
    assert cfg.format_fvg_session_tags(asia) == ""

    # Summer (EDT, UTC-4): 2026-07-08 02:30 EDT = 06:30 UTC -> KZ-LDN
    edt_ldn = datetime(2026, 7, 8, 6, 30, tzinfo=timezone.utc)
    assert cfg.qt_killzone_tag(edt_ldn) == "KZ-LDN"

    pf = cfg.PriceFormat(tick_decimals=1)
    fvgs = [
        FVG(direction=FVGDirection.BULLISH, lower=Decimal("100.0"), upper=Decimal("102.0"), birth_time=ldn_sb, filled=False),
        FVG(direction=FVGDirection.BEARISH, lower=Decimal("105.0"), upper=Decimal("107.0"), birth_time=nyo_only, filled=False),
    ]
    rendered_5m = _render_fvg_table(fvgs, htf=False, limit=5, price_format=pf, timeframe="5m")
    assert "unfilled[KZ-LDN][SB-LDN]" in rendered_5m
    assert "unfilled[KZ-NYO]" in rendered_5m

    rendered_1h = _render_fvg_table(fvgs, htf=False, limit=5, price_format=pf, timeframe="1h")
    assert "[KZ-LDN]" not in rendered_1h
    assert "[KZ-NYO]" not in rendered_1h
