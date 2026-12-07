"""Unit dan integrasi test untuk Market Regime Detection, Range Box, Sweep Recency, dan Range Playbook (ADR-0006)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from smc_prompt import cli, config as cfg
from smc_prompt.config import fmt_status_with_recency
from smc_prompt.models import (
    Candle,
    MarketRegime,
    StructureClass,
    SwingPoint,
    SwingType,
)
from smc_prompt.setup_validator import SetupSpec, analyze_setup, render_validation_prompt
from smc_prompt.structure_analyzer import (
    analyze,
    classify_market_regime,
    compute_level_status,
    compute_level_status_with_age,
    compute_volatility_compression,
    detect_range_box,
    detect_range_swings,
    detect_swings,
)
from smc_prompt.template_renderer import (
    format_range_box_summary,
    render_structure_context_block,
)
from tests.conftest import HTF_CSV, LTF_CSV, MTF_CSV, make_candle


SequenceLike = list[tuple[str, str, str]] | list[tuple[str, str, str, str]]


def _series_from_hlc(
    rows: SequenceLike,
    *,
    step: timedelta = timedelta(hours=1),
) -> list[Candle]:
    """Bangun deret candle deterministik dari tuple (high, low, close[, open])."""

    base = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
    candles: list[Candle] = []
    for idx, item in enumerate(rows):
        if len(item) == 3:
            high, low, close = item
            open_ = close
        else:
            open_, high, low, close = item
        candles.append(
            make_candle(
                idx,
                high=high,
                low=low,
                open_=open_,
                close=close,
                volume="100",
                base=base,
                step=step,
            )
        )
    return candles


# --------------------------------------------------------------------------
# 1. Sweep Recency
# --------------------------------------------------------------------------


def test_sweep_recency_and_canonical_status_compatibility() -> None:
    """Pastikan umur sweep (Nc) dihitung akurat dan compute_level_status tetap kanonikal."""

    base = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    level = SwingPoint(
        index=0, open_time=base, price=Decimal("100"), type=SwingType.HIGH
    )

    # 1. Untested -> age None
    candles_untested = [
        make_candle(0, "100", "90", open_=95, close=96, base=base),
        make_candle(1, "99", "91", open_=96, close=94, base=base),
    ]
    assert compute_level_status_with_age(candles_untested, level, SwingType.HIGH) == (
        "untested",
        None,
    )
    assert fmt_status_with_recency("untested", None) == "untested"

    # 2. Wick sweep pada candle terakhir (index 2 dari 3 -> 0c)
    candles_wick_0c = [
        make_candle(0, "100", "90", open_=95, close=96, base=base),
        make_candle(1, "98", "92", open_=96, close=95, base=base),
        make_candle(2, "103", "94", open_=95, close=97, base=base),
    ]
    assert compute_level_status_with_age(candles_wick_0c, level, SwingType.HIGH) == (
        "wick_sweep",
        0,
    )
    assert compute_level_status(candles_wick_0c, level, SwingType.HIGH) == "wick_sweep"
    assert fmt_status_with_recency("wick_sweep", 0) == "wick_sweep(0c)"

    # 3. Wick sweep 3 candle lalu -> wick_sweep(3c)
    candles_wick_3c = candles_wick_0c + [
        make_candle(3, "99", "95", open_=97, close=96, base=base),
        make_candle(4, "98", "94", open_=96, close=95, base=base),
        make_candle(5, "97", "93", open_=95, close=94, base=base),
    ]
    assert compute_level_status_with_age(candles_wick_3c, level, SwingType.HIGH) == (
        "wick_sweep",
        3,
    )

    # 4. Reclaim sweep (candle 1 close > 100, candle 2 reclaim <= 100 -> 0c, lalu +4 candle -> 4c)
    candles_reclaim_0c = [
        make_candle(0, "100", "90", open_=95, close=96, base=base),
        make_candle(1, "105", "95", open_=96, close=102, base=base),
        make_candle(2, "103", "94", open_=102, close=97, base=base),
    ]
    assert compute_level_status_with_age(candles_reclaim_0c, level, SwingType.HIGH) == (
        "reclaim_sweep",
        0,
    )
    assert compute_level_status(candles_reclaim_0c, level, SwingType.HIGH) == "reclaim_sweep"

    candles_reclaim_4c = candles_reclaim_0c + [
        make_candle(3, "98", "92", open_=97, close=95, base=base),
        make_candle(4, "98", "92", open_=95, close=94, base=base),
        make_candle(5, "98", "92", open_=94, close=93, base=base),
        make_candle(6, "98", "92", open_=93, close=94, base=base),
    ]
    assert compute_level_status_with_age(candles_reclaim_4c, level, SwingType.HIGH) == (
        "reclaim_sweep",
        4,
    )
    assert fmt_status_with_recency("reclaim_sweep", 4) == "reclaim_sweep(4c)"

    # 5. Multi-sweep mengambil umur sweep terbaru (wick_sweep baru pada candle 3 -> age 1c)
    candles_multi_sweep = candles_reclaim_0c + [
        make_candle(3, "102", "94", open_=97, close=96, base=base),
        make_candle(4, "98", "92", open_=96, close=95, base=base),
    ]
    assert compute_level_status_with_age(candles_multi_sweep, level, SwingType.HIGH) == (
        "reclaim_sweep",
        1,
    )

    # 6. Pending break & broken tidak mengembalikan umur sweep
    candles_pending = [
        make_candle(0, "100", "90", open_=95, close=96, base=base),
        make_candle(1, "104", "96", open_=97, close=103, base=base),
    ]
    assert compute_level_status_with_age(candles_pending, level, SwingType.HIGH) == (
        "pending_break",
        None,
    )
    candles_broken = candles_pending + [
        make_candle(2, "106", "101", open_=103, close=105, base=base),
    ]
    assert compute_level_status_with_age(candles_broken, level, SwingType.HIGH) == (
        "broken",
        None,
    )


# --------------------------------------------------------------------------
# 2. Volatility Compression (ATR Ratio)
# --------------------------------------------------------------------------


def test_volatility_compression_states() -> None:
    """Uji status Compressed, Normal, Expanding, dan fallback histori pendek."""

    # Histori pendek (< atr_period + 5) -> None
    short_candles = _series_from_hlc([("102", "98", "100")] * 16)
    assert compute_volatility_compression(short_candles) is None

    # Compressed: 40 bar volatil (range 20), diikuti 18 bar sempit (range 4)
    compressed_rows = [("120", "100", "110")] * 40 + [("112", "108", "110")] * 18
    vol_comp = compute_volatility_compression(_series_from_hlc(compressed_rows))
    assert vol_comp is not None
    assert vol_comp.state == "Compressed"
    assert vol_comp.ratio < Decimal("0.75")

    # Expanding: 40 bar tenang (range 4), diikuti 18 bar ekspansi (range 20)
    expanding_rows = [("102", "98", "100")] * 40 + [("120", "100", "115")] * 18
    vol_exp = compute_volatility_compression(_series_from_hlc(expanding_rows))
    assert vol_exp is not None
    assert vol_exp.state == "Expanding"
    assert vol_exp.ratio > Decimal("1.25")

    # Normal: volatilitas konstan (range 10)
    normal_rows = [("110", "100", "105")] * 55
    vol_norm = compute_volatility_compression(_series_from_hlc(normal_rows))
    assert vol_norm is not None
    assert vol_norm.state == "Normal"
    assert vol_norm.ratio == Decimal("1.00")


# --------------------------------------------------------------------------
# 3. Range Box Detection & Market Regime Classification
# --------------------------------------------------------------------------


def test_range_box_zones_narrow_guard_and_exhaustion() -> None:
    """Uji deteksi klaster Range Box, 5 zona posisi %, Too Narrow, dan Exhaustion Risk."""

    config = cfg.build_config("BTCUSDT", price_format=cfg.PriceFormat(tick_decimals=2))
    base = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    candles = [
        make_candle(i, "110", "90", open_=100, close=100, base=base)
        for i in range(12)
    ]

    # Tren lama di tepi kiri (80->85) lalu konsolidasi rapi 100-120 (masing-masing 2 touch)
    swings = [
        SwingPoint(0, base, Decimal("80"), SwingType.LOW, "broken"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("85"), SwingType.HIGH, "broken"),
        SwingPoint(2, base + timedelta(hours=2), Decimal("100.0"), SwingType.LOW, "untested"),
        SwingPoint(3, base + timedelta(hours=3), Decimal("120.0"), SwingType.HIGH, "untested"),
        SwingPoint(4, base + timedelta(hours=4), Decimal("100.5"), SwingType.LOW, "untested"),
        SwingPoint(5, base + timedelta(hours=5), Decimal("119.8"), SwingType.HIGH, "untested"),
    ]
    atr = Decimal("5.0")

    box_low = detect_range_box(
        candles, swings, Decimal("103.0"), config, atr=atr
    )
    assert box_low is not None
    assert box_low.low == Decimal("100.0")
    assert box_low.high == Decimal("120.0")
    assert box_low.eq == Decimal("110.0")
    assert box_low.high_touches == 2
    assert box_low.low_touches == 2
    assert box_low.is_too_narrow is False  # width 20 / 5 = 4.0 >= 2.0
    assert box_low.zone == "EXTREME LOW (DISCOUNT)"

    box_mid = detect_range_box(candles, swings, Decimal("110.0"), config, atr=atr)
    assert box_mid is not None
    assert box_mid.zone == "MIDDLE CHOP ZONE"

    box_high = detect_range_box(candles, swings, Decimal("117.0"), config, atr=atr)
    assert box_high is not None
    assert box_high.zone == "EXTREME HIGH (PREMIUM)"

    box_below = detect_range_box(candles, swings, Decimal("98.5"), config, atr=atr)
    assert box_below is not None
    assert box_below.zone == "BELOW RANGE (DEVIATION/BREAK)"

    box_above = detect_range_box(candles, swings, Decimal("121.0"), config, atr=atr)
    assert box_above is not None
    assert box_above.zone == "ABOVE RANGE (DEVIATION/BREAK)"

    # Guard Too Narrow (< 2.0 * ATR) dan Exhaustion Risk (>= 4 touches)
    narrow_swings = swings + [
        SwingPoint(6, base + timedelta(hours=6), Decimal("100.2"), SwingType.LOW, "untested"),
        SwingPoint(7, base + timedelta(hours=7), Decimal("119.9"), SwingType.HIGH, "untested"),
        SwingPoint(8, base + timedelta(hours=8), Decimal("100.1"), SwingType.LOW, "untested"),
        SwingPoint(9, base + timedelta(hours=9), Decimal("120.0"), SwingType.HIGH, "untested"),
    ]
    box_narrow = detect_range_box(
        candles, narrow_swings, Decimal("102.0"), config, atr=Decimal("15.0")
    )
    assert box_narrow is not None
    assert box_narrow.is_too_narrow is True
    assert box_narrow.high_touches == 4
    assert box_narrow.low_touches == 4
    rendered = format_range_box_summary(
        box_narrow, price_format=config.price_format
    )
    assert "Too Narrow" in rendered
    assert "[Exhaustion Risk]" in rendered


def test_classify_all_five_market_regimes() -> None:
    """Uji kelima status MarketRegime termasuk edge-case flat box dengan micro-drift."""

    config = cfg.build_config("BTCUSDT")
    base = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    candles = [
        make_candle(i, "115", "95", open_=105, close=105, base=base)
        for i in range(10)
    ]
    atr = Decimal("10.0")  # range_tol = 3.5, eq_tol = 1.0

    # 1. Trending: HH + HL besar melebihi toleransi range (3.5)
    trend_swings = [
        SwingPoint(0, base, Decimal("90"), SwingType.LOW, "untested"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("110"), SwingType.HIGH, "broken"),
        SwingPoint(2, base + timedelta(hours=2), Decimal("100"), SwingType.LOW, "untested"),
        SwingPoint(3, base + timedelta(hours=3), Decimal("125"), SwingType.HIGH, "untested"),
    ]
    trend_box = detect_range_box(candles, trend_swings, Decimal("120"), config, atr=atr)
    assert (
        classify_market_regime(
            trend_swings, StructureClass.BULLISH, trend_box, config, atr=atr
        )
        is MarketRegime.TRENDING
    )

    # 2. Horizontal Range dengan micro-drift HH+HL dalam toleransi 0.35xATR (3.5)
    flat_drift_swings = [
        SwingPoint(0, base, Decimal("100.0"), SwingType.LOW, "untested"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("120.0"), SwingType.HIGH, "untested"),
        SwingPoint(2, base + timedelta(hours=2), Decimal("101.5"), SwingType.LOW, "untested"),
        SwingPoint(3, base + timedelta(hours=3), Decimal("121.5"), SwingType.HIGH, "untested"),
    ]
    flat_box = detect_range_box(
        candles, flat_drift_swings, Decimal("102"), config, atr=atr
    )
    assert (
        classify_market_regime(
            flat_drift_swings, StructureClass.BULLISH, flat_box, config, atr=atr
        )
        is MarketRegime.HORIZONTAL_RANGE
    )

    # 3. Contraction/Squeeze (LH + HL menyempit)
    squeeze_swings = [
        SwingPoint(0, base, Decimal("90"), SwingType.LOW, "untested"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("130"), SwingType.HIGH, "untested"),
        SwingPoint(2, base + timedelta(hours=2), Decimal("102"), SwingType.LOW, "untested"),
        SwingPoint(3, base + timedelta(hours=3), Decimal("118"), SwingType.HIGH, "untested"),
    ]
    squeeze_box = detect_range_box(
        candles, squeeze_swings, Decimal("110"), config, atr=atr
    )
    assert (
        classify_market_regime(
            squeeze_swings, StructureClass.RANGING, squeeze_box, config, atr=atr
        )
        is MarketRegime.CONTRACTION
    )

    # 4. Broadening/Chop (HH + LL melebar)
    broad_swings = [
        SwingPoint(0, base, Decimal("100"), SwingType.LOW, "untested"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("115"), SwingType.HIGH, "untested"),
        SwingPoint(2, base + timedelta(hours=2), Decimal("92"), SwingType.LOW, "untested"),
        SwingPoint(3, base + timedelta(hours=3), Decimal("125"), SwingType.HIGH, "untested"),
    ]
    broad_box = detect_range_box(
        candles, broad_swings, Decimal("110"), config, atr=atr
    )
    assert (
        classify_market_regime(
            broad_swings, StructureClass.RANGING, broad_box, config, atr=atr
        )
        is MarketRegime.BROADENING_CHOP
    )

    # 5. Breakout/Transition: batas Horizontal Range multi-touch baru broken (>= 2 close)
    breakout_candles = [
        make_candle(0, "120", "100", open_=105, close=115, base=base),
        make_candle(1, "120", "100", open_=115, close=105, base=base),
        make_candle(2, "120", "100", open_=105, close=118, base=base),
        make_candle(3, "120", "100", open_=118, close=104, base=base),
        make_candle(4, "126", "118", open_=119, close=124, base=base),
        make_candle(5, "129", "122", open_=124, close=128, base=base),
    ]
    broken_range_swings = [
        SwingPoint(0, base, Decimal("100.0"), SwingType.LOW, "untested"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("120.0"), SwingType.HIGH, "broken"),
        SwingPoint(2, base + timedelta(hours=2), Decimal("100.5"), SwingType.LOW, "untested"),
        SwingPoint(3, base + timedelta(hours=3), Decimal("120.2"), SwingType.HIGH, "broken"),
    ]
    bo_box = detect_range_box(
        breakout_candles, broken_range_swings, Decimal("128"), config, atr=atr
    )
    assert bo_box is not None
    assert bo_box.high_status == "broken"
    assert (
        classify_market_regime(
            broken_range_swings, StructureClass.RANGING, bo_box, config, atr=atr
        )
        is MarketRegime.BREAKOUT_TRANSITION
    )


# --------------------------------------------------------------------------
# 4. End-to-End Pipeline & Template Integration
# --------------------------------------------------------------------------


def test_range_mode_prompt_and_trawangan_compatibility(tmp_path: Path) -> None:
    """Pastikan prompt memuat playbook Range/Breakout, rubrik adaptif, dan mempertahankan kunci Trawangan."""

    prompt = cli.run(
        "BTCUSDT",
        htf_candles=60,
        mtf_candles=120,
        ltf_candles=100,
        output_dir=str(tmp_path),
        input_csv=str(HTF_CSV),
        htf_file=str(HTF_CSV),
        mtf_file=str(MTF_CSV),
        ltf_file=str(LTF_CSV),
    ).prompt

    # Fakta Layer A baru muncul untuk seluruh timeframe
    assert prompt.count("Regime pasar (mekanis):") == 3
    assert prompt.count("- Range Box:") == 3
    assert prompt.count("Kompresi volatilitas (rasio ATR vs rata-rata 50 bar):") == 3

    # Aturan playbook Range & Breakout tersedia lengkap
    assert "Mode Range Mean-Reversion (Horizontal Range)" in prompt
    assert "Mode Breakout (Ekspansi Pasca-Range)" in prompt
    assert "Extreme Zone Only" in prompt
    assert "Deviation-First (Wajib Sweep Segar)" in prompt
    assert "Middle Chop" in prompt

    # Kontrak 1 tabel tunggal & seluruh kunci parser Trawangan tetap utuh
    plan_section = prompt.split("## 5. Trading Plan", 1)[1]
    for key in (
        "| Bias |",
        "| Status Setup |",
        "| Entry 1 (Aggressive) |",
        "| Entry 2 (Moderate) |",
        "| Entry |",
        "| Alasan Entry |",
        "| Stop Loss |",
        "| Jarak Risiko (1R) |",
        "| Alasan SL |",
        "| TP1 |",
        "| R multiple TP1 |",
        "| Alasan TP1 |",
        "| TP2 |",
        "| R multiple TP2 |",
        "| Alasan TP2 |",
    ):
        assert key in plan_section

    # --no-atr tetap hanya menghapus 3 baris ATR(14): dan mempertahankan kompresi volatilitas
    no_atr_prompt = cli.run(
        "BTCUSDT",
        htf_candles=60,
        mtf_candles=120,
        ltf_candles=100,
        include_atr=False,
        output_dir=str(tmp_path / "no_atr"),
        input_csv=str(HTF_CSV),
        htf_file=str(HTF_CSV),
        mtf_file=str(MTF_CSV),
        ltf_file=str(LTF_CSV),
    ).prompt
    assert no_atr_prompt.count("ATR(14): ") == 0
    assert no_atr_prompt.count("Kompresi volatilitas (rasio ATR vs rata-rata 50 bar):") == 3

    # render_swings_table menyertakan (Nc) saat sweep_age_candles tersedia tanpa memecah 5 kolom CSV
    from smc_prompt.template_renderer import render_swings_table

    dt = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    swings_with_age = [
        SwingPoint(0, dt, Decimal("120"), SwingType.HIGH, "wick_sweep", sweep_age_candles=2),
        SwingPoint(1, dt + timedelta(hours=1), Decimal("100"), SwingType.LOW, "reclaim_sweep", sweep_age_candles=4),
    ]
    rendered_swings = render_swings_table(
        swings_with_age, htf=False, limit=5, price_format=cfg.PriceFormat(tick_decimals=2)
    )
    rows = rendered_swings.splitlines()
    assert len(rows) == 2
    assert len(rows[0].split(",")) == 5
    assert rows[0].endswith(",wick_sweep(2c)")
    assert rows[1].endswith(",reclaim_sweep(4c)")


def _make_horizontal_range_candles(
    count: int,
    *,
    base: datetime | None = None,
    volume: str = "500",
) -> list[Candle]:
    """Helper deterministik untuk membuat deret sideways datar 99..121."""

    start = base or datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc)
    cycle = [
        ("110", "105", "102"),
        ("106", "100", "101"),
        ("102", "99", "102"),
        ("112", "104", "110"),
        ("120", "114", "118"),
        ("121", "116", "116"),
        ("115", "108", "109"),
        ("106", "100", "101"),
    ]
    return [
        make_candle(
            i,
            high=cycle[i % len(cycle)][0],
            low=cycle[i % len(cycle)][1],
            open_=cycle[i % len(cycle)][2],
            close=cycle[i % len(cycle)][2],
            volume=volume,
            base=start,
        )
        for i in range(count)
    ]


def test_validate_setup_includes_regime_and_range_guards() -> None:
    """Pastikan mode validate menampilkan fakta regime/range dan cek Regime Shift / Exhaustion."""

    candles = _make_horizontal_range_candles(64)

    config = cfg.build_config("BTCUSDT", price_format=cfg.PriceFormat(tick_decimals=2))
    analysis, _, _ = analyze(
        candles,
        timeframe="1h",
        requested=64,
        current_price=Decimal("102"),
        config=config,
    )
    assert analysis.market_regime is MarketRegime.HORIZONTAL_RANGE
    assert analysis.range_box is not None
    assert analysis.range_box.high_touches >= 2
    assert analysis.range_box.low_touches >= 2
    assert analysis.range_box.zone == "EXTREME LOW (DISCOUNT)"
    assert analysis.volatility is not None

    structure_block = render_structure_context_block(
        analysis, "1h", Decimal("102"), config
    )
    assert "Regime Pasar (Mekanis): Horizontal Range" in structure_block
    assert "Range Box:" in structure_block
    assert "Kompresi Volatilitas (rasio ATR vs rata-rata 50 bar):" in structure_block

    spec = SetupSpec(
        symbol="BTCUSDT",
        direction="long",
        entry_price=Decimal("101"),
        tp_price=Decimal("110"),
        sl_price=Decimal("98"),
        order_status="unfilled",
    )
    front_run = analyze_setup(spec, candles, current_price=Decimal("102"))
    rendered = render_validation_prompt(
        front_run, candles, setup=spec, structure_block=structure_block
    )

    assert "Regime Pasar (Mekanis):" in rendered
    assert "Cek Regime Shift / Range Broken" in rendered
    assert "Cek Boundary Exhaustion" in rendered
    assert "Regime Shift" in rendered.split("### 1.", 1)[0]  # IS_UNFILLED guidance
    assert "`[STATUS: DOL REACHED / INVALIDATED]`" in rendered
    assert "batas Range Box penyangga sudah `broken` (*Regime Shift*)" in rendered


def test_detect_range_swings_preserves_horizontal_bounces_and_filters_micro_noise() -> None:
    """Pastikan detect_range_swings mempertahankan pantulan range datar dan menyaring noise mikro < 0.5xATR."""

    candles = _make_horizontal_range_candles(40)

    atr = Decimal("7.5")
    merged = detect_swings(candles, n=5, atr_value=atr, merge_mult=Decimal("0.5"))
    range_swings = detect_range_swings(
        candles, n=5, atr_value=atr, min_leg_atr_mult=Decimal("0.5")
    )

    # detect_swings standar menyusutkan pantulan datar ke 2 swing, sedangkan detect_range_swings menjaganya
    assert len(merged) == 2
    assert len(range_swings) >= 8
    assert [s.type for s in range_swings[:4]] == [
        SwingType.LOW,
        SwingType.HIGH,
        SwingType.LOW,
        SwingType.HIGH,
    ]

    # 2. Noise mikro (< 0.5 * ATR = 5.0) di tengah leg harus disaring keluar
    micro_candles = _series_from_hlc([
        ("105", "100", "101"),
        ("100", "95", "96"),    # idx 1: LOW 95
        ("106", "98", "105"),   # idx 2: micro HIGH 106 (selisih dr 95 = 11 >= 5)
        ("105", "103", "104"),  # idx 3: micro LOW 103 (selisih dr 106 = 3 < 5 -> noise, harus diabaikan!)
        ("120", "104", "119"),  # idx 4: HIGH 120 (lebih ekstrem dr 106 -> harus menggantikan 106!)
        ("115", "109", "110"),  # idx 5
        ("100", "94", "95"),    # idx 6: LOW 94
        ("108", "96", "107"),   # idx 7
    ])
    filtered_micro = detect_range_swings(
        micro_candles, n=3, atr_value=Decimal("10.0"), min_leg_atr_mult=Decimal("0.5")
    )
    assert [(s.type, s.price) for s in filtered_micro] == [
        (SwingType.LOW, Decimal("95")),
        (SwingType.HIGH, Decimal("120")),
        (SwingType.LOW, Decimal("94")),
    ]


# --------------------------------------------------------------------------
# 5. Regresi Bug Spesifik Code Review
# --------------------------------------------------------------------------


def test_fresh_deviation_sweep_preserved_when_wick_forms_new_fractal() -> None:
    """Pastikan deviation sweep segar (3c lalu) yang membentuk fractal baru tidak tertelan menjadi untested."""

    config = cfg.build_config("BTCUSDT")
    base = datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc)
    # 0..3: Low 100, High 120, Low 100.5, lalu candle 4 wick ke 120.8 (close 118 -> sweep!) diikuti 3 candle turun -> age 3c
    candles = [
        make_candle(0, "105", "100", open_="102", close="104", base=base),
        make_candle(1, "120", "110", open_="112", close="116", base=base),
        make_candle(2, "112", "100.5", open_="111", close="108", base=base),
        make_candle(3, "117", "107", open_="108", close="116", base=base),
        make_candle(4, "120.8", "114", open_="116", close="118", base=base),  # wick sweep thd 120.0 (idx 4)
        make_candle(5, "118", "112", open_="118", close="113", base=base),
        make_candle(6, "114", "109", open_="113", close="110", base=base),
        make_candle(7, "111", "107", open_="110", close="108", base=base),   # latest closed (idx 7 -> age 7-4 = 3c)
    ]
    swings = [
        SwingPoint(0, base, Decimal("100.0"), SwingType.LOW, "untested"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("120.0"), SwingType.HIGH, "wick_sweep", 3),
        SwingPoint(2, base + timedelta(hours=2), Decimal("100.5"), SwingType.LOW, "untested"),
        SwingPoint(4, base + timedelta(hours=4), Decimal("120.8"), SwingType.HIGH, "untested"),
    ]
    box = detect_range_box(
        candles, swings, Decimal("108"), config, atr=Decimal("5.0")  # tol = 1.75 >= 0.8
    )
    assert box is not None
    assert box.high == Decimal("120.8")
    assert box.high_touches == 2
    assert box.high_status == "wick_sweep"
    assert box.high_sweep_age == 3


def test_recent_broken_range_not_masked_by_older_active_cluster() -> None:
    """Klaster aktif lama dalam window tidak boleh menutupi range terbaru yang baru broken."""

    config = cfg.build_config("BTCUSDT")
    base = datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc)
    candles = [
        make_candle(0, "105", "95", open_="100", close="102", base=base),
        make_candle(1, "105", "96", open_="102", close="100", base=base),
        make_candle(2, "105.1", "97", open_="100", close="101", base=base),
        make_candle(3, "118", "108", open_="110", close="115", base=base),
        make_candle(4, "117", "107", open_="115", close="112", base=base),
        make_candle(5, "118.2", "109", open_="112", close="114", base=base),
        make_candle(6, "124", "117", open_="118", close="123", base=base),
        make_candle(7, "127", "121", open_="123", close="126", base=base),
    ]
    # Klaster lama (index 0,2) di 105 (untested, belum tersentuh turun) vs range terbaru (index 3,5) di 118 yang baru broken
    swings = [
        SwingPoint(0, base, Decimal("105.0"), SwingType.HIGH, "untested"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("95.0"), SwingType.LOW, "untested"),
        SwingPoint(2, base + timedelta(hours=2), Decimal("105.1"), SwingType.HIGH, "untested"),
        SwingPoint(3, base + timedelta(hours=3), Decimal("118.0"), SwingType.HIGH, "broken"),
        SwingPoint(4, base + timedelta(hours=4), Decimal("107.0"), SwingType.LOW, "untested"),
        SwingPoint(5, base + timedelta(hours=5), Decimal("118.2"), SwingType.HIGH, "broken"),
        SwingPoint(6, base + timedelta(hours=6), Decimal("107.5"), SwingType.LOW, "untested"),
    ]
    box = detect_range_box(candles, swings, Decimal("126"), config, atr=Decimal("4.0"))
    assert box is not None
    assert box.high == Decimal("118.2")
    assert box.high_status == "broken"
    assert (
        classify_market_regime(swings, StructureClass.RANGING, box, config, atr=Decimal("4.0"))
        is MarketRegime.BREAKOUT_TRANSITION
    )


def test_contraction_breakout_flat_triangles_and_post_trend_squeeze() -> None:
    """Uji breakout contraction, segitiga satu sisi datar (EQH+HL / LH+EQL), dan squeeze pasca-tren."""

    config = cfg.build_config("BTCUSDT")
    base = datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc)
    candles = [make_candle(i, "115", "95", open_="105", close="105", base=base) for i in range(6)]
    atr = Decimal("10.0")  # eq_tol = 1.0, range_tol = 3.5

    # 1. Contraction yang batas atasnya baru broken -> Breakout/Transition
    broken_squeeze = [
        SwingPoint(0, base, Decimal("90"), SwingType.LOW, "untested"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("130"), SwingType.HIGH, "untested"),
        SwingPoint(2, base + timedelta(hours=2), Decimal("102"), SwingType.LOW, "untested"),
        SwingPoint(3, base + timedelta(hours=3), Decimal("118"), SwingType.HIGH, "broken"),
    ]
    assert (
        classify_market_regime(broken_squeeze, StructureClass.RANGING, None, config, atr=atr)
        is MarketRegime.BREAKOUT_TRANSITION
    )

    # 2. Ascending triangle (EQH + HL) -> Contraction/Squeeze
    asc_tri = [
        SwingPoint(0, base, Decimal("90"), SwingType.LOW, "untested"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("120.0"), SwingType.HIGH, "untested"),
        SwingPoint(2, base + timedelta(hours=2), Decimal("102"), SwingType.LOW, "untested"),
        SwingPoint(3, base + timedelta(hours=3), Decimal("120.4"), SwingType.HIGH, "untested"),
    ]
    assert (
        classify_market_regime(asc_tri, StructureClass.BULLISH, None, config, atr=atr)
        is MarketRegime.CONTRACTION
    )

    # 3. Descending triangle (LH + EQL) -> Contraction/Squeeze
    desc_tri = [
        SwingPoint(0, base, Decimal("95.0"), SwingType.LOW, "untested"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("125"), SwingType.HIGH, "untested"),
        SwingPoint(2, base + timedelta(hours=2), Decimal("95.3"), SwingType.LOW, "untested"),
        SwingPoint(3, base + timedelta(hours=3), Decimal("112"), SwingType.HIGH, "untested"),
    ]
    assert (
        classify_market_regime(desc_tri, StructureClass.BEARISH, None, config, atr=atr)
        is MarketRegime.CONTRACTION
    )

    # 4. Post-trend squeeze meskipun structure_class (hasil merge) masih BULLISH -> tetap Contraction
    post_trend_sq = [
        SwingPoint(0, base, Decimal("90"), SwingType.LOW, "untested"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("130"), SwingType.HIGH, "untested"),
        SwingPoint(2, base + timedelta(hours=2), Decimal("105"), SwingType.LOW, "untested"),
        SwingPoint(3, base + timedelta(hours=3), Decimal("118"), SwingType.HIGH, "untested"),
    ]
    assert (
        classify_market_regime(post_trend_sq, StructureClass.BULLISH, None, config, atr=atr)
        is MarketRegime.CONTRACTION
    )


def test_cluster_diameter_capped_at_tolerance() -> None:
    """Rentang swing 0.60xATR (lebih lebar dari tol 0.35xATR) tidak boleh digabung menjadi 1 klaster."""

    config = cfg.build_config("BTCUSDT")
    base = datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc)
    candles = [make_candle(i, "125", "95", open_="105", close="105", base=base) for i in range(8)]
    # ATR = 10 -> tol = 3.5. Tiga high: 117.0, 120.0, 123.0 (selisih masing-masing 3.0 <= 3.5, diameter total 6.0 > 3.5)
    # Tidak boleh menggabungkan 117..123 menjadi 3 touches! Maksimal 2 touches (diameter <= 3.5).
    swings = [
        SwingPoint(0, base, Decimal("100"), SwingType.LOW, "untested"),
        SwingPoint(1, base + timedelta(hours=1), Decimal("117.0"), SwingType.HIGH, "untested"),
        SwingPoint(2, base + timedelta(hours=2), Decimal("100.5"), SwingType.LOW, "untested"),
        SwingPoint(3, base + timedelta(hours=3), Decimal("120.0"), SwingType.HIGH, "untested"),
        SwingPoint(4, base + timedelta(hours=4), Decimal("100.2"), SwingType.LOW, "untested"),
        SwingPoint(5, base + timedelta(hours=5), Decimal("123.0"), SwingType.HIGH, "untested"),
    ]
    box = detect_range_box(candles, swings, Decimal("110"), config, atr=Decimal("10.0"))
    assert box is not None
    assert box.high_touches <= 2
