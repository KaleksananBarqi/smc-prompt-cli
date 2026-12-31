"""Unit tests for derivatives & BTCUSDT benchmark market context enrichment (Tickets #35 & #36)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from smc_prompt import config as cfg
from smc_prompt.market_context import (
    fetch_derivatives_context,
    format_derivatives_context_line,
    format_funding_rate,
    format_oi_delta,
    format_open_interest,
)


class _FakeResponse:
    def __init__(self, payload: object, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> object:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _FakeSession:
    def __init__(self, routes: list[tuple[str, object]]) -> None:
        self._routes = routes
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, params=None, timeout=None, headers=None):
        self.calls.append((url, dict(params or {})))
        for fragment, payload in self._routes:
            if fragment in url:
                if isinstance(payload, Exception):
                    raise payload
                if isinstance(payload, tuple) and len(payload) == 2 and isinstance(payload[1], int):
                    return _FakeResponse(payload[0], status_code=payload[1])
                return _FakeResponse(payload)
        raise AssertionError(f"No fake route matched {url}")


def test_format_funding_rate_signed_four_decimals() -> None:
    assert format_funding_rate("0.00010000") == "+0.0100%"
    assert format_funding_rate("-0.00005000") == "-0.0050%"
    assert format_funding_rate(Decimal("0")) == "+0.0000%"
    assert format_funding_rate(0.00025) == "+0.0250%"


def test_format_open_interest_compact_units() -> None:
    assert format_open_interest("452100") == "452.10K"
    assert format_open_interest("1250000") == "1.25M"
    assert format_open_interest("2500000000") == "2.50B"
    assert format_open_interest("850.5") == "850.50"


def test_format_oi_delta_signed_percentage() -> None:
    assert format_oi_delta("100000", "102450") == "(+2.45% 4H)"
    assert format_oi_delta("100000", "98500") == "(-1.50% 4H)"
    assert format_oi_delta("0", "100000") == ""


def test_format_derivatives_context_line_with_and_without_delta() -> None:
    line_full = format_derivatives_context_line(
        source_label="Binance",
        funding_rate="0.00010000",
        open_interest="452100",
        oi_delta_4h="(+2.45% 4H)",
    )
    assert (
        line_full
        == "- **Konteks Derivatif (Binance):** Funding: +0.0100% | OI: 452.10K (+2.45% 4H)"
    )

    line_no_delta = format_derivatives_context_line(
        source_label="Gate.io",
        funding_rate="-0.00005",
        open_interest="1250000",
    )
    assert (
        line_no_delta
        == "- **Konteks Derivatif (Gate.io):** Funding: -0.0050% | OI: 1.25M"
    )

    assert format_derivatives_context_line(source_label="Binance") == ""


def test_fetch_derivatives_context_binance_full() -> None:
    config = cfg.build_config("BTCUSDT", provider=cfg.PROVIDER_BINANCE)
    session = _FakeSession(
        [
            ("/fapi/v1/premiumIndex", {"symbol": "BTCUSDT", "lastFundingRate": "0.00010000"}),
            ("/fapi/v1/openInterest", {"symbol": "BTCUSDT", "openInterest": "452100"}),
            (
                "/futures/data/openInterestHist",
                [
                    {"symbol": "BTCUSDT", "sumOpenInterest": "441288.43"},
                    {"symbol": "BTCUSDT", "sumOpenInterest": "452100.00"},
                ],
            ),
        ]
    )

    line = fetch_derivatives_context(config, session=session)
    assert (
        line
        == "- **Konteks Derivatif (Binance):** Funding: +0.0100% | OI: 452.10K (+2.45% 4H)"
    )


def test_fetch_derivatives_context_binance_hist_failure_degrades_gracefully() -> None:
    config = cfg.build_config("ETHUSDT", provider=cfg.PROVIDER_BINANCE)
    session = _FakeSession(
        [
            ("/fapi/v1/premiumIndex", {"symbol": "ETHUSDT", "lastFundingRate": "-0.00005000"}),
            ("/fapi/v1/openInterest", {"symbol": "ETHUSDT", "openInterest": "1250000"}),
            ("/futures/data/openInterestHist", ({"msg": "unavailable"}, 500)),
        ]
    )

    line = fetch_derivatives_context(config, session=session)
    assert line == "- **Konteks Derivatif (Binance):** Funding: -0.0050% | OI: 1.25M"


def test_fetch_derivatives_context_fallback_to_gate_when_binance_blocked() -> None:
    import requests

    config = cfg.build_config("BTCUSDT", provider=cfg.PROVIDER_GATE)
    session = _FakeSession(
        [
            ("/fapi/v1/premiumIndex", ({"msg": "restricted"}, 451)),
            (
                "/api/v4/futures/usdt/contracts/BTC_USDT",
                {"name": "BTC_USDT", "funding_rate": "0.0001", "position_size": 452100},
            ),
        ]
    )

    line = fetch_derivatives_context(config, session=session)
    assert line == "- **Konteks Derivatif (Gate.io):** Funding: +0.0100% | OI: 452.10K"


def test_fetch_derivatives_context_fallback_to_mexc_when_binance_blocked() -> None:
    import requests

    config = cfg.build_config("BTCUSDT", provider=cfg.PROVIDER_MEXC)
    session = _FakeSession(
        [
            ("/fapi/v1/premiumIndex", requests.ConnectionError("ISP DNS block")),
            (
                "/api/v1/contract/ticker",
                {
                    "code": 0,
                    "data": {
                        "symbol": "BTC_USDT",
                        "fundingRate": "-0.00005",
                        "holdVol": "1250000",
                    },
                },
            ),
        ]
    )

    line = fetch_derivatives_context(config, session=session)
    assert line == "- **Konteks Derivatif (MEXC):** Funding: -0.0050% | OI: 1.25M"


def test_fetch_derivatives_context_fallback_to_bitunix_when_binance_blocked() -> None:
    config = cfg.build_config("BTCUSDT", provider=cfg.PROVIDER_BITUNIX)
    session = _FakeSession(
        [
            ("/fapi/v1/premiumIndex", ({"msg": "blocked"}, 451)),
            (
                "/api/v1/futures/market/tickers",
                {
                    "code": 0,
                    "data": [
                        {
                            "symbol": "BTCUSDT",
                            "fundingRate": "0.0002",
                            "openInterest": "320000",
                        }
                    ],
                },
            ),
        ]
    )

    line = fetch_derivatives_context(config, session=session)
    assert line == "- **Konteks Derivatif (Bitunix):** Funding: +0.0200% | OI: 320.00K"


def test_fetch_derivatives_context_all_fail_returns_empty_string() -> None:
    import requests

    config = cfg.build_config("BTCUSDT", provider=cfg.PROVIDER_GATE)
    session = _FakeSession(
        [
            ("/fapi/v1/premiumIndex", requests.ConnectionError("blocked")),
            ("/api/v4/futures/usdt/contracts/BTC_USDT", ({"label": "ERROR"}, 500)),
        ]
    )

    assert fetch_derivatives_context(config, session=session) == ""


def test_fetch_derivatives_context_skips_network_for_offline_and_fx_providers() -> None:
    session = _FakeSession([])

    btc_cfg = cfg.build_config("BTCUSDT", provider=cfg.PROVIDER_BINANCE)
    assert fetch_derivatives_context(btc_cfg, session=session, offline_mode=True) == ""
    assert len(session.calls) == 0

    td_cfg = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_TWELVEDATA)
    assert fetch_derivatives_context(td_cfg, session=session) == ""
    assert len(session.calls) == 0

    oanda_cfg = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    assert fetch_derivatives_context(oanda_cfg, session=session) == ""
    assert len(session.calls) == 0


def test_render_with_and_without_derivatives_context_line(tmp_path) -> None:
    from datetime import datetime, timezone
    from smc_prompt.csv_source import load_csv_series
    from smc_prompt.structure_analyzer import analyze
    from smc_prompt.template_renderer import (
        DERIVATIVES_CONTEXT_VAR,
        build_payload,
        render,
    )
    from tests.conftest import HTF_CSV, LTF_CSV, MTF_CSV

    assert DERIVATIVES_CONTEXT_VAR == "DERIVATIVES_CONTEXT_LINE"

    config = cfg.build_config(
        "BTCUSDT",
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        htf_candles=20,
        mtf_candles=30,
        ltf_candles=40,
    )
    htf_raw = load_csv_series(str(HTF_CSV), interval="1d").candles
    mtf_raw = load_csv_series(str(MTF_CSV), interval="4h").candles
    ltf_raw = load_csv_series(str(LTF_CSV), interval="1h").candles
    current_price = ltf_raw[-1].close
    generated_at = datetime(2026, 7, 15, 12, 0, tzinfo=timezone.utc)

    htf_res, htf_tbl, _ = analyze(
        htf_raw, timeframe="1d", requested=20, current_price=current_price, config=config
    )
    mtf_res, mtf_tbl, _ = analyze(
        mtf_raw, timeframe="4h", requested=30, current_price=current_price, config=config
    )
    ltf_res, ltf_tbl, _ = analyze(
        ltf_raw, timeframe="1h", requested=40, current_price=current_price, config=config
    )

    payload = build_payload(
        symbol="BTCUSDT",
        generated_at=generated_at,
        current_price=current_price,
        htf=htf_res,
        mtf=mtf_res,
        ltf=ltf_res,
        htf_candles=htf_tbl,
        mtf_candles=mtf_tbl,
        ltf_candles=ltf_tbl,
        config=config,
    )

    rendered_empty = render(payload, include_atr=True, provider_name="Binance")
    assert "Konteks Derivatif" not in rendered_empty.text
    assert (
        f"- **ATR % of price (HTF):** {payload['ATR_PCT_OF_PRICE']}\n\n> **FlowState-MCP (OPTIONAL):**"
        in rendered_empty.text
    )

    deriv_line = "- **Konteks Derivatif (Binance):** Funding: +0.0100% | OI: 452.10K (+2.45% 4H)"
    rendered_enriched = render(
        payload,
        include_atr=True,
        provider_name="Binance",
        derivatives_context_line=deriv_line,
    )
    assert (
        f"- **ATR % of price (HTF):** {payload['ATR_PCT_OF_PRICE']}\n"
        f"{deriv_line}\n\n"
        f"> **FlowState-MCP (OPTIONAL):**"
    ) in rendered_enriched.text


def test_cli_run_wires_derivatives_context_in_live_crypto_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from datetime import datetime, timezone
    from smc_prompt import cli
    from smc_prompt.csv_source import load_csv_series
    from tests.conftest import HTF_CSV, LTF_CSV, MTF_CSV

    class _EnrichedFetcher:
        def __init__(self, cfg_obj: cfg.Config) -> None:
            self._cfg = cfg_obj
            self.price_notes = ()
            self._htf = load_csv_series(str(HTF_CSV), interval="1d").candles
            self._mtf = load_csv_series(str(MTF_CSV), interval="4h").candles
            self._ltf = load_csv_series(str(LTF_CSV), interval="1h").candles

        def validate_symbol(self) -> dict:
            return {
                "symbol": self._cfg.symbol,
                "status": "TRADING",
                "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.1"}],
            }

        def fetch_server_time(self) -> datetime:
            return datetime(2026, 7, 15, 12, 0, tzinfo=timezone.utc)

        def with_now(self, moment: datetime) -> "_EnrichedFetcher":
            return self

        def fetch_klines(self, interval: str, limit: int):
            if interval == self._cfg.htf_interval:
                return self._htf[-limit:]
            if interval == self._cfg.mtf_interval:
                return self._mtf[-limit:]
            return self._ltf[-limit:]

        def fetch_current_price(self, *args, **kwargs) -> Decimal:
            return Decimal("62800.0")

        def fetch_derivatives_info(self) -> dict:
            return {
                "source_label": "Binance",
                "funding_rate": "0.00010000",
                "open_interest": "452100",
                "oi_delta_4h": "(+2.45% 4H)",
            }

    monkeypatch.setattr(
        "smc_prompt.cli.build_provider_fetcher",
        lambda provider_name, active_cfg, **kw: _EnrichedFetcher(active_cfg),
    )

    result = cli.run(
        "BTCUSDT",
        output_dir=str(tmp_path),
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        htf_candles=20,
        mtf_candles=30,
        ltf_candles=40,
    )
    assert (
        "- **Konteks Derivatif (Binance):** Funding: +0.0100% | OI: 452.10K (+2.45% 4H)"
        in result.prompt
    )


def test_format_btc_benchmark_line_renders_expected_header_format() -> None:
    from smc_prompt.market_context import format_btc_benchmark_line

    line = format_btc_benchmark_line(
        source_label="Binance",
        btc_price="62800",
        htf_label="1D",
        htf_structure="Bullish",
        htf_recent_high="63450.0",
        htf_high_status="untested",
        htf_recent_low="60100.0",
        htf_low_status="wick_sweep",
        mtf_label="4H",
        mtf_structure="Ranging/Mixed",
    )
    assert (
        line
        == "- **Benchmark BTCUSDT (Binance):** 62800.00 | HTF (1D): Bullish "
        "(Ref HIGH: 63450.00 untested, Ref LOW: 60100.00 wick_sweep) | MTF (4H): Ranging/Mixed"
    )

    assert (
        format_btc_benchmark_line(
            source_label="Binance",
            btc_price=None,
            htf_label="1D",
            htf_structure="Bullish",
            htf_recent_high="63450",
            htf_high_status="untested",
            htf_recent_low="60100",
            htf_low_status="untested",
            mtf_label="4H",
            mtf_structure="Bullish",
        )
        == ""
    )


def test_render_with_and_without_btc_benchmark_line() -> None:
    from datetime import datetime, timezone
    from smc_prompt.csv_source import load_csv_series
    from smc_prompt.structure_analyzer import analyze
    from smc_prompt.template_renderer import (
        BTC_BENCHMARK_VAR,
        build_payload,
        render,
    )
    from tests.conftest import HTF_CSV, LTF_CSV, MTF_CSV

    assert BTC_BENCHMARK_VAR == "BTC_BENCHMARK_LINE"

    config = cfg.build_config(
        "ETHUSDT",
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        htf_candles=20,
        mtf_candles=30,
        ltf_candles=40,
    )
    htf_raw = load_csv_series(str(HTF_CSV), interval="1d").candles
    mtf_raw = load_csv_series(str(MTF_CSV), interval="4h").candles
    ltf_raw = load_csv_series(str(LTF_CSV), interval="1h").candles
    current_price = ltf_raw[-1].close
    generated_at = datetime(2026, 7, 15, 12, 0, tzinfo=timezone.utc)

    htf_res, htf_tbl, _ = analyze(
        htf_raw, timeframe="1d", requested=20, current_price=current_price, config=config
    )
    mtf_res, mtf_tbl, _ = analyze(
        mtf_raw, timeframe="4h", requested=30, current_price=current_price, config=config
    )
    ltf_res, ltf_tbl, _ = analyze(
        ltf_raw, timeframe="1h", requested=40, current_price=current_price, config=config
    )

    payload = build_payload(
        symbol="ETHUSDT",
        generated_at=generated_at,
        current_price=current_price,
        htf=htf_res,
        mtf=mtf_res,
        ltf=ltf_res,
        htf_candles=htf_tbl,
        mtf_candles=mtf_tbl,
        ltf_candles=ltf_tbl,
        config=config,
    )

    rendered_empty = render(payload, include_atr=True, provider_name="Binance")
    assert "Benchmark BTCUSDT" not in rendered_empty.text

    deriv_line = "- **Konteks Derivatif (Binance):** Funding: +0.0100% | OI: 1.25M (+1.20% 4H)"
    btc_line = (
        "- **Benchmark BTCUSDT (Binance):** 62800.00 | HTF (1D): Bullish "
        "(Ref HIGH: 63450.00 untested, Ref LOW: 60100.00 untested) | MTF (4H): Ranging/Mixed"
    )
    rendered_both = render(
        payload,
        include_atr=True,
        provider_name="Binance",
        derivatives_context_line=deriv_line,
        btc_benchmark_line=btc_line,
    )
    assert (
        f"- **ATR % of price (HTF):** {payload['ATR_PCT_OF_PRICE']}\n"
        f"{deriv_line}\n"
        f"{btc_line}\n\n"
        f"> **FlowState-MCP (OPTIONAL):**"
    ) in rendered_both.text


def _binance_klines_from_csv(csv_path, interval: str) -> list[list]:
    from smc_prompt.csv_source import load_csv_series

    candles = load_csv_series(str(csv_path), interval=interval).candles
    rows: list[list] = []
    for c in candles:
        open_ms = int(c.open_time.timestamp() * 1000)
        close_ms = int(c.close_time.timestamp() * 1000)
        rows.append(
            [
                open_ms,
                str(c.open),
                str(c.high),
                str(c.low),
                str(c.close),
                str(c.volume),
                close_ms,
            ]
        )
    return rows


def test_fetch_btc_benchmark_context_skips_when_symbol_is_btcusdt() -> None:
    from smc_prompt.market_context import fetch_btc_benchmark_context

    session = _FakeSession([])
    for sym in ("BTCUSDT", "btcusdt", "BTC_USDT", "BTC/USDT", "BTCUSDC", "BTCUSD", "BTCBUSD"):
        config = cfg.build_config(sym, provider=cfg.PROVIDER_BINANCE)
        assert fetch_btc_benchmark_context(config, session=session) == ""
    assert len(session.calls) == 0


def test_fetch_btc_benchmark_context_skips_for_offline_and_fx_providers() -> None:
    from smc_prompt.market_context import fetch_btc_benchmark_context

    session = _FakeSession([])

    eth_cfg = cfg.build_config("ETHUSDT", provider=cfg.PROVIDER_BINANCE)
    assert fetch_btc_benchmark_context(eth_cfg, session=session, offline_mode=True) == ""
    assert len(session.calls) == 0

    td_cfg = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_TWELVEDATA)
    assert fetch_btc_benchmark_context(td_cfg, session=session) == ""
    assert len(session.calls) == 0

    oanda_cfg = cfg.build_config("EURUSD", provider=cfg.PROVIDER_OANDA)
    assert fetch_btc_benchmark_context(oanda_cfg, session=session) == ""
    assert len(session.calls) == 0


def test_fetch_btc_benchmark_context_for_altcoin_renders_btc_structure_and_ref_levels() -> None:
    from smc_prompt.csv_source import load_csv_series
    from smc_prompt.market_context import fetch_btc_benchmark_context, format_btc_benchmark_line
    from smc_prompt.models import SwingType
    from smc_prompt.structure_analyzer import analyze
    from tests.conftest import HTF_CSV, MTF_CSV

    htf_kline_rows = _binance_klines_from_csv(HTF_CSV, "1d")
    mtf_kline_rows = _binance_klines_from_csv(MTF_CSV, "4h")

    class _BtcKlinesSession(_FakeSession):
        def get(self, url: str, params=None, timeout=None, headers=None):
            p = dict(params or {})
            self.calls.append((url, p))
            if "/fapi/v1/klines" in url:
                assert p.get("symbol") == "BTCUSDT"
                if p.get("interval") == "1d":
                    return _FakeResponse(htf_kline_rows)
                if p.get("interval") == "4h":
                    return _FakeResponse(mtf_kline_rows)
            if "/fapi/v1/ticker/price" in url:
                assert p.get("symbol") == "BTCUSDT"
                return _FakeResponse({"symbol": "BTCUSDT", "price": "62800.00"})
            raise AssertionError(f"Unexpected call {url} {p}")

    session = _BtcKlinesSession([])
    config = cfg.build_config(
        "ETHUSDT",
        provider=cfg.PROVIDER_BINANCE,
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        htf_candles=20,
        mtf_candles=30,
        ltf_candles=40,
    )

    line = fetch_btc_benchmark_context(config, session=session)

    # Independently verify against analyze() on the same fixture series
    from dataclasses import replace as dc_replace
    btc_cfg = dc_replace(config, symbol="BTCUSDT", price_format=cfg.PriceFormat(tick_decimals=2))
    htf_candles = load_csv_series(str(HTF_CSV), interval="1d").candles
    mtf_candles = load_csv_series(str(MTF_CSV), interval="4h").candles
    htf_res, _, _ = analyze(
        htf_candles,
        timeframe="1d",
        requested=20,
        current_price=Decimal("62800.00"),
        config=btc_cfg,
    )
    mtf_res, _, _ = analyze(
        mtf_candles,
        timeframe="4h",
        requested=30,
        current_price=Decimal("62800.00"),
        config=btc_cfg,
    )
    recent_high = [s for s in htf_res.swings if s.type is SwingType.HIGH][-1]
    recent_low = [s for s in htf_res.swings if s.type is SwingType.LOW][-1]
    expected = format_btc_benchmark_line(
        source_label="Binance",
        btc_price="62800.00",
        htf_label=btc_cfg.htf_interval_label,
        htf_structure=htf_res.structure_class.value,
        htf_recent_high=recent_high.price,
        htf_high_status=recent_high.status,
        htf_recent_low=recent_low.price,
        htf_low_status=recent_low.status,
        mtf_label=btc_cfg.mtf_interval_label,
        mtf_structure=mtf_res.structure_class.value,
        price_format=btc_cfg.price_format,
    )
    assert line == expected
    assert line.startswith("- **Benchmark BTCUSDT (Binance):** 62800.00 | HTF (Daily): ")


def _gate_candlesticks_from_csv(csv_path, interval: str) -> list[dict]:
    from smc_prompt.csv_source import load_csv_series

    candles = load_csv_series(str(csv_path), interval=interval).candles
    return [
        {
            "t": int(c.open_time.timestamp()),
            "o": str(c.open),
            "h": str(c.high),
            "l": str(c.low),
            "c": str(c.close),
            "v": str(c.volume),
        }
        for c in candles
    ]


def test_fetch_btc_benchmark_context_fallback_to_gate_and_graceful_failure() -> None:
    import requests
    from smc_prompt.market_context import fetch_btc_benchmark_context
    from tests.conftest import HTF_CSV, MTF_CSV

    gate_htf = _gate_candlesticks_from_csv(HTF_CSV, "1d")
    gate_mtf = _gate_candlesticks_from_csv(MTF_CSV, "4h")

    class _FallbackSession(_FakeSession):
        def get(self, url: str, params=None, timeout=None, headers=None):
            p = dict(params or {})
            self.calls.append((url, p))
            if "/fapi/v1/" in url:
                return _FakeResponse({"msg": "restricted"}, status_code=451)
            if "/api/v4/futures/usdt/candlesticks" in url:
                assert p.get("contract") == "BTC_USDT"
                if p.get("interval") == "1d":
                    return _FakeResponse(gate_htf)
                if p.get("interval") == "4h":
                    return _FakeResponse(gate_mtf)
            if "/api/v4/futures/usdt/tickers" in url:
                assert p.get("contract") == "BTC_USDT"
                return _FakeResponse([{"contract": "BTC_USDT", "last": "62800.00"}])
            raise AssertionError(f"Unexpected call {url} {p}")

    config = cfg.build_config(
        "SOLUSDT",
        provider=cfg.PROVIDER_GATE,
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        htf_candles=20,
        mtf_candles=30,
        ltf_candles=40,
    )
    line = fetch_btc_benchmark_context(config, session=_FallbackSession([]))
    assert line.startswith("- **Benchmark BTCUSDT (Gate.io):** 62800.00 | HTF (Daily): ")
    assert "Ref HIGH:" in line and "Ref LOW:" in line and "| MTF (4H):" in line

    # Graceful failure when both Binance and active provider fail
    failing_session = _FakeSession(
        [
            ("/fapi/v1/", requests.ConnectionError("ISP block")),
            ("/api/v4/futures/usdt/", ({"label": "SERVER_ERROR"}, 500)),
        ]
    )
    assert fetch_btc_benchmark_context(config, session=failing_session) == ""


def test_fetch_btc_benchmark_context_fallback_to_bitunix_and_mexc() -> None:
    from smc_prompt.csv_source import load_csv_series
    from smc_prompt.market_context import fetch_btc_benchmark_context
    from tests.conftest import HTF_CSV, MTF_CSV

    htf_candles = load_csv_series(str(HTF_CSV), interval="1d").candles
    mtf_candles = load_csv_series(str(MTF_CSV), interval="4h").candles

    # Bitunix returns newest-first in `data`
    bitunix_htf = [
        {
            "time": int(c.open_time.timestamp() * 1000),
            "open": str(c.open),
            "high": str(c.high),
            "low": str(c.low),
            "close": str(c.close),
            "baseVol": str(c.volume),
        }
        for c in reversed(htf_candles)
    ]
    bitunix_mtf = [
        {
            "time": int(c.open_time.timestamp() * 1000),
            "open": str(c.open),
            "high": str(c.high),
            "low": str(c.low),
            "close": str(c.close),
            "baseVol": str(c.volume),
        }
        for c in reversed(mtf_candles)
    ]

    class _BitunixSession(_FakeSession):
        def get(self, url: str, params=None, timeout=None, headers=None):
            p = dict(params or {})
            self.calls.append((url, p))
            if "/fapi/v1/" in url:
                return _FakeResponse({"msg": "restricted"}, status_code=451)
            if "/api/v1/futures/market/kline" in url:
                assert p.get("symbol") == "BTCUSDT"
                if p.get("interval") == "1d":
                    return _FakeResponse({"code": 0, "data": bitunix_htf})
                if p.get("interval") == "4h":
                    return _FakeResponse({"code": 0, "data": bitunix_mtf})
            if "/api/v1/futures/market/tickers" in url:
                return _FakeResponse(
                    {"code": 0, "data": [{"symbol": "BTCUSDT", "lastPrice": "62800.00"}]}
                )
            raise AssertionError(f"Unexpected call {url} {p}")

    bitunix_cfg = cfg.build_config(
        "NEARUSDT",
        provider=cfg.PROVIDER_BITUNIX,
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        htf_candles=20,
        mtf_candles=30,
        ltf_candles=40,
    )
    bitunix_line = fetch_btc_benchmark_context(bitunix_cfg, session=_BitunixSession([]))
    assert bitunix_line.startswith(
        "- **Benchmark BTCUSDT (Bitunix):** 62800.00 | HTF (Daily): "
    )

    mexc_htf = {
        "time": [int(c.open_time.timestamp()) for c in htf_candles],
        "open": [str(c.open) for c in htf_candles],
        "high": [str(c.high) for c in htf_candles],
        "low": [str(c.low) for c in htf_candles],
        "close": [str(c.close) for c in htf_candles],
        "vol": [str(c.volume) for c in htf_candles],
    }
    mexc_mtf = {
        "time": [int(c.open_time.timestamp()) for c in mtf_candles],
        "open": [str(c.open) for c in mtf_candles],
        "high": [str(c.high) for c in mtf_candles],
        "low": [str(c.low) for c in mtf_candles],
        "close": [str(c.close) for c in mtf_candles],
        "vol": [str(c.volume) for c in mtf_candles],
    }

    class _MexcSession(_FakeSession):
        def get(self, url: str, params=None, timeout=None, headers=None):
            p = dict(params or {})
            self.calls.append((url, p))
            if "/fapi/v1/" in url:
                return _FakeResponse({"msg": "restricted"}, status_code=451)
            if "/api/v1/contract/kline/BTC_USDT" in url:
                if p.get("interval") == "Day1":
                    return _FakeResponse({"code": 0, "data": mexc_htf})
                if p.get("interval") == "Hour4":
                    return _FakeResponse({"code": 0, "data": mexc_mtf})
            if "/api/v1/contract/ticker" in url:
                return _FakeResponse(
                    {"code": 0, "data": {"symbol": "BTC_USDT", "lastPrice": "62800.00"}}
                )
            raise AssertionError(f"Unexpected call {url} {p}")

    mexc_cfg = cfg.build_config(
        "NEARUSDT",
        provider=cfg.PROVIDER_MEXC,
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        htf_candles=20,
        mtf_candles=30,
        ltf_candles=40,
    )
    mexc_line = fetch_btc_benchmark_context(mexc_cfg, session=_MexcSession([]))
    assert mexc_line.startswith(
        "- **Benchmark BTCUSDT (MEXC):** 62800.00 | HTF (Daily): "
    )


def test_cli_run_wires_btc_benchmark_for_altcoin_and_skips_for_btcusdt(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from datetime import datetime, timezone
    from smc_prompt import cli
    from smc_prompt.csv_source import load_csv_series
    from tests.conftest import HTF_CSV, LTF_CSV, MTF_CSV

    class _AltcoinEnrichedFetcher:
        def __init__(self, cfg_obj: cfg.Config) -> None:
            self._cfg = cfg_obj
            self.price_notes = ()
            self._htf = load_csv_series(str(HTF_CSV), interval="1d").candles
            self._mtf = load_csv_series(str(MTF_CSV), interval="4h").candles
            self._ltf = load_csv_series(str(LTF_CSV), interval="1h").candles

        def validate_symbol(self) -> dict:
            return {
                "symbol": self._cfg.symbol,
                "status": "TRADING",
                "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.01"}],
            }

        def fetch_server_time(self) -> datetime:
            return datetime(2026, 7, 15, 12, 0, tzinfo=timezone.utc)

        def with_now(self, moment: datetime) -> "_AltcoinEnrichedFetcher":
            return self

        def fetch_klines(self, interval: str, limit: int):
            if interval == self._cfg.htf_interval:
                return self._htf[-limit:]
            if interval == self._cfg.mtf_interval:
                return self._mtf[-limit:]
            return self._ltf[-limit:]

        def fetch_current_price(self, *args, **kwargs) -> Decimal:
            return Decimal("3450.25")

        def fetch_derivatives_info(self) -> dict:
            return {
                "source_label": "Binance",
                "funding_rate": "0.00010000",
                "open_interest": "1250000",
                "oi_delta_4h": "(+1.80% 4H)",
            }

        def fetch_btc_benchmark_info(self) -> dict:
            return {
                "source_label": "Binance",
                "btc_price": "62800.00",
                "htf_label": "Daily",
                "htf_structure": "Bullish",
                "htf_recent_high": "63450.00",
                "htf_high_status": "untested",
                "htf_recent_low": "60100.00",
                "htf_low_status": "untested",
                "mtf_label": "4H",
                "mtf_structure": "Ranging/Mixed",
            }

    monkeypatch.setattr(
        "smc_prompt.cli.build_provider_fetcher",
        lambda provider_name, active_cfg, **kw: _AltcoinEnrichedFetcher(active_cfg),
    )

    eth_result = cli.run(
        "ETHUSDT",
        output_dir=str(tmp_path / "eth"),
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        htf_candles=20,
        mtf_candles=30,
        ltf_candles=40,
    )
    assert (
        "- **Konteks Derivatif (Binance):** Funding: +0.0100% | OI: 1.25M (+1.80% 4H)\n"
        "- **Benchmark BTCUSDT (Binance):** 62800.00 | HTF (Daily): Bullish "
        "(Ref HIGH: 63450.00 untested, Ref LOW: 60100.00 untested) | MTF (4H): Ranging/Mixed"
    ) in eth_result.prompt

    btc_result = cli.run(
        "BTCUSDT",
        output_dir=str(tmp_path / "btc"),
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        htf_candles=20,
        mtf_candles=30,
        ltf_candles=40,
    )
    assert "Benchmark BTCUSDT" not in btc_result.prompt


def test_symbol_metadata_structured_and_mapping_compatibility() -> None:
    """Memastikan SymbolMetadata memiliki atribut bertipe kuat sekaligus kompatibilitas subscript."""
    from smc_prompt.provider_base import SymbolMetadata, extract_tick_size

    meta = SymbolMetadata(symbol="BTCUSDT", status="TRADING", tick_size="0.10")
    assert meta.symbol == "BTCUSDT"
    assert meta.status == "TRADING"
    assert meta.tick_size == "0.10"
    assert extract_tick_size(meta) == "0.10"

    # Kompatibilitas subscript/mapping
    assert meta["symbol"] == "BTCUSDT"
    assert meta.get("status") == "TRADING"
    assert meta["filters"] == [{"filterType": "PRICE_FILTER", "tickSize": "0.10"}]
    assert "symbol" in meta


def test_crypto_adapters_encapsulate_fetch_derivatives_info() -> None:
    """Memastikan keempat adapter bursa kripto mengenkapsulasi endpoint derivatif masing-masing."""
    from smc_prompt.bitunix_source import BitunixSource
    from smc_prompt.data_fetcher import DataFetcher
    from smc_prompt.gate_source import GateSource
    from smc_prompt.mexc_source import MexcSource

    # 1. DataFetcher (Binance)
    bin_cfg = cfg.build_config("BTCUSDT", provider=cfg.PROVIDER_BINANCE)
    bin_session = _FakeSession(
        [
            ("/fapi/v1/premiumIndex", {"symbol": "BTCUSDT", "lastFundingRate": "0.00010000"}),
            ("/fapi/v1/openInterest", {"symbol": "BTCUSDT", "openInterest": "452100"}),
            (
                "/futures/data/openInterestHist",
                [
                    {"symbol": "BTCUSDT", "sumOpenInterest": "400000"},
                    {"symbol": "BTCUSDT", "sumOpenInterest": "452100"},
                ],
            ),
        ]
    )
    bin_info = DataFetcher(bin_cfg, session=bin_session).fetch_derivatives_info()
    assert bin_info["source_label"] == "Binance"
    assert bin_info["funding_rate"] == "0.00010000"
    assert bin_info["open_interest"] == "452100"
    assert bin_info["prev_open_interest"] == "400000"
    assert bin_info["latest_open_interest"] == "452100"

    # 2. BitunixSource
    bit_cfg = cfg.build_config("BTCUSDT", provider=cfg.PROVIDER_BITUNIX)
    bit_session = _FakeSession(
        [
            (
                "/api/v1/futures/market/tickers",
                {
                    "code": 0,
                    "data": [{"symbol": "BTCUSDT", "fundingRate": "0.0002", "openInterest": "320000"}],
                },
            )
        ]
    )
    bit_info = BitunixSource(bit_cfg, session=bit_session).fetch_derivatives_info()
    assert bit_info["source_label"] == "Bitunix"
    assert bit_info["funding_rate"] == "0.0002"
    assert bit_info["open_interest"] == "320000"

    # 3. MexcSource
    mexc_cfg = cfg.build_config("BTCUSDT", provider=cfg.PROVIDER_MEXC)
    mexc_session = _FakeSession(
        [
            (
                "/api/v1/contract/ticker",
                {
                    "code": 0,
                    "data": {"symbol": "BTC_USDT", "fundingRate": "-0.00005", "holdVol": "1250000"},
                },
            )
        ]
    )
    mexc_info = MexcSource(mexc_cfg, session=mexc_session).fetch_derivatives_info()
    assert mexc_info["source_label"] == "MEXC"
    assert mexc_info["funding_rate"] == "-0.00005"
    assert mexc_info["open_interest"] == "1250000"

    # 4. GateSource
    gate_cfg = cfg.build_config("BTCUSDT", provider=cfg.PROVIDER_GATE)
    gate_session = _FakeSession(
        [
            (
                "/api/v4/futures/usdt/contracts/BTC_USDT",
                {"name": "BTC_USDT", "funding_rate": "0.0001", "position_size": 452100},
            )
        ]
    )
    gate_info = GateSource(gate_cfg, session=gate_session).fetch_derivatives_info()
    assert gate_info["source_label"] == "Gate.io"
    assert gate_info["funding_rate"] == "0.0001"
    assert gate_info["open_interest"] == 452100


def test_btc_benchmark_line_includes_ssmt_summary_when_present() -> None:
    from smc_prompt.market_context import format_btc_benchmark_line

    line = format_btc_benchmark_line(
        source_label="Binance",
        btc_price="96000.00",
        htf_label="4H",
        htf_structure="Bullish",
        htf_recent_high="97500.00",
        htf_high_status="untested",
        htf_recent_low="94000.00",
        htf_low_status="wick_sweep(2c)",
        mtf_label="1H",
        mtf_structure="Bullish",
        ssmt_summary="Bullish Hidden Daily SSMT (15m: wick sama sweep, Aset close tembus)",
    )
    assert "| SSMT: Bullish Hidden Daily SSMT" in line


def test_build_btc_benchmark_detects_ssmt_and_fails_open_on_ltf_error() -> None:
    from datetime import datetime, timedelta, timezone
    from smc_prompt.market_context import build_btc_benchmark_from_fetcher
    from tests.conftest import HTF_CSV, MTF_CSV, make_candle
    from smc_prompt.csv_source import load_csv_series

    htf_btc = load_csv_series(str(HTF_CSV), interval="1d").candles
    mtf_btc = load_csv_series(str(MTF_CSV), interval="4h").candles

    q1 = datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc)
    q2 = datetime(2026, 12, 8, 5, 0, tzinfo=timezone.utc)
    asset_ltf = [
        make_candle(0, "100", "90", open_="98", close="92", base=q1, step=timedelta(minutes=15)),
        make_candle(1, "96", "91", open_="92", close="95", base=q1, step=timedelta(minutes=15)),
        make_candle(0, "95", "88", open_="95", close="94", base=q2, step=timedelta(minutes=15)),
    ]
    btc_ltf = [
        make_candle(0, "500", "480", open_="495", close="485", base=q1, step=timedelta(minutes=15)),
        make_candle(1, "495", "483", open_="485", close="490", base=q1, step=timedelta(minutes=15)),
        make_candle(0, "496", "482", open_="490", close="495", base=q2, step=timedelta(minutes=15)),
    ]

    class _MockBtcFetcher:
        def __init__(self, fail_ltf: bool = False) -> None:
            self.fail_ltf = fail_ltf

        def fetch_klines(self, interval: str, limit: int):
            if interval == "4h":
                return list(htf_btc)
            if interval == "1h":
                return list(mtf_btc)
            if interval == "15m":
                if self.fail_ltf:
                    raise RuntimeError("LTF BTC endpoint timeout")
                return btc_ltf
            raise AssertionError(f"unexpected interval {interval}")

        def fetch_current_price(self):
            return Decimal("62800.00")

    cfg_bal = cfg.build_config("ETHUSDT", preset="balanced", provider=cfg.PROVIDER_BINANCE)

    line_ok = build_btc_benchmark_from_fetcher(
        cfg_bal,
        _MockBtcFetcher(fail_ltf=False),
        source_label="Binance",
        asset_mtf_raw=mtf_btc,
        asset_ltf_raw=asset_ltf,
    )
    assert "SSMT: Bullish Normal Daily SSMT (15m" in line_ok

    line_fail_open = build_btc_benchmark_from_fetcher(
        cfg_bal,
        _MockBtcFetcher(fail_ltf=True),
        source_label="Binance",
        asset_mtf_raw=mtf_btc,
        asset_ltf_raw=asset_ltf,
    )
    assert line_fail_open.startswith("- **Benchmark BTCUSDT (Binance):** 62800.00")
    assert "| SSMT: None" in line_fail_open



def test_resolve_default_smt_pair_across_providers_and_suffix() -> None:
    from smc_prompt.market_context import resolve_default_smt_pair

    assert resolve_default_smt_pair("XAUUSD", provider=cfg.PROVIDER_MT5) == "XAGUSD"
    assert (
        resolve_default_smt_pair("XAUUSDm", provider=cfg.PROVIDER_MT5) == "XAGUSDm"
    )
    assert (
        resolve_default_smt_pair(
            "XAUUSD", provider=cfg.PROVIDER_MT5, mt5_symbol_suffix=".c"
        )
        == "XAGUSD.c"
    )
    assert (
        resolve_default_smt_pair("EUR_USD", provider=cfg.PROVIDER_OANDA) == "GBP_USD"
    )
    assert (
        resolve_default_smt_pair("XAU/USD", provider=cfg.PROVIDER_TWELVEDATA)
        == "XAG/USD"
    )
    assert (
        resolve_default_smt_pair("BTCUSDT", provider=cfg.PROVIDER_BINANCE)
        == "ETHUSDT"
    )
    assert (
        resolve_default_smt_pair("ETHUSDm", provider=cfg.PROVIDER_MT5) == "BTCUSDm"
    )
    assert resolve_default_smt_pair("ETH_USD", provider=cfg.PROVIDER_OANDA) == "BTC_USD"
    assert (
        resolve_default_smt_pair("BTCUSDTm", provider=cfg.PROVIDER_MT5)
        == "ETHUSDTm"
    )
    assert (
        resolve_default_smt_pair("XAUUSD+", provider=cfg.PROVIDER_MT5) == "XAGUSD+"
    )
    assert resolve_default_smt_pair("US100", provider=cfg.PROVIDER_MT5) == "US500"
    assert resolve_default_smt_pair("USDJPY", provider=cfg.PROVIDER_OANDA) is None


def test_fetch_smt_correlation_context_mt5_oanda_twelvedata_and_guards(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import datetime, timedelta, timezone
    from smc_prompt.errors import SymbolNotFoundError
    from smc_prompt.market_context import fetch_smt_correlation_context
    from smc_prompt.mt5_source import Mt5Source
    from tests.conftest import make_candle

    q90_2 = datetime(2026, 12, 8, 12, 30, tzinfo=timezone.utc)
    q90_3 = datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc)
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
    thu_start = datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc)
    fri_start = datetime(2026, 12, 3, 23, 0, tzinfo=timezone.utc)
    xau_1h = [
        make_candle(0, "2650", "2630", open_="2635", close="2645", base=thu_start, step=timedelta(hours=1)),
        make_candle(1, "2648", "2632", open_="2645", close="2640", base=thu_start, step=timedelta(hours=1)),
        make_candle(0, "2649", "2635", open_="2640", close="2646", base=fri_start, step=timedelta(hours=1)),
    ]
    xag_1h = list(xau_1h)

    class _FakePairFetcher:
        calls: list[tuple[str, str]] = []

        def __init__(self, pair_cfg, **kwargs):
            self._cfg = pair_cfg

        def validate_symbol(self):
            from smc_prompt.provider_base import SymbolMetadata

            if "MISSING" in self._cfg.symbol:
                raise SymbolNotFoundError("not found")
            return SymbolMetadata(symbol=self._cfg.symbol, status="TRADING", tick_size="0.01")

        def fetch_klines(self, interval: str, limit: int):
            self.calls.append((self._cfg.symbol, interval))
            if interval == "5m":
                return xag_5m
            if interval == "1h":
                return xag_1h
            raise AssertionError(f"unexpected interval {interval}")

    monkeypatch.setattr("smc_prompt.market_context._build_pair_fetcher", lambda cfg_, **kw: _FakePairFetcher(cfg_))

    mt5_cfg = cfg.build_config("XAUUSDm", preset="sniper", provider=cfg.PROVIDER_MT5)
    mt5_active = Mt5Source(mt5_cfg, files_dir=str(tmp_path), symbol_suffix="m")

    line_mt5 = fetch_smt_correlation_context(
        mt5_cfg,
        active_fetcher=mt5_active,
        asset_mtf_raw=xau_1h,
        asset_ltf_raw=xau_5m,
    )
    assert line_mt5.startswith("- **Korelasi SSMT (vs XAGUSDm · MetaTrader 5 (Local)):** ")
    assert "Bullish Normal 90m SSMT (5m: Aset sweep prev Q-Low)" in line_mt5

    # Twelve Data default (tanpa smt_pair) harus skip (0 panggilan)
    _FakePairFetcher.calls.clear()
    td_cfg = cfg.build_config("XAUUSD", preset="sniper", provider=cfg.PROVIDER_TWELVEDATA)
    assert (
        fetch_smt_correlation_context(
            td_cfg, asset_mtf_raw=xau_1h, asset_ltf_raw=xau_5m
        )
        == ""
    )
    assert _FakePairFetcher.calls == []

    # Twelve Data dengan --smt-pair opt-in aktif
    line_td = fetch_smt_correlation_context(
        td_cfg,
        asset_mtf_raw=xau_1h,
        asset_ltf_raw=xau_5m,
        smt_pair="XAG/USD",
    )
    assert line_td.startswith("- **Korelasi SSMT (vs XAG/USD · Twelve Data):** ")

    # --no-smt & offline_mode harus skip
    assert (
        fetch_smt_correlation_context(
            mt5_cfg,
            active_fetcher=mt5_active,
            asset_mtf_raw=xau_1h,
            asset_ltf_raw=xau_5m,
            no_smt=True,
        )
        == ""
    )
    assert (
        fetch_smt_correlation_context(
            mt5_cfg,
            active_fetcher=mt5_active,
            asset_mtf_raw=xau_1h,
            asset_ltf_raw=xau_5m,
            offline_mode=True,
        )
        == ""
    )

    # Simbol tidak ada di broker -> fail-open ""
    assert (
        fetch_smt_correlation_context(
            mt5_cfg,
            active_fetcher=mt5_active,
            asset_mtf_raw=xau_1h,
            asset_ltf_raw=xau_5m,
            smt_pair="MISSING",
        )
        == ""
    )

    # Altcoin dengan --smt-pair BTCUSDT tidak boleh memicu output ganda di SMT_CONTEXT_LINE
    alt_cfg = cfg.build_config("SOLUSDT", preset="sniper", provider=cfg.PROVIDER_BINANCE)
    assert (
        fetch_smt_correlation_context(
            alt_cfg,
            asset_mtf_raw=xau_1h,
            asset_ltf_raw=xau_5m,
            smt_pair="BTCUSDT",
        )
        == ""
    )


def test_enrich_crypto_context_no_smt_skips_btc_network_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from smc_prompt.data_fetcher import DataFetcher
    from smc_prompt.market_acquisition import enrich_crypto_context

    sol_cfg = cfg.build_config("SOLUSDT", preset="sniper", provider=cfg.PROVIDER_BINANCE)
    fetcher = DataFetcher(sol_cfg)

    called_btc = False

    def _fail_if_called(*args, **kwargs):
        nonlocal called_btc
        called_btc = True
        return "SHOULD NOT BE CALLED"

    monkeypatch.setattr("smc_prompt.market_acquisition.fetch_derivatives_context", lambda *a, **kw: "")
    monkeypatch.setattr("smc_prompt.market_acquisition.fetch_btc_benchmark_context", _fail_if_called)

    deriv_line, btc_line = enrich_crypto_context(
        sol_cfg,
        fetcher,
        offline_mode=False,
        no_smt=True,
    )
    assert called_btc is False
    assert deriv_line == ""
    assert btc_line == ""


def test_p2_derivatives_basis_taker_top_ls_and_triad_smt() -> None:
    from datetime import datetime, timedelta, timezone
    from smc_prompt.data_fetcher import DataFetcher
    from smc_prompt.market_context import (
        fetch_smt_correlation_context,
        format_adapter_derivatives_info,
        resolve_smt_peers,
    )
    from tests.conftest import make_candle

    # 1) Pengayaan Basis Spot-Perp, Taker Buy/Sell Ratio, & Top L/S Ratio Binance
    bin_cfg = cfg.build_config("BTCUSDT", provider=cfg.PROVIDER_BINANCE)
    bin_session = _FakeSession(
        [
            (
                "/fapi/v1/premiumIndex",
                {
                    "symbol": "BTCUSDT",
                    "lastFundingRate": "0.00010000",
                    "markPrice": "60030.00",
                    "indexPrice": "60000.00",
                },
            ),
            ("/fapi/v1/openInterest", {"symbol": "BTCUSDT", "openInterest": "452100"}),
            (
                "/futures/data/openInterestHist",
                [
                    {"symbol": "BTCUSDT", "sumOpenInterest": "400000"},
                    {"symbol": "BTCUSDT", "sumOpenInterest": "452100"},
                ],
            ),
            (
                "/futures/data/takerlongshortRatio",
                [{"symbol": "BTCUSDT", "buySellRatio": "1.24"}],
            ),
            (
                "/futures/data/topLongShortPositionRatio",
                [{"symbol": "BTCUSDT", "longShortRatio": "1.55"}],
            ),
        ]
    )
    info = DataFetcher(bin_cfg, session=bin_session).fetch_derivatives_info()
    assert info["mark_price"] == "60030.00"
    assert info["index_price"] == "60000.00"
    assert info["taker_buy_sell_ratio"] == "1.24"
    assert info["top_ls_ratio"] == "1.55"

    line = format_adapter_derivatives_info(info, default_label="Binance")
    assert "Basis: +0.050%" in line
    assert "Taker B/S: 1.24" in line
    assert "Top L/S: 1.55" in line

    # 2) Resolusi Triad 3-Aset & fetch_smt_correlation_context mode Triad
    peers = resolve_smt_peers(
        "EURUSD", provider=cfg.PROVIDER_MT5, smt_triad=True
    )
    assert peers == ["GBPUSD", "DXY"]

    q1 = datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc)
    q2 = datetime(2026, 12, 8, 5, 0, tzinfo=timezone.utc)
    eur_15m = [
        make_candle(0, "1.100", "1.090", open_="1.092", close="1.098", base=q1, step=timedelta(minutes=15)),
        make_candle(1, "1.099", "1.091", open_="1.098", close="1.095", base=q1, step=timedelta(minutes=15)),
        make_candle(0, "1.105", "1.094", open_="1.095", close="1.096", base=q2, step=timedelta(minutes=15)),
    ]
    gbp_15m = [
        make_candle(0, "1.280", "1.260", open_="1.265", close="1.275", base=q1, step=timedelta(minutes=15)),
        make_candle(1, "1.278", "1.262", open_="1.275", close="1.270", base=q1, step=timedelta(minutes=15)),
        make_candle(0, "1.279", "1.268", open_="1.270", close="1.272", base=q2, step=timedelta(minutes=15)),
    ]
    dxy_15m = [
        make_candle(0, "102.0", "100.0", open_="101.5", close="100.5", base=q1, step=timedelta(minutes=15)),
        make_candle(1, "101.8", "100.2", open_="100.5", close="101.0", base=q1, step=timedelta(minutes=15)),
        make_candle(0, "101.9", "100.5", open_="101.0", close="101.5", base=q2, step=timedelta(minutes=15)),
    ]

    class _FakePairSource:
        def __init__(self, sym: str) -> None:
            self.sym = sym

        def validate_symbol(self):
            return type("Meta", (), {"symbol": self.sym})()

        def fetch_klines(self, interval: str, limit: int):
            return gbp_15m if "GBP" in self.sym else dxy_15m

    triad_cfg = cfg.build_config(
        "EURUSD",
        provider=cfg.PROVIDER_OANDA,
        htf_interval="1d",
        mtf_interval="1h",
        ltf_interval="15m",
    )

    from smc_prompt import market_context as mc
    orig_builder = mc._build_pair_fetcher
    try:
        mc._build_pair_fetcher = lambda pcfg, **kw: _FakePairSource(pcfg.symbol)  # type: ignore[assignment]
        triad_line = fetch_smt_correlation_context(
            triad_cfg,
            asset_ltf_raw=eur_15m,
            smt_pair="GBPUSD,DXY",
        )
    finally:
        mc._build_pair_fetcher = orig_builder

    assert "Korelasi Triad" in triad_line
    assert "DXY [Invers]" in triad_line
    assert "2/2 konfirmasi crack" in triad_line


def test_local_oi_snapshot_cache_delta_for_fallback_exchanges(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import datetime, timedelta, timezone
    from smc_prompt.market_context import (
        fetch_derivatives_context,
        resolve_cached_oi_delta,
    )

    monkeypatch.delenv("SMC_DISABLE_OI_CACHE", raising=False)
    monkeypatch.setenv("SMC_OI_CACHE_DIR", str(tmp_path))

    t0 = datetime(2026, 12, 6, 8, 0, tzinfo=timezone.utc)
    # Run pertama: belum ada histori pembanding -> kosong (fail-open), namun snapshot tersimpan
    assert resolve_cached_oi_delta("mexc", "BTCUSDT", "100000", now_utc=t0) == ""

    # Terlalu cepat (1 jam) -> di luar jendela 3.0-5.5 jam -> tidak memicu delta palsu
    t1 = t0 + timedelta(hours=1)
    assert resolve_cached_oi_delta("mexc", "BTCUSDT", "105000", now_utc=t1) == ""

    # Run +4 jam -> memilih snapshot t0 (100000 -> 110000 = +10.00% ~4H)
    t4 = t0 + timedelta(hours=4)
    delta = resolve_cached_oi_delta("mexc", "BTCUSDT", "110000", now_utc=t4)
    assert delta == "(+10.00% ~4H)"

    # Integrasi via fetch_derivatives_context saat Binance gagal & fallback ke MEXC
    class _FailBinance:
        def __init__(self, *a, **kw):
            pass

        def fetch_derivatives_info(self):
            return {}

    class _StubMexc:
        def __init__(self, *a, **kw):
            pass

        def fetch_derivatives_info(self):
            return {
                "source_label": "MEXC Futures",
                "funding_rate": "0.0001",
                "open_interest": "110000",
                "mark_price": "90090.0",
                "index_price": "90000.0",
            }

    # Simpan snapshot "4 jam lalu" relatif terhadap datetime.now(utc) untuk BTCUSDT bitunix
    pre_dt = datetime.now(timezone.utc) - timedelta(hours=4)
    resolve_cached_oi_delta("mexc", "ETHUSDT", "200000", now_utc=pre_dt)

    monkeypatch.setattr("smc_prompt.provider_factory.DataFetcher", _FailBinance)
    monkeypatch.setattr("smc_prompt.provider_factory.MexcSource", _StubMexc)

    eth_cfg = cfg.build_config("ETHUSDT", provider=cfg.PROVIDER_MEXC)
    line = fetch_derivatives_context(eth_cfg)
    assert "(+45.00% ~4H)" not in line
    assert "(-45.00% ~4H)" in line
    assert "Basis: +0.100%" in line
    assert "MEXC Futures" in line

    # Offline mode tidak boleh membaca/menulis cache atau mengembalikan line
    assert fetch_derivatives_context(eth_cfg, offline_mode=True) == ""


def test_fetch_smt_correlation_context_runs_4h_monthly_ssmt_on_balanced_preset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Memastikan preset balanced (htf=4h) ikut mengeksekusi Monthly SSMT 4H."""
    from smc_prompt.market_context import fetch_smt_correlation_context
    from tests.conftest import make_candle

    requested_intervals: list[str] = []

    class _RecordingPeerFetcher:
        def fetch_klines(self, interval: str, limit: int):
            requested_intervals.append(interval)
            return [make_candle(i, "105", "95", open_="100", close="102") for i in range(10)]

    monkeypatch.setattr(
        "smc_prompt.market_context._build_pair_fetcher",
        lambda *a, **kw: _RecordingPeerFetcher(),
    )

    balanced_cfg = cfg.build_config(
        "BTCUSDT",
        provider=cfg.PROVIDER_BINANCE,
        preset="balanced",  # htf=4h, mtf=1h, ltf=15m
    )
    sample = [make_candle(i, "105", "95", open_="100", close="102") for i in range(10)]
    line = fetch_smt_correlation_context(
        balanced_cfg,
        asset_htf_raw=sample,
        asset_mtf_raw=sample,
        asset_ltf_raw=sample,
    )
    assert "Korelasi SSMT" in line
    assert "4h" in requested_intervals
    assert "1h" in requested_intervals
    assert "15m" in requested_intervals


