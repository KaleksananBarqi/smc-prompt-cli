"""Pengujian unit dan integrasi offline untuk jembatan JSON QuarterlyTheory.pine <-> CLI."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from smc_prompt import cli, config as cfg
from smc_prompt.errors import ConfigError, NetworkError
from smc_prompt.quarterly_theory import (
    AsiaQ1Range,
    QuarterlyPriceContext,
    TrueOpenLevel,
    describe_qt_moment,
    format_qt_context_block,
)
from smc_prompt.qt_bridge import (
    SCHEMA_VERSION,
    load_qt_state_json,
    merge_qt_context_with_bridge,
    serialize_qt_state,
    write_qt_state_json,
)

from .conftest import HTF_CSV, LTF_CSV, MTF_CSV


def _sample_qt_context(moment_utc: datetime) -> QuarterlyPriceContext:
    snap, _ = describe_qt_moment(moment_utc)
    return QuarterlyPriceContext(
        snapshot=snap,
        true_opens=(
            TrueOpenLevel("TWO", "Sen 18:00", Decimal("95000"), "open", "DI ATAS", Decimal("1.5")),
            TrueOpenLevel("TDO", "00:00", Decimal("96000"), "open", "DI ATAS", Decimal("0.5")),
            TrueOpenLevel("TLO", "01:30", None, "n/a (butuh <=30m)"),
            TrueOpenLevel("TNYO", "07:30", None, "n/a (butuh <=30m)"),
        ),
        asia_q1=AsiaQ1Range(
            high=Decimal("96200"),
            low=Decimal("95400"),
            mid=Decimal("95800"),
            width=Decimal("800"),
            barometer="Normal",
            atr_ratio=Decimal("0.55"),
            high_status="untested",
            low_status="untested",
        ),
    )


def test_qt_bridge_serialize_write_load_roundtrip(tmp_path: Path) -> None:
    now_utc = datetime(2026, 12, 8, 15, 15, tzinfo=timezone.utc)
    ctx = _sample_qt_context(now_utc)
    out_file = tmp_path / "nested" / "qt_state.json"

    written = write_qt_state_json(out_file, ctx, symbol="BTCUSDT", timeframe="15m")
    assert written.is_file()

    raw = json.loads(written.read_text(encoding="utf-8"))
    assert raw["schema_version"] == SCHEMA_VERSION
    assert raw["symbol"] == "BTCUSDT"
    assert raw["true_opens"]["TWO"] == "95000"
    assert raw["asia_q1_range"]["high"] == "96200"
    assert raw["asia_q1_range"]["high_status"] == "untested"
    assert raw["asia_q1_range"]["low_status"] == "untested"
    assert raw["session_ranges"]["london_q2"] == {"high": None, "low": None}

    loaded, warns = load_qt_state_json(written, expected_symbol="BTCUSDT")
    assert warns == []
    assert loaded.true_opens["TWO"] == Decimal("95000")
    assert loaded.asia_q1 is not None
    assert loaded.asia_q1.high == Decimal("96200")
    assert loaded.asia_q1.low == Decimal("95400")
    assert loaded.asia_q1.high_status == "untested"
    assert loaded.asia_q1.low_status == "untested"
    assert loaded.cycles["daily"] == ctx.snapshot.daily_quarter


def test_qt_bridge_validation_errors_and_symbol_mismatch(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.json"
    with pytest.raises(ConfigError, match="tidak ditemukan"):
        load_qt_state_json(missing)

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ConfigError, match="Format JSON tidak valid"):
        load_qt_state_json(bad_json)

    wrong_schema = tmp_path / "wrong_schema.json"
    wrong_schema.write_text(json.dumps({"schema_version": "unknown.v0"}), encoding="utf-8")
    with pytest.raises(ConfigError, match="schema_version"):
        load_qt_state_json(wrong_schema)

    bad_range = tmp_path / "bad_range.json"
    bad_range.write_text(
        json.dumps(
            {
                "schema_version": SCHEMA_VERSION,
                "symbol": "ETHUSDT",
                "asia_q1_range": {"high": "100", "low": "200"},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="high .* < low"):
        load_qt_state_json(bad_range)

    mismatch_file = tmp_path / "mismatch.json"
    mismatch_file.write_text(
        json.dumps({"schema_version": SCHEMA_VERSION, "symbol": "EURUSD"}),
        encoding="utf-8",
    )
    _, warns = load_qt_state_json(mismatch_file, expected_symbol="BTCUSDT")
    assert len(warns) == 1
    assert "EURUSD" in warns[0]


def test_qt_bridge_merge_backfills_missing_levels_and_checks_parity(tmp_path: Path) -> None:
    now_utc = datetime(2026, 12, 8, 15, 15, tzinfo=timezone.utc)
    snap, _ = describe_qt_moment(now_utc)
    # CLI punya TDO & TWO, namun TLO, TNYO, dan Asia Q1 kosong (mis. chart 1h/4h)
    partial_ctx = QuarterlyPriceContext(
        snapshot=snap,
        true_opens=(
            TrueOpenLevel("TWO", "Sen 18:00", Decimal("95000"), "open", "DI ATAS", Decimal("1.0")),
            TrueOpenLevel("TDO", "00:00", Decimal("96000"), "open", "DI ATAS", Decimal("0.2")),
            TrueOpenLevel("TLO", "01:30", None, "n/a (butuh <=30m)"),
            TrueOpenLevel("TNYO", "07:30", None, "n/a (butuh <=30m)"),
        ),
        asia_q1=None,
    )

    bridge_path = tmp_path / "pine_export.json"
    bridge_payload = serialize_qt_state(
        _sample_qt_context(now_utc),
        symbol="BTCUSDT",
        timeframe="15m",
        source="QuarterlyTheory.pine",
    )
    bridge_payload["true_opens"]["TLO"] = "95750"
    bridge_payload["true_opens"]["TNYO"] = "96100"
    bridge_payload["true_opens"]["NY0830"] = "96150"
    # Simulasikan mismatch siklus harian untuk memicu peringatan audit silang
    bridge_payload["cycles"]["daily"] = "Q1" if snap.daily_quarter != "Q1" else "Q2"
    bridge_path.write_text(json.dumps(bridge_payload), encoding="utf-8")

    bridge_state, load_warns = load_qt_state_json(bridge_path, expected_symbol="BTCUSDT")
    assert load_warns == []

    merged, merge_warns = merge_qt_context_with_bridge(
        partial_ctx,
        bridge_state,
        current_price=Decimal("96200"),
        htf_atr=Decimal("2000"),
    )
    by_code = {lvl.code: lvl for lvl in merged.true_opens}
    assert by_code["TLO"].price == Decimal("95750")
    assert by_code["TLO"].cross_note == "QT-Bridge"
    assert by_code["TNYO"].price == Decimal("96100")
    assert any(lvl.code == "NY0830" and lvl.price == Decimal("96150") for lvl in merged.extended_true_opens)
    assert merged.asia_q1 is not None
    assert merged.asia_q1.high == Decimal("96200")
    assert merged.asia_q1.barometer == "Normal"
    assert any("Perbedaan Pine vs CLI" in w and "daily" in w for w in merge_warns)

    block = format_qt_context_block(merged, price_format=cfg.PriceFormat(tick_decimals=1))
    assert "QT Bridge (Pine)" in block
    assert "TLO (01:30): 95750.0" in block
    assert "Backfill: TLO, TNYO, NY0830, AsiaQ1" in block
    assert "QT Bridge Parity: DIFF" in block


def test_cli_offline_export_and_import_qt_json_never_hits_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(*args, **kwargs):
        raise NetworkError("network access is forbidden in offline mode")

    monkeypatch.setattr("smc_prompt.provider_factory.DataFetcher", _boom)

    exported_json = tmp_path / "cli_qt_state.json"
    out_dir = tmp_path / "out"
    res1 = cli.run(
        "BTCUSDT",
        htf_candles=60,
        mtf_candles=120,
        ltf_candles=100,
        output_dir=str(out_dir),
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        input_csv=str(HTF_CSV),
        htf_file=str(HTF_CSV),
        mtf_file=str(MTF_CSV),
        ltf_file=str(LTF_CSV),
        export_qt_json=str(exported_json),
    )
    assert exported_json.is_file()
    assert Path(res1.output_path).is_file()

    # Modifikasi JSON ekspor seolah berasal dari QuarterlyTheory.pine untuk backfill TLO
    data = json.loads(exported_json.read_text(encoding="utf-8"))
    data["source"] = "QuarterlyTheory.pine"
    data["true_opens"]["TLO"] = "98765.5"
    pine_json = tmp_path / "from_pine.json"
    pine_json.write_text(json.dumps(data), encoding="utf-8")

    res2 = cli.run(
        "BTCUSDT",
        htf_candles=60,
        mtf_candles=120,
        ltf_candles=100,
        output_dir=str(out_dir / "run2"),
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        input_csv=str(HTF_CSV),
        htf_file=str(HTF_CSV),
        mtf_file=str(MTF_CSV),
        ltf_file=str(LTF_CSV),
        qt_json=str(pine_json),
    )
    assert "QT Bridge (Pine)" in res2.prompt
    assert "98765.5" in res2.prompt
    assert "QT-Bridge" in res2.prompt

    # Mode --validate-setup offline juga mendukung --qt-json dan --export-qt-json
    val_export = tmp_path / "val_qt.json"
    res_val = cli.run(
        "BTCUSDT",
        validate_setup=True,
        direction="long",
        unfilled=True,
        entry=95000.0,
        tp=105000.0,
        sl=90000.0,
        validate_interval="1h",
        validate_candles=40,
        output_dir=str(out_dir / "val"),
        input_csv=str(LTF_CSV),
        htf_file=str(HTF_CSV),
        mtf_file=str(MTF_CSV),
        ltf_file=str(LTF_CSV),
        qt_json=str(pine_json),
        export_qt_json=str(val_export),
    )
    assert val_export.is_file()
    assert "QT Bridge (Pine)" in res_val.prompt


def test_quarterly_theory_pine_contains_bridge_schema_and_no_security() -> None:
    pine_path = Path(__file__).resolve().parent.parent / "integrations" / "pinescript" / "QuarterlyTheory.pine"
    text = pine_path.read_text(encoding="utf-8")
    assert "smc_qt_state.v1" in text
    assert "enableBridgeJson" in text
    assert "buildQtStateJson()" in text
    assert "request.security(" not in text
    # Pastikan fitur deteksi sweep Asia Q1, alert, & status bridge tersedia
    assert "asiaHighSwept" in text
    assert "asiaLowSwept" in text
    assert "alertcondition(trigAsiaHighSweep" in text
    assert "alertcondition(trigAsiaLowSweep" in text
    assert "alertcondition(trigAsiaAnySweep" in text
    assert "high_status" in text
    assert "low_status" in text


def test_qt_bridge_weekend_tokens_and_partial_range_and_level_parity(tmp_path: Path) -> None:
    from smc_prompt.qt_bridge import normalize_cycle_token

    # Token akhir pekan dari Pine ("Akhir Pekan", "Q0") harus setara "Jumat (Non-Q)" dari CLI
    for raw in ("Akhir Pekan", "Q0", "Jumat (Non-Q)", "Fri"):
        assert normalize_cycle_token(raw) == "NON-Q"
    assert normalize_cycle_token("Q2 (Selasa)") == "Q2"

    now_utc = datetime(2026, 12, 8, 15, 15, tzinfo=timezone.utc)
    ctx = _sample_qt_context(now_utc)
    payload = serialize_qt_state(ctx, symbol="BTCUSDT", timeframe="15m")
    payload["asia_q1_range"] = {"high": "96200", "low": None}  # hanya salah satu terisi
    payload["true_opens"]["TDO"] = "97000"  # beda >0.05% dari CLI (96000)
    f = tmp_path / "p.json"
    f.write_text(json.dumps(payload), encoding="utf-8")

    state, warns = load_qt_state_json(f, expected_symbol="BTCUSDT")
    assert state.asia_q1 is None
    assert any("asia_q1_range" in w and "diabaikan" in w for w in warns)

    _, merge_warns = merge_qt_context_with_bridge(ctx, state, current_price=Decimal("96200"))
    assert any("TDO: Pine=97000 vs CLI=96000" in w for w in merge_warns)


def test_cli_bridge_warns_when_qt_context_unavailable(tmp_path: Path) -> None:
    from smc_prompt.qt_bridge import resolve_qt_context_and_bridge

    active_ctx, block, warnings, exported_path = resolve_qt_context_and_bridge(
        None,
        loaded_bridge=None,
        load_warnings=[],
        export_qt_json=str(tmp_path / "x.json"),
        symbol="BTCUSDT",
        timeframe="1h",
        current_price=Decimal("1"),
        price_format=cfg.PriceFormat(tick_decimals=1),
    )
    assert active_ctx is None
    assert block == ""
    assert exported_path is None
    assert any("QT Bridge" in w and "dilewati" in w for w in warnings)
    assert not (tmp_path / "x.json").exists()


def test_qt_bridge_asia_sweep_status_roundtrip_and_backward_compat(tmp_path: Path) -> None:
    now_utc = datetime(2026, 12, 8, 15, 15, tzinfo=timezone.utc)
    snap, _ = describe_qt_moment(now_utc)
    partial_ctx = QuarterlyPriceContext(
        snapshot=snap,
        true_opens=(
            TrueOpenLevel("TWO", "Sen 18:00", Decimal("95000"), "open", "DI ATAS", Decimal("1.0")),
            TrueOpenLevel("TDO", "00:00", Decimal("96000"), "open", "DI ATAS", Decimal("0.2")),
            TrueOpenLevel("TLO", "01:30", None, "n/a (butuh <=30m)"),
            TrueOpenLevel("TNYO", "07:30", None, "n/a (butuh <=30m)"),
        ),
        asia_q1=None,
    )

    def _load_and_merge(name: str, asia_obj: dict[str, str | None]):
        payload = {
            "schema_version": SCHEMA_VERSION,
            "source": "QuarterlyTheory.pine",
            "symbol": "BTCUSDT",
            "timeframe": "15m",
            "cycles": {"daily": snap.daily_quarter},
            "in_macro": False,
            "true_opens": {},
            "asia_q1_range": asia_obj,
            "session_ranges": {},
        }
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        state, load_warns = load_qt_state_json(path, expected_symbol="BTCUSDT")
        assert load_warns == []
        merged, merge_warns = merge_qt_context_with_bridge(
            partial_ctx, state, current_price=Decimal("47570.1")
        )
        assert merge_warns == []
        return state, merged

    # 1. Round-trip serialize_qt_state -> write -> load dengan status sweep non-default
    swept_ctx = QuarterlyPriceContext(
        snapshot=snap,
        true_opens=partial_ctx.true_opens,
        asia_q1=AsiaQ1Range(
            high=Decimal("48064.7"),
            low=Decimal("46529.1"),
            mid=Decimal("47296.9"),
            width=Decimal("1535.6"),
            barometer="Normal",
            atr_ratio=Decimal("0.60"),
            high_status="wick_sweep",
            low_status="untested",
        ),
    )
    rt_path = write_qt_state_json(tmp_path / "rt_swept.json", swept_ctx, symbol="BTCUSDT", timeframe="15m")
    rt_state, rt_warns = load_qt_state_json(rt_path, expected_symbol="BTCUSDT")
    assert rt_warns == []
    assert rt_state.asia_q1 is not None
    assert rt_state.asia_q1.high_status == "wick_sweep"
    assert rt_state.asia_q1.low_status == "untested"

    # 2. Backfill dari payload Pine dengan high_status & low_status
    state, merged = _load_and_merge(
        "pine_with_status",
        {"high": "48064.7", "low": "46529.1", "high_status": "wick_sweep", "low_status": "untested"},
    )
    assert state.asia_q1 is not None
    assert merged.asia_q1 is not None
    assert merged.asia_q1.high_status == "wick_sweep(QT-Bridge)"
    assert merged.asia_q1.low_status == "untested(QT-Bridge)"
    assert merged.asia_q1.is_forming is False

    # 3. Backward compatibility: payload lama tanpa high_status & low_status
    legacy_state, legacy_merged = _load_and_merge(
        "pine_legacy",
        {"high": "48064.7", "low": "46529.1"},
    )
    assert legacy_state.asia_q1 is not None
    assert legacy_state.asia_q1.high_status is None
    assert legacy_state.asia_q1.low_status is None
    assert legacy_merged.asia_q1 is not None
    assert legacy_merged.asia_q1.high_status == "untested(QT-Bridge)"
    assert legacy_merged.asia_q1.low_status == "untested(QT-Bridge)"

    # 4. Payload saat Asia Q1 masih forming
    _, forming_merged = _load_and_merge(
        "pine_forming",
        {"high": "48064.7", "low": "46529.1", "high_status": "forming", "low_status": "forming"},
    )
    assert forming_merged.asia_q1 is not None
    assert forming_merged.asia_q1.is_forming is True
    assert forming_merged.asia_q1.high_status == "forming(QT-Bridge)"
    assert forming_merged.asia_q1.low_status == "forming(QT-Bridge)"
