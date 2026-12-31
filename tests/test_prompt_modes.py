"""Unit tests untuk mode optimasi token prompt (`full`, `compact`, `payload-only`)."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from click.testing import CliRunner

from smc_prompt import cli, config as cfg
from smc_prompt.errors import ConfigError
from smc_prompt.models import (
    AuxiliaryContext,
    MarketRegime,
    StructureClass,
    SwingType,
    TimeframeAnalysis,
)
from smc_prompt.setup_validator import SetupSpec, analyze_setup, render_validation_prompt
from smc_prompt.structure_analyzer import analyze
from smc_prompt.template_renderer import (
    _compute_regime_flags,
    build_payload,
    render,
    render_csv_table,
)

from .conftest import (
    GOLDEN_BYTES,
    GOLDEN_SHA256,
    HTF_CSV,
    LTF_CSV,
    MTF_CSV,
    make_candle,
    make_swing,
)


def _run_golden_mode(tmp_path: Path, prompt_mode: str, *, full_candles: bool = False) -> str:
    result = cli.run(
        "BTCUSDT",
        htf_candles=60,
        mtf_candles=120,
        ltf_candles=100,
        full_candles=full_candles,
        swing_lookback=5,
        distance_reference="nearest",
        include_atr=True,
        output_dir=str(tmp_path / prompt_mode),
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        input_csv=str(HTF_CSV),
        htf_file=str(HTF_CSV),
        mtf_file=str(MTF_CSV),
        ltf_file=str(LTF_CSV),
        prompt_mode=prompt_mode,
    )
    return result.prompt


def _extract_section_csv_rows(text: str, marker: str) -> list[str]:
    """Ambil baris CSV pertama dalam fenced block tepat sesudah ``marker``."""
    idx = text.index(marker)
    fence_start = text.index("```", idx)
    content_start = text.index("\n", fence_start) + 1
    fence_end = text.index("```", content_start)
    block = text[content_start:fence_end].strip()
    return [line for line in block.splitlines() if line.strip()]


def _make_dummy_tf_analysis(
    timeframe: str,
    regime: MarketRegime,
) -> TimeframeAnalysis:
    from smc_prompt.models import DistanceMetrics, ReferenceFacts

    sh = make_swing(10, "110", SwingType.HIGH)
    sl = make_swing(5, "90", SwingType.LOW)
    return TimeframeAnalysis(
        timeframe=timeframe,
        structure_class=StructureClass.BULLISH,
        swing_high=sh,
        swing_low=sl,
        dist_to_high=DistanceMetrics(sh, "+1.00% (+1.00)"),
        dist_to_low=DistanceMetrics(sl, "-1.00% (-1.00)"),
        atr=Decimal("2.0"),
        candle_count=20,
        closed_count=20,
        swings=(sl, sh),
        market_regime=regime,
        reference_facts=ReferenceFacts(
            recent_high="110.00",
            recent_low="90.00",
            nearest_high="110.00",
            nearest_low="90.00",
            window_high="110.00",
            window_low="90.00",
        ),
    )


def _render_compact_for_regimes(
    htf_regime: MarketRegime,
    mtf_regime: MarketRegime,
    ltf_regime: MarketRegime = MarketRegime.TRENDING,
    *,
    volume_available: bool = True,
    prompt_mode: str = cfg.PROMPT_MODE_COMPACT,
) -> str:
    cfg_obj = cfg.build_config(
        "BTCUSDT",
        prompt_mode=prompt_mode,
        volume_available=volume_available,
    )
    candles = [
        make_candle(i, high=str(102 + i), low=str(98 + i), open_=str(100 + i), close=str(101 + i), volume="250")
        for i in range(25)
    ]
    htf = _make_dummy_tf_analysis("1d", htf_regime)
    mtf = _make_dummy_tf_analysis("1h", mtf_regime)
    ltf = _make_dummy_tf_analysis("15m", ltf_regime)
    payload = build_payload(
        symbol="BTCUSDT",
        generated_at=datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc),
        current_price=Decimal("105.00"),
        htf=htf,
        mtf=mtf,
        ltf=ltf,
        htf_candles=candles,
        mtf_candles=candles,
        ltf_candles=candles,
        config=cfg_obj,
    )
    flags = _compute_regime_flags(htf, mtf, ltf)
    aux = AuxiliaryContext(
        derivatives_line="- Derivatif: Funding +0.01% | OI +2.5%",
        smt_context_line="- SSMT: Normal Bullish vs ETHUSDT | Triad (2/2)",
        qt_context_block="### Konteks QT\n- True Day Open (TDO): 100.00 | Daily Q2",
    )
    return render(
        payload,
        include_atr=True,
        auxiliary_context=aux,
        prompt_mode=prompt_mode,
        regime_flags=flags,
        volume_available=volume_available,
    ).text


def test_normalize_prompt_mode_and_invalid() -> None:
    assert cfg.normalize_prompt_mode(None) == "full"
    assert cfg.normalize_prompt_mode("") == "full"
    assert cfg.normalize_prompt_mode("  COMPACT ") == "compact"
    assert cfg.normalize_prompt_mode("payload-only") == "payload-only"
    with pytest.raises(ConfigError, match="--prompt-mode must be one of"):
        cfg.normalize_prompt_mode("ultra")


def test_build_config_smart_tiered_windowing() -> None:
    full_cfg = cfg.build_config("BTCUSDT", prompt_mode="full")
    assert (
        full_cfg.htf_render_candles,
        full_cfg.mtf_render_candles,
        full_cfg.ltf_render_candles,
    ) == (20, 30, 40)

    for mode in ("compact", "payload-only"):
        c = cfg.build_config("BTCUSDT", prompt_mode=mode)
        assert (c.htf_render_candles, c.mtf_render_candles, c.ltf_render_candles) == (8, 12, 20)
        # Fetch window tidak berubah agar kalkulasi struktur 100% identik.
        assert (c.htf_candles, c.mtf_candles, c.ltf_candles) == (90, 186, 192)

    full_candles_cfg = cfg.build_config("BTCUSDT", prompt_mode="compact", full_candles=True)
    assert (
        full_candles_cfg.htf_render_candles,
        full_candles_cfg.mtf_render_candles,
        full_candles_cfg.ltf_render_candles,
    ) == (20, 30, 40)

    override_cfg = cfg.build_config("BTCUSDT", prompt_mode="compact", htf_render_candles=15)
    assert override_cfg.htf_render_candles == 15
    assert override_cfg.mtf_render_candles == 12
    assert override_cfg.ltf_render_candles == 20


def test_golden_benchmark_byte_reduction_and_stability(tmp_path: Path) -> None:
    full_text = _run_golden_mode(tmp_path, "full")
    compact_text = _run_golden_mode(tmp_path, "compact")
    payload_text = _run_golden_mode(tmp_path, "payload-only")

    full_bytes = full_text.encode("utf-8")
    compact_bytes = compact_text.encode("utf-8")
    payload_bytes = payload_text.encode("utf-8")

    # Kompatibilitas mundur 100% pada mode default 'full'.
    assert hashlib.sha256(full_bytes).hexdigest() == GOLDEN_SHA256
    assert len(full_bytes) == GOLDEN_BYTES

    # Target penghematan byte pada spec.
    assert len(compact_bytes) <= 0.55 * len(full_bytes)
    assert len(payload_bytes) <= 0.30 * len(full_bytes)

    # Baris sinkronisasi protokol pada payload-only (offline CSV => FlowState-MCP: NONE).
    first_line = payload_text.splitlines()[0]
    assert (
        first_line
        == f"> Protocol: {cfg.SKILL_PROTOCOL_VERSION} | Mode: ANALYSIS | Cost-Model: CRYPTO_PERP | FlowState-MCP: NONE"
    )

    # Pastikan tidak ada placeholder tersisa & kontrak LF bersih.
    for text in (compact_text, payload_text):
        assert "\r" not in text
        assert text.endswith("\n") and not text.endswith("\n\n")
        assert "{{" not in text and "}}" not in text

    # Pastikan fakta krusial tetap ada utuh di compact & payload-only.
    for label in ("HTF (Daily)", "MTF (4H)", "LTF (1H)"):
        assert label in compact_text
        assert label in payload_text
    for key in ("Dealing Range", "Range Box", "EQH:", "EQL:", "Swings", "FVG", "OB"):
        assert key in compact_text
        assert key in payload_text

    # Smart tiered candle windowing: 8 / 12 / 20 baris CSV.
    assert len(_extract_section_csv_rows(compact_text, "CSV (8c):")) == 8
    assert len(_extract_section_csv_rows(compact_text, "CSV (12c):")) == 12
    assert len(_extract_section_csv_rows(compact_text, "CSV (20c):")) == 20
    assert len(_extract_section_csv_rows(payload_text, "CSV (8c,")) == 8
    assert len(_extract_section_csv_rows(payload_text, "CSV (12c,")) == 12
    assert len(_extract_section_csv_rows(payload_text, "CSV (20c,")) == 20

    # --full-candles tetap menimpa window compact.
    payload_full_candles = _run_golden_mode(tmp_path, "payload-only", full_candles=True)
    assert len(_extract_section_csv_rows(payload_full_candles, "CSV (60c,")) == 60
    assert len(_extract_section_csv_rows(payload_full_candles, "CSV (120c,")) == 120
    assert len(_extract_section_csv_rows(payload_full_candles, "CSV (100c,")) == 100


def test_conditional_regime_pruning_compact() -> None:
    trending_text = _render_compact_for_regimes(
        MarketRegime.TRENDING, MarketRegime.TRENDING
    )
    assert "Mode Range Mean-Reversion" not in trending_text
    assert "Extreme Zone Only" not in trending_text
    assert "Deviation-First" not in trending_text
    assert "Contraction/Squeeze" not in trending_text
    assert "Broadening/Chop" not in trending_text
    # Konteks wajib tetap muncul.
    assert "True Day Open (TDO)" in trending_text
    assert "SSMT: Normal Bullish vs ETHUSDT" in trending_text
    assert "Derivatif: Funding +0.01%" in trending_text
    assert "Price: 105.00" in trending_text

    # Pastikan fakta krusial identik juga hadir pada payload-only.
    payload_ctx_text = _render_compact_for_regimes(
        MarketRegime.TRENDING,
        MarketRegime.TRENDING,
        prompt_mode=cfg.PROMPT_MODE_PAYLOAD_ONLY,
    )
    assert "True Day Open (TDO)" in payload_ctx_text
    assert "SSMT: Normal Bullish vs ETHUSDT" in payload_ctx_text
    assert "Derivatif: Funding +0.01%" in payload_ctx_text
    assert "Price: 105.00" in payload_ctx_text

    range_text = _render_compact_for_regimes(
        MarketRegime.TRENDING, MarketRegime.HORIZONTAL_RANGE
    )
    assert "Mode Range Mean-Reversion" in range_text
    assert "Extreme Zone Only" in range_text
    assert "Deviation-First" in range_text

    squeeze_text = _render_compact_for_regimes(
        MarketRegime.CONTRACTION, MarketRegime.TRENDING
    )
    assert "Contraction/Squeeze" in squeeze_text
    assert "Mode Range Mean-Reversion" not in squeeze_text

    chop_text = _render_compact_for_regimes(
        MarketRegime.BROADENING_CHOP, MarketRegime.TRENDING
    )
    assert "Broadening/Chop" in chop_text
    assert "NO VALID SETUP" in chop_text


def test_conditional_volume_omission_in_compact_and_payload_only() -> None:
    candles = [
        make_candle(
            i,
            high=str(1.1050 + i * 0.001),
            low=str(1.1000 + i * 0.001),
            open_=str(1.1010 + i * 0.001),
            close=str(1.1040 + i * 0.001),
            volume="0",
        )
        for i in range(5)
    ]
    csv_no_vol = render_csv_table(candles, htf=False, compact=True, include_volume=False)
    for row in csv_no_vol.splitlines():
        cols = row.split(",")
        assert len(cols) == 5
        # Format timestamp ringkas MM-DD HH:MM (tanpa prefiks YYYY-).
        assert len(cols[0]) == 11 and cols[0][2] == "-"

    csv_with_vol = render_csv_table(candles, htf=False, compact=False, include_volume=True)
    for row in csv_with_vol.splitlines():
        assert len(row.split(",")) == 6

    for mode in ("compact", "payload-only"):
        rendered = _render_compact_for_regimes(
            MarketRegime.TRENDING,
            MarketRegime.TRENDING,
            volume_available=False,
            prompt_mode=mode,
        )
        assert "stamp,o,h,l,c" in rendered
        assert "stamp,o,h,l,c,v" not in rendered
        assert "Volume Spike = yes" not in rendered
        rows = _extract_section_csv_rows(rendered, "CSV (20c")
        assert len(rows) == 20
        assert all(len(r.split(",")) == 5 for r in rows)


def test_validate_setup_prompt_modes_and_range_checks(tmp_path: Path) -> None:
    candles = [
        make_candle(i, high=str(110 + i * 0.2), low=str(100 + i * 0.2), open_=str(102 + i * 0.2), close=str(108 + i * 0.2))
        for i in range(25)
    ]
    spec = SetupSpec(
        symbol="BTCUSDT",
        direction="long",
        entry_price=Decimal("100"),
        tp_price=Decimal("120"),
        sl_price=Decimal("95"),
        order_status="unfilled",
    )
    analysis = analyze_setup(spec, candles)

    full_val = render_validation_prompt(analysis, candles, prompt_mode="full")
    compact_no_range = render_validation_prompt(
        analysis, candles, prompt_mode="compact", has_range_regime=False
    )
    compact_with_range = render_validation_prompt(
        analysis, candles, prompt_mode="compact", has_range_regime=True
    )
    payload_val = render_validation_prompt(
        analysis,
        candles,
        prompt_mode="payload-only",
        volume_available=False,
        is_fx_cfd_cost_model=True,
    )

    assert "Cek Regime Shift / Range Broken" in full_val
    assert "Cek Regime Shift / Range Broken" not in compact_no_range
    assert "Cek Boundary Exhaustion" not in compact_no_range
    assert "Cek Regime Shift / Range Broken" in compact_with_range
    assert "Cek Boundary Exhaustion" in compact_with_range

    assert payload_val.splitlines()[0] == (
        f"> Protocol: {cfg.SKILL_PROTOCOL_VERSION} | Mode: VALIDATE | Order-Status: UNFILLED | Cost-Model: FX_CFD | FlowState-MCP: NONE"
    )
    assert "### CSV (15m, datetime(UTC),open,high,low,close)" in payload_val
    assert ",volume)" not in payload_val
    assert len(payload_val.encode("utf-8")) < len(full_val.encode("utf-8")) * 0.40

    # Uji smart validate windowing 25 candle via cli.run offline.
    res_val_compact = cli.run(
        "BTCUSDT",
        validate_setup=True,
        unfilled=True,
        entry=90000.0,
        tp=95000.0,
        sl=88000.0,
        validate_interval="1h",
        input_csv=str(LTF_CSV),
        output_dir=str(tmp_path / "val"),
        prompt_mode="payload-only",
    )
    assert "(1H, 25c)" in res_val_compact.prompt


def test_cli_prompt_mode_flag_env_precedence_and_dry_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = CliRunner()
    monkeypatch.setenv("SMC_PROMPT_MODE", "payload-only")

    res_env = runner.invoke(cli.main, ["BTCUSDT", "--dry-run"])
    assert res_env.exit_code == 0
    assert "prompt_mode=payload-only" in res_env.output
    assert "render_candles=8/12/20" in res_env.output

    # Flag CLI harus mengalahkan env SMC_PROMPT_MODE.
    res_flag = runner.invoke(
        cli.main, ["BTCUSDT", "--prompt-mode", "compact", "--dry-run"]
    )
    assert res_flag.exit_code == 0
    assert "prompt_mode=compact" in res_flag.output
    assert "render_candles=8/12/20" in res_flag.output


def test_skill_protocol_version_and_resolve_flowstate_mcp_hint() -> None:
    assert cfg.SKILL_PROTOCOL_VERSION == "smc-analyst/v2"
    assert cfg.resolve_flowstate_mcp_hint("CRYPTO_PERP", "binance") == "OPTIONAL"
    assert cfg.resolve_flowstate_mcp_hint("CRYPTO_PERP", "bitunix") == "OPTIONAL"
    assert cfg.resolve_flowstate_mcp_hint("CRYPTO_PERP", "offline-csv") == "NONE"
    assert cfg.resolve_flowstate_mcp_hint("CRYPTO_PERP", "Offline CSV") == "NONE"
    assert (
        cfg.resolve_flowstate_mcp_hint("CRYPTO_PERP", "Binance", is_offline=True)
        == "NONE"
    )
    assert cfg.resolve_flowstate_mcp_hint("FX_CFD", "mt5") == "NONE"
    assert cfg.resolve_flowstate_mcp_hint("FX_CFD", "bitunix-cfd") == "NONE"


def test_flowstate_mcp_hint_in_analysis_and_validate_modes() -> None:
    cfg_obj = cfg.build_config("BTCUSDT", prompt_mode="payload-only")
    candles = [
        make_candle(
            i,
            high=str(102 + i),
            low=str(98 + i),
            open_=str(100 + i),
            close=str(101 + i),
            volume="250",
        )
        for i in range(25)
    ]
    htf = _make_dummy_tf_analysis("1d", MarketRegime.TRENDING)
    mtf = _make_dummy_tf_analysis("1h", MarketRegime.TRENDING)
    ltf = _make_dummy_tf_analysis("15m", MarketRegime.TRENDING)
    payload = build_payload(
        symbol="BTCUSDT",
        generated_at=datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc),
        current_price=Decimal("105.00"),
        htf=htf,
        mtf=mtf,
        ltf=ltf,
        htf_candles=candles,
        mtf_candles=candles,
        ltf_candles=candles,
        config=cfg_obj,
    )
    flags = _compute_regime_flags(htf, mtf, ltf)
    aux_with_smt = AuxiliaryContext(
        smt_context_line="- SSMT: Normal Bullish vs ETHUSDT | Triad (2/2)"
    )
    aux_without_smt = AuxiliaryContext()

    # ANALYSIS: payload-only
    an_payload_live = render(
        payload,
        provider_name="Binance",
        is_fx_cfd_cost_model=False,
        is_offline=False,
        prompt_mode="payload-only",
        regime_flags=flags,
    ).text
    assert an_payload_live.splitlines()[0] == (
        "> Protocol: smc-analyst/v2 | Mode: ANALYSIS | Cost-Model: CRYPTO_PERP | FlowState-MCP: OPTIONAL"
    )

    an_payload_fx = render(
        payload,
        provider_name="Bitunix CFD",
        is_fx_cfd_cost_model=True,
        is_offline=False,
        prompt_mode="payload-only",
        regime_flags=flags,
    ).text
    assert an_payload_fx.splitlines()[0].endswith("Cost-Model: FX_CFD | FlowState-MCP: NONE")

    an_payload_offline = render(
        payload,
        provider_name="Binance",
        is_fx_cfd_cost_model=False,
        is_offline=True,
        prompt_mode="payload-only",
        regime_flags=flags,
    ).text
    assert an_payload_offline.splitlines()[0].endswith("Cost-Model: CRYPTO_PERP | FlowState-MCP: NONE")

    an_payload_offline_label = render(
        payload,
        provider_name="Offline CSV",
        is_fx_cfd_cost_model=False,
        is_offline=False,
        prompt_mode="payload-only",
        regime_flags=flags,
    ).text
    assert an_payload_offline_label.splitlines()[0].endswith("Cost-Model: CRYPTO_PERP | FlowState-MCP: NONE")

    # ANALYSIS: compact & full (dengan/tanpa SMT_CONTEXT_LINE)
    for mode in ("compact", "full"):
        live_no_smt = render(
            payload,
            provider_name="Binance",
            auxiliary_context=aux_without_smt,
            is_fx_cfd_cost_model=False,
            is_offline=False,
            prompt_mode=mode,
            regime_flags=flags,
        ).text
        assert "FlowState-MCP (OPTIONAL):" in live_no_smt
        assert "(plus `correlation` karena tanpa SMT manual)" in live_no_smt

        live_with_smt = render(
            payload,
            provider_name="Binance",
            auxiliary_context=aux_with_smt,
            is_fx_cfd_cost_model=False,
            is_offline=False,
            prompt_mode=mode,
            regime_flags=flags,
        ).text
        assert "FlowState-MCP (OPTIONAL):" in live_with_smt
        assert "correlation" not in live_with_smt

        fx_text = render(
            payload,
            provider_name="Bitunix CFD",
            is_fx_cfd_cost_model=True,
            is_offline=False,
            prompt_mode=mode,
            regime_flags=flags,
        ).text
        assert "FlowState-MCP (OPTIONAL):" not in fx_text

        offline_text = render(
            payload,
            provider_name="offline-csv",
            is_fx_cfd_cost_model=False,
            is_offline=False,
            prompt_mode=mode,
            regime_flags=flags,
        ).text
        assert "FlowState-MCP (OPTIONAL):" not in offline_text

        offline_label_text = render(
            payload,
            provider_name="Offline CSV",
            is_fx_cfd_cost_model=False,
            is_offline=False,
            prompt_mode=mode,
            regime_flags=flags,
        ).text
        assert "FlowState-MCP (OPTIONAL):" not in offline_label_text

    # VALIDATE: payload-only, compact, dan full
    spec = SetupSpec(
        symbol="BTCUSDT",
        direction="long",
        entry_price=Decimal("100"),
        tp_price=Decimal("120"),
        sl_price=Decimal("95"),
        order_status="unfilled",
    )
    analysis = analyze_setup(spec, candles)

    val_payload_live = render_validation_prompt(
        analysis,
        candles,
        provider_label="Binance",
        is_fx_cfd_cost_model=False,
        is_offline=False,
        prompt_mode="payload-only",
    )
    assert val_payload_live.splitlines()[0] == (
        "> Protocol: smc-analyst/v2 | Mode: VALIDATE | Order-Status: UNFILLED | Cost-Model: CRYPTO_PERP | FlowState-MCP: OPTIONAL"
    )

    val_payload_offline = render_validation_prompt(
        analysis,
        candles,
        provider_label="Binance",
        is_fx_cfd_cost_model=False,
        is_offline=True,
        prompt_mode="payload-only",
    )
    assert val_payload_offline.splitlines()[0].endswith("Cost-Model: CRYPTO_PERP | FlowState-MCP: NONE")

    for mode in ("compact", "full"):
        val_live_no_smt = render_validation_prompt(
            analysis,
            candles,
            provider_label="Binance",
            auxiliary_context=aux_without_smt,
            is_fx_cfd_cost_model=False,
            is_offline=False,
            prompt_mode=mode,
        )
        assert "FlowState-MCP (OPTIONAL):" in val_live_no_smt
        assert "(plus `correlation` karena tanpa SMT manual)" in val_live_no_smt

        val_live_with_smt = render_validation_prompt(
            analysis,
            candles,
            provider_label="Binance",
            auxiliary_context=aux_with_smt,
            is_fx_cfd_cost_model=False,
            is_offline=False,
            prompt_mode=mode,
        )
        assert "FlowState-MCP (OPTIONAL):" in val_live_with_smt
        assert "correlation" not in val_live_with_smt

        val_fx = render_validation_prompt(
            analysis,
            candles,
            provider_label="MT5",
            is_fx_cfd_cost_model=True,
            is_offline=False,
            prompt_mode=mode,
        )
        assert "FlowState-MCP (OPTIONAL):" not in val_fx

        val_offline = render_validation_prompt(
            analysis,
            candles,
            provider_label="Binance",
            is_fx_cfd_cost_model=False,
            is_offline=True,
            prompt_mode=mode,
        )
        assert "FlowState-MCP (OPTIONAL):" not in val_offline