def test_in_memory_oi_snapshot_store_and_pure_formatter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Memastikan seam OiSnapshotStore in-memory bekerja tanpa menyentuh disk dan formatter tetap murni."""
    from datetime import datetime, timedelta, timezone
    from smc_prompt.market_context import (
        InMemoryOiSnapshotStore,
        fetch_derivatives_context,
        format_adapter_derivatives_info,
    )

    store = InMemoryOiSnapshotStore()
    now = datetime.now(timezone.utc)
    assert store.resolve_delta("mexc", "ETHUSDT", "200000", now_utc=now - timedelta(hours=4)) == ""

    class _FailBinance:
        def __init__(self, *a, **kw):
            pass

        def fetch_derivatives_info(self):
            return {}

    class _StubMexc:
        def __init__(self, *a, **kw):
            pass

        def fetch_derivatives_info(self):
            return {
                "source_label": "MEXC Futures",
                "funding_rate": "0.0001",
                "open_interest": "220000",
            }

    monkeypatch.setattr("smc_prompt.provider_factory.DataFetcher", _FailBinance)
    monkeypatch.setattr("smc_prompt.provider_factory.MexcSource", _StubMexc)

    eth_cfg = cfg.build_config("ETHUSDT", provider=cfg.PROVIDER_MEXC)
    line = fetch_derivatives_context(eth_cfg, oi_store=store)
    assert "(+10.00% ~4H)" in line

    # Formatter murni hanya memakai oi_delta_override tanpa menulis cache
    pure_line = format_adapter_derivatives_info(
        {"funding_rate": "0.0001", "open_interest": "220000"},
        default_label="MEXC",
        oi_delta_override="(+5.00% ~4H)",
    )
    assert "(+5.00% ~4H)" in pure_line


def test_build_mt5_symbol_candidates_with_aliases_and_dedup() -> None:
    """Memastikan kandidat fallback simbol MT5 mengurutkan suffix, tanpa suffix, dan alias."""
    from smc_prompt.market_context import build_mt5_symbol_candidates

    assert build_mt5_symbol_candidates("DXYm", suffix="m") == [
        "DXYm",
        "DXY",
        "USDXm",
        "USDX",
        "USDOLLARm",
        "USDOLLAR",
        "DXYUSDm",
        "DXYUSD",
    ]
    assert build_mt5_symbol_candidates("US100", suffix="") == ["US100", "NAS100", "USTEC"]
    assert build_mt5_symbol_candidates("GBPUSDm", suffix="m") == ["GBPUSDm", "GBPUSD"]


def test_fetch_smt_correlation_context_mt5_alias_fallback_and_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Saat broker MT5 menolak DXYm tetapi menerima USDX, fallback alias & mode Invers aktif."""
    from smc_prompt.errors import SymbolNotFoundError
    from smc_prompt.market_context import fetch_smt_correlation_context
    from smc_prompt.provider_base import SymbolMetadata
    from tests.conftest import make_candle

    class _MockPeerFetcher:
        def __init__(self, symbol: str) -> None:
            self._symbol = symbol

        def validate_symbol(self) -> SymbolMetadata:
            if self._symbol in ("GBPUSDm", "USDX"):
                return SymbolMetadata(symbol=self._symbol, status="TRADING", tick_size="0.00001")
            raise SymbolNotFoundError(f"Simbol {self._symbol} tidak ditemukan")

        def fetch_klines(self, interval: str, limit: int):
            return [make_candle(i, "105", "95", open_="100", close="102") for i in range(10)]

    monkeypatch.setattr(
        "smc_prompt.market_context._build_pair_fetcher",
        lambda pair_cfg, **kw: _MockPeerFetcher(pair_cfg.symbol),
    )

    mt5_cfg = cfg.build_config("EURUSDm", provider=cfg.PROVIDER_MT5, preset="balanced")
    sample = [make_candle(i, "105", "95", open_="100", close="102") for i in range(10)]
    warnings: list[str] = []

    line = fetch_smt_correlation_context(
        mt5_cfg,
        asset_htf_raw=sample,
        asset_mtf_raw=sample,
        asset_ltf_raw=sample,
        smt_triad=True,
        mt5_symbol_suffix="m",
        warn_callback=warnings.append,
    )
    assert "Korelasi Triad (GBPUSDm + USDX [Invers]" in line
    assert "0/2 konfirmasi crack" in line or "konfirmasi crack" in line
    assert warnings == []

    # Semua kandidat DXY gagal -> fail-open + warning non-fatal
    class _RejectDxyFetcher(_MockPeerFetcher):
        def validate_symbol(self) -> SymbolMetadata:
            if self._symbol == "GBPUSDm":
                return SymbolMetadata(symbol="GBPUSDm", status="TRADING", tick_size="0.00001")
            raise SymbolNotFoundError(f"Simbol {self._symbol} tidak ditemukan")

    monkeypatch.setattr(
        "smc_prompt.market_context._build_pair_fetcher",
        lambda pair_cfg, **kw: _RejectDxyFetcher(pair_cfg.symbol),
    )
    warnings_missing: list[str] = []
    line_partial = fetch_smt_correlation_context(
        mt5_cfg,
        asset_htf_raw=sample,
        asset_mtf_raw=sample,
        asset_ltf_raw=sample,
        smt_triad=True,
        mt5_symbol_suffix="m",
        warn_callback=warnings_missing.append,
    )
    assert "Korelasi SSMT (vs GBPUSDm" in line_partial
    assert len(warnings_missing) == 1
    assert "SMT peer MT5 'DXYm' tidak ditemukan" in warnings_missing[0]


def test_acquire_market_snapshot_prompt_records_smt_warn_without_double_emit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pada mode prompt, warning peer MT5 masuk snapshot.warnings tanpa emit ganda ke warn_callback."""
    from smc_prompt.market_acquisition import acquire_market_snapshot
    from smc_prompt.provider_base import SymbolMetadata
    from tests.conftest import make_candle

    class _FakeMt5Fetcher:
        price_notes = ()

        def __init__(self, cfg_obj: cfg.Config) -> None:
            self._cfg = cfg_obj

        def validate_symbol(self) -> SymbolMetadata:
            return SymbolMetadata(symbol=self._cfg.symbol, status="TRADING", tick_size="0.00001")

        def fetch_server_time(self):
            return make_candle(0, "1.08", "1.07").open_time

        def with_now(self, moment):
            return self

        def fetch_klines(self, interval: str, limit: int):
            return [
                make_candle(i, "1.082", "1.078", open_="1.080", close="1.081")
                for i in range(40)
            ]

        def fetch_current_price(self, **kwargs) -> Decimal:
            return Decimal("1.08100")

    def _fake_smt_ctx(*args, warn_callback=None, **kwargs) -> str:
        if warn_callback is not None:
            warn_callback("SMT peer MT5 'DXYm' tidak ditemukan (simulasi).")
        return ""

    monkeypatch.setattr(
        "smc_prompt.market_acquisition.fetch_smt_correlation_context",
        _fake_smt_ctx,
    )

    emitted: list[str] = []
    mt5_cfg = cfg.build_config("EURUSDm", provider=cfg.PROVIDER_MT5, preset="balanced")
    snapshot = acquire_market_snapshot(
        mt5_cfg,
        source_factory=lambda *a, **kw: _FakeMt5Fetcher(a[1]),
        warn_callback=emitted.append,
    )
    assert any("SMT peer MT5 'DXYm'" in w for w in snapshot.warnings)
    assert emitted == []


def test_smt_per_peer_inverse_prefix_overrides_global_inverse() -> None:
    from smc_prompt.market_context import fetch_smt_correlation_context, resolve_smt_peers
    from tests.conftest import make_candle

    peers = resolve_smt_peers(
        "EURUSD",
        provider=cfg.PROVIDER_BITUNIX_CFD,
        smt_pair="GBPUSD,!USDCHF",
    )
    assert peers == ["GBPUSD", "!USDCHF"]

    sample = [make_candle(i, "1.082", "1.078", open_="1.080", close="1.081") for i in range(40)]

    class _FakePeerSource:
        def __init__(self, symbol: str) -> None:
            self._symbol = symbol

        def with_config(self, config: cfg.Config, **kwargs: object) -> "_FakePeerSource":
            return _FakePeerSource(config.symbol)

        def validate_symbol(self) -> object:
            return type("Meta", (), {"symbol": self._symbol})()

        def fetch_klines(self, interval: str, limit: int):
            return sample

    eur_cfg = cfg.build_config("EURUSD", provider=cfg.PROVIDER_BITUNIX_CFD, preset="balanced")
    line = fetch_smt_correlation_context(
        eur_cfg,
        active_fetcher=_FakePeerSource("EURUSD"),
        asset_ltf_raw=sample,
        smt_pair="GBPUSD,!USDCHF",
        smt_inverse=True,
    )
    assert "GBPUSD [Invers]" not in line
    assert "GBPUSD" in line
    assert "USDCHF [Invers]" in line

    # Self-exclusion tetap mengenali prefiks '!' agar pair tidak dibanding dengan dirinya sendiri.
    line_self = fetch_smt_correlation_context(
        eur_cfg,
        active_fetcher=_FakePeerSource("EURUSD"),
        asset_ltf_raw=sample,
        smt_pair="!EURUSD,GBPUSD",
    )
    assert "EURUSD" not in line_self
    assert "GBPUSD" in line_self


def test_bitunix_cfd_triad_defaults_for_forex_and_indices() -> None:
    from smc_prompt.market_context import resolve_default_smt_pair, resolve_smt_peers

    assert resolve_smt_peers("EURUSD", provider=cfg.PROVIDER_BITUNIX_CFD, smt_triad=True) == [
        "GBPUSD",
        "!USDCHF",
    ]
    assert resolve_smt_peers("GBPUSD", provider=cfg.PROVIDER_BITUNIX_CFD, smt_triad=True) == [
        "EURUSD",
        "!USDCHF",
    ]
    assert resolve_smt_peers("XAUUSD", provider=cfg.PROVIDER_BITUNIX_CFD, smt_triad=True) == [
        "XAGUSD",
        "DXY",
    ]
    assert resolve_smt_peers("NAS100USD", provider=cfg.PROVIDER_BITUNIX_CFD, smt_triad=True) == [
        "US500USD",
        "US30USD",
    ]
    assert resolve_smt_peers("US100", provider=cfg.PROVIDER_BITUNIX_CFD, smt_triad=True) == [
        "US500USD",
        "US30USD",
    ]
    assert resolve_smt_peers("SPX500", provider=cfg.PROVIDER_BITUNIX_CFD, smt_triad=True) == [
        "NAS100USD",
        "US30USD",
    ]
    assert resolve_smt_peers("US30USD", provider=cfg.PROVIDER_BITUNIX_CFD, smt_triad=True) == [
        "US500USD",
        "NAS100USD",
    ]
    assert resolve_default_smt_pair("NAS100USD", provider=cfg.PROVIDER_BITUNIX_CFD) == "US500USD"
    assert resolve_default_smt_pair("US500USD", provider=cfg.PROVIDER_BITUNIX_CFD) == "NAS100USD"
    assert resolve_default_smt_pair("US30USD", provider=cfg.PROVIDER_BITUNIX_CFD) == "US500USD"
    assert resolve_default_smt_pair("US30", provider=cfg.PROVIDER_BITUNIX_CFD) == "US500USD"
    # Provider non-bitunix-cfd tetap memakai DXY untuk EURUSD triad
    assert resolve_smt_peers("EURUSD", provider=cfg.PROVIDER_MT5, smt_triad=True) == [
        "GBPUSD",
        "DXY",
    ]


def test_smt_self_exclusion_handles_alias_and_inverse_prefix() -> None:
    from smc_prompt.market_context import fetch_smt_correlation_context
    from tests.conftest import make_candle

    sample = [make_candle(i, "21500", "21400", open_="21450", close="21480") for i in range(40)]

    class _NeverCalledFetcher:
        def with_config(self, config: cfg.Config, **kwargs: object) -> "_NeverCalledFetcher":
            raise AssertionError(f"Seharusnya tidak memanggil peer untuk {config.symbol}")

    us100_cfg = cfg.build_config("US100", provider=cfg.PROVIDER_BITUNIX_CFD, preset="balanced")
    for self_peer in ("US100", "NAS100USD", "!US100"):
        assert (
            fetch_smt_correlation_context(
                us100_cfg,
                active_fetcher=_NeverCalledFetcher(),
                asset_ltf_raw=sample,
                smt_pair=self_peer,
            )
            == ""
        )

    sol_cfg = cfg.build_config("SOLUSDT", provider=cfg.PROVIDER_BINANCE, preset="sniper")
    assert (
        fetch_smt_correlation_context(
            sol_cfg,
            active_fetcher=_NeverCalledFetcher(),
            asset_ltf_raw=sample,
            smt_pair="!BTCUSDT",
        )
        == ""
    )


