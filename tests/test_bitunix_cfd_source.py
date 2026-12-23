"""Unit tests untuk BitunixCfdSource (100% offline dengan mock requests.Session)."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
import requests

from smc_prompt import config as cfg
from smc_prompt.bitunix_cfd_source import BitunixCfdSource
from smc_prompt.errors import NetworkError, SymbolNotFoundError
from smc_prompt.models import Candle


def _mock_response(payload: object, *, status_code: int = 200) -> MagicMock:
    response = MagicMock(spec=requests.Response)
    response.status_code = status_code
    response.json.return_value = payload
    response.headers = {}
    return response


@pytest.fixture
def eurusd_config() -> cfg.Config:
    return cfg.build_config("EURUSD", provider=cfg.PROVIDER_BITUNIX_CFD)


def test_interval_map_locks_critical_tokens() -> None:
    expected = {
        "1m": "1min",
        "3m": "3min",
        "5m": "5min",
        "15m": "15min",
        "30m": "30min",
        "1h": "60min",
        "2h": "2h",
        "4h": "4h",
        "6h": "6h",
        "8h": "8h",
        "12h": "12h",
        "1d": "1day",
        "1w": "1week",
        "1M": "1month",
    }
    assert cfg.BITUNIX_CFD_INTERVAL_MAP == expected
    for canonical, api_token in expected.items():
        assert cfg.provider_interval(cfg.PROVIDER_BITUNIX_CFD, canonical) == api_token


def test_symbol_normalization_strips_separators() -> None:
    assert cfg.provider_symbol(cfg.PROVIDER_BITUNIX_CFD, "EUR/USD") == "EURUSD"
    assert cfg.provider_symbol(cfg.PROVIDER_BITUNIX_CFD, "eur_usd") == "EURUSD"
    assert cfg.provider_symbol(cfg.PROVIDER_BITUNIX_CFD, "eurusd") == "EURUSD"
    assert cfg.provider_symbol(cfg.PROVIDER_BITUNIX_CFD, "xau/usd") == "XAUUSD"


def test_validate_symbol_anti_truncation_tick_size(eurusd_config: cfg.Config) -> None:
    session = MagicMock(spec=requests.Session)
    session.get.return_value = _mock_response(
        {
            "code": "0",
            "msg": "SUCCESS",
            "data": [
                ["1700000000", "1.0676", "1.068", "1.0675", "1.0679"],
                ["1700000900", "1.0679", "1.0681", "1.0678", "1.06799"],
            ],
        }
    )

    source = BitunixCfdSource(eurusd_config, session=session)
    meta = source.validate_symbol()

    assert meta["symbol"] == "EURUSD"
    assert meta["status"] == "TRADING"
    assert meta.tick_size == "0.00001"
    called_params = session.get.call_args.kwargs["params"]
    assert called_params["limit"] == 20
    assert called_params["interval"] == "15min"
    assert called_params["end"] == 0
    assert called_params["price_type"] == "bid"


def test_validate_symbol_xauusd_precision() -> None:
    xau_config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_BITUNIX_CFD)
    session = MagicMock(spec=requests.Session)
    session.get.return_value = _mock_response(
        {
            "code": "0",
            "msg": "SUCCESS",
            "data": [
                ["1700000000", "3593.7", "3594", "3593", "3593.73"],
            ],
        }
    )

    meta = BitunixCfdSource(xau_config, session=session).validate_symbol()
    assert meta.tick_size == "0.01"


def test_validate_symbol_fallback_decimals_when_integer() -> None:
    xau_config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_BITUNIX_CFD)
    session = MagicMock(spec=requests.Session)
    session.get.return_value = _mock_response(
        {
            "code": "0",
            "msg": "SUCCESS",
            "data": [
                ["1700000000", "3593", "3594", "3592", "3593"],
            ],
        }
    )

    meta = BitunixCfdSource(xau_config, session=session).validate_symbol()
    assert meta.tick_size == "0.01"


def test_validate_symbol_empty_data_raises_not_found(eurusd_config: cfg.Config) -> None:
    session = MagicMock(spec=requests.Session)
    session.get.return_value = _mock_response(
        {"code": "0", "msg": "SUCCESS", "data": []}
    )

    with pytest.raises(SymbolNotFoundError, match="EURUSD"):
        BitunixCfdSource(eurusd_config, session=session).validate_symbol()


def test_envelope_double_validation_rejects_code_0_invalid_params(
    eurusd_config: cfg.Config,
) -> None:
    session = MagicMock(spec=requests.Session)
    session.get.return_value = _mock_response(
        {"code": "0", "msg": "invalid parameters:price_type", "data": []}
    )

    with pytest.raises(NetworkError, match="invalid parameters:price_type"):
        BitunixCfdSource(eurusd_config, session=session).validate_symbol()


def test_envelope_symbol_not_enabled_raises_not_found(
    eurusd_config: cfg.Config,
) -> None:
    session = MagicMock(spec=requests.Session)
    session.get.return_value = _mock_response(
        {"code": "1", "msg": "invalid parameters, symbol not enabled", "data": []}
    )

    with pytest.raises(SymbolNotFoundError, match="symbol not enabled"):
        BitunixCfdSource(eurusd_config, session=session).validate_symbol()


def test_http_block_suggests_oanda_or_mt5_fallback(
    eurusd_config: cfg.Config,
) -> None:
    session = MagicMock(spec=requests.Session)
    session.get.return_value = _mock_response({}, status_code=403)

    with pytest.raises(NetworkError, match="--provider oanda"):
        BitunixCfdSource(eurusd_config, session=session).validate_symbol()


def test_fetch_klines_parses_5_columns_and_marks_forming_candle(
    eurusd_config: cfg.Config,
) -> None:
    session = MagicMock(spec=requests.Session)
    t0 = 1700000000
    t1 = t0 + 900  # 15m kemudian
    session.get.return_value = _mock_response(
        {
            "code": "0",
            "msg": "SUCCESS",
            "data": [
                [str(t0), "1.0680", "1.0685", "1.0678", "1.0682"],
                [str(t1), "1.0682", "1.0686", "1.0681", "1.0684"],
            ],
        }
    )

    # Saat t1 + 100s, candle pertama sudah tutup, candle kedua masih forming.
    now_moment = datetime.fromtimestamp(t1 + 100, tz=timezone.utc)
    candles = BitunixCfdSource(
        eurusd_config, session=session, now=lambda: now_moment
    ).fetch_klines("15m", 2)

    assert len(candles) == 2
    assert candles[0].open_time == datetime.fromtimestamp(t0, tz=timezone.utc)
    assert candles[0].close_time == datetime.fromtimestamp(t1, tz=timezone.utc)
    assert candles[0].open == Decimal("1.0680")
    assert candles[0].high == Decimal("1.0685")
    assert candles[0].low == Decimal("1.0678")
    assert candles[0].close == Decimal("1.0682")
    assert candles[0].volume == Decimal("0")
    assert candles[0].is_closed is True

    assert candles[1].open_time == datetime.fromtimestamp(t1, tz=timezone.utc)
    assert candles[1].is_closed is False


def test_fetch_klines_uses_exact_delta_for_6h_and_3m(
    eurusd_config: cfg.Config,
) -> None:
    session = MagicMock(spec=requests.Session)
    t0 = 1700000000
    session.get.return_value = _mock_response(
        {
            "code": "0",
            "msg": "SUCCESS",
            "data": [[str(t0), "1.0680", "1.0690", "1.0670", "1.0685"]],
        }
    )
    now_moment = datetime.fromtimestamp(t0 + 60, tz=timezone.utc)
    src = BitunixCfdSource(eurusd_config, session=session, now=lambda: now_moment)

    c_3m = src.fetch_klines("3m", 1)
    assert c_3m[0].close_time == datetime.fromtimestamp(t0 + 180, tz=timezone.utc)

    c_6h = src.fetch_klines("6h", 1)
    assert c_6h[0].close_time == datetime.fromtimestamp(t0 + 21600, tz=timezone.utc)


def test_fetch_klines_pagination_exclusive_end_dedup_and_order(
    eurusd_config: cfg.Config,
) -> None:
    session = MagicMock(spec=requests.Session)
    base_ts = 1700000000
    # Halaman 1 (1000 candle terbaru): ts dari base_ts + 1000*900 .. base_ts + 1999*900
    page1_rows = [
        [str(base_ts + i * 900), "1.0680", "1.0685", "1.0675", "1.0682"]
        for i in range(1000, 2000)
    ]
    # Halaman 2: menyertakan duplikat ts paling tua halaman 1 untuk uji deduplikasi.
    page2_rows = [
        [str(base_ts + i * 900), "1.0670", "1.0675", "1.0665", "1.0672"]
        for i in range(990, 1001)
    ]
    session.get.side_effect = [
        _mock_response({"code": "0", "msg": "SUCCESS", "data": page1_rows}),
        _mock_response({"code": "0", "msg": "SUCCESS", "data": page2_rows}),
    ]

    candles = BitunixCfdSource(eurusd_config, session=session).fetch_klines("15m", 1005)

    assert len(candles) == 1005
    assert session.get.call_count == 2
    assert session.get.call_args_list[0].kwargs["params"]["end"] == 0
    assert (
        session.get.call_args_list[1].kwargs["params"]["end"]
        == base_ts + 1000 * 900
    )
    # Urutan wajib oldest-first tanpa timestamp duplikat.
    timestamps = [c.open_time for c in candles]
    assert timestamps == sorted(timestamps)
    assert len(timestamps) == len(set(timestamps))
    assert candles[0].open_time == datetime.fromtimestamp(
        base_ts + 995 * 900, tz=timezone.utc
    )


def test_fetch_klines_anti_loop_guard(eurusd_config: cfg.Config) -> None:
    session = MagicMock(spec=requests.Session)
    base_ts = 1700000000
    page = [
        [str(base_ts + i * 900), "1.0680", "1.0685", "1.0675", "1.0682"]
        for i in range(1000)
    ]
    # Server mengembalikan data identik lagi (bug/batas histori).
    session.get.side_effect = [
        _mock_response({"code": "0", "msg": "SUCCESS", "data": page}),
        _mock_response({"code": "0", "msg": "SUCCESS", "data": page}),
    ]

    candles = BitunixCfdSource(eurusd_config, session=session).fetch_klines("15m", 1200)
    assert len(candles) == 1000
    assert session.get.call_count == 2


def test_fetch_current_price_spread_and_execution_note(
    eurusd_config: cfg.Config,
) -> None:
    session = MagicMock(spec=requests.Session)
    session.get.side_effect = [
        _mock_response(
            {
                "code": "0",
                "msg": "SUCCESS",
                "data": [["1700000000", "1.06820", "1.06835", "1.06815", "1.06830"]],
            }
        ),
        _mock_response(
            {
                "code": "0",
                "msg": "SUCCESS",
                "data": [["1700000000", "1.06829", "1.06844", "1.06824", "1.06839"]],
            }
        ),
    ]

    source = BitunixCfdSource(eurusd_config, session=session)
    price = source.fetch_current_price()

    assert price == Decimal("1.06830")
    assert source.execution_context_note == (
        "- **Konteks Eksekusi Bitunix CFD:** Bid=1.06830 | Ask=1.06839 | "
        "Spread=0.00009 (~0.9 pips) (candle=bid); "
        "candle 1d/1w berpatokan 00:00 UTC; "
        "feed OHLC-only tanpa volume (abaikan syarat Volume Spike)."
    )
    assert session.get.call_args_list[0].kwargs["params"]["price_type"] == "bid"
    assert session.get.call_args_list[1].kwargs["params"]["price_type"] == "ask"


def test_fetch_current_price_ask_failure_is_fail_open(
    eurusd_config: cfg.Config,
) -> None:
    session = MagicMock(spec=requests.Session)
    session.get.side_effect = [
        _mock_response(
            {
                "code": "0",
                "msg": "SUCCESS",
                "data": [["1700000000", "1.06820", "1.06835", "1.06815", "1.06830"]],
            }
        ),
        _mock_response({"code": "0", "msg": "invalid parameters:price_type", "data": []}),
    ]

    source = BitunixCfdSource(eurusd_config, session=session)
    price = source.fetch_current_price()

    assert price == Decimal("1.06830")
    assert "Bid=1.06830" in source.execution_context_note
    assert "OHLC-only" in source.execution_context_note
    assert "00:00 UTC" in source.execution_context_note


def test_fetch_current_price_falls_back_to_reference_candle(
    eurusd_config: cfg.Config,
) -> None:
    session = MagicMock(spec=requests.Session)
    session.get.return_value = _mock_response(
        {"code": "0", "msg": "SUCCESS", "data": []}
    )
    ref = Candle(
        open_time=datetime(2026, 12, 22, tzinfo=timezone.utc),
        open=Decimal("1.06800"),
        high=Decimal("1.06850"),
        low=Decimal("1.06790"),
        close=Decimal("1.06825"),
        volume=Decimal("0"),
        close_time=datetime(2026, 12, 22, 0, 15, tzinfo=timezone.utc),
        is_closed=True,
    )

    source = BitunixCfdSource(eurusd_config, session=session)
    price = source.fetch_current_price(reference_candle=ref)
    assert price == Decimal("1.06825")


def test_with_now_and_with_config_preserve_clock_and_session(
    eurusd_config: cfg.Config,
) -> None:
    session = MagicMock(spec=requests.Session)
    source = BitunixCfdSource(eurusd_config, session=session)
    fixed = datetime(2026, 12, 23, 7, 13, 17, tzinfo=timezone.utc)

    cloned = source.with_now(fixed)
    assert cloned.fetch_server_time() == fixed
    assert cloned.http_session is session

    gbp_config = cfg.build_config("GBPUSD", provider=cfg.PROVIDER_BITUNIX_CFD)
    reconfigured = cloned.with_config(gbp_config)
    assert reconfigured.fetch_server_time() == fixed
    assert reconfigured.http_session is session


def test_provider_factory_and_failover_isolation(eurusd_config: cfg.Config) -> None:
    from smc_prompt.provider_factory import (
        is_standard_crypto_adapter,
        make_provider_source,
    )

    assert cfg.PROVIDER_BITUNIX_CFD in cfg.PROVIDERS
    assert cfg.PROVIDER_BITUNIX_CFD not in cfg.CRYPTO_FAILOVER_CHAIN
    assert eurusd_config.volume_available is False

    source = make_provider_source(eurusd_config)
    assert isinstance(source, BitunixCfdSource)
    assert is_standard_crypto_adapter(source) is False


def test_fetch_current_price_fallback_preserves_ohlc_note_and_stale_weekend(
    eurusd_config: cfg.Config,
) -> None:
    session = MagicMock(spec=requests.Session)
    # Timestamp jauh lebih tua dari reference_candle (simulasi data weekend basi).
    stale_ts = int(datetime(2026, 12, 18, 21, 0, tzinfo=timezone.utc).timestamp())
    session.get.return_value = _mock_response(
        {
            "code": "0",
            "msg": "SUCCESS",
            "data": [[str(stale_ts), "1.0670", "1.0675", "1.0668", "1.0671"]],
        }
    )
    ref = Candle(
        open_time=datetime(2026, 12, 22, 0, 0, tzinfo=timezone.utc),
        open=Decimal("1.06800"),
        high=Decimal("1.06850"),
        low=Decimal("1.06790"),
        close=Decimal("1.06825"),
        volume=Decimal("0"),
        close_time=datetime(2026, 12, 22, 0, 15, tzinfo=timezone.utc),
        is_closed=True,
    )
    now_moment = datetime(2026, 12, 23, 7, 0, tzinfo=timezone.utc)
    source = BitunixCfdSource(eurusd_config, session=session, now=lambda: now_moment)

    price = source.fetch_current_price(reference_candle=ref)
    assert price == Decimal("1.06825")
    assert "fallback close" in source.execution_context_note
    assert "OHLC-only" in source.execution_context_note
    assert "00:00 UTC" in source.execution_context_note
    assert any("weekend" in note.lower() for note in source.price_notes)


def test_fetch_current_price_respects_ask_price_type() -> None:
    ask_cfg = cfg.build_config("EURUSD", provider=cfg.PROVIDER_BITUNIX_CFD)
    session = MagicMock(spec=requests.Session)
    session.get.side_effect = [
        _mock_response(
            {
                "code": "0",
                "msg": "SUCCESS",
                "data": [["1700000000", "1.06829", "1.06844", "1.06824", "1.06839"]],
            }
        ),
        _mock_response(
            {
                "code": "0",
                "msg": "SUCCESS",
                "data": [["1700000000", "1.06820", "1.06835", "1.06815", "1.06830"]],
            }
        ),
    ]

    source = BitunixCfdSource(ask_cfg, price_type="ask", session=session)
    price = source.fetch_current_price()

    assert price == Decimal("1.06839")
    assert (
        "Bid=1.06830 | Ask=1.06839 | Spread=0.00009 (~0.9 pips) (candle=ask)"
        in source.execution_context_note
    )


def test_bitunix_cfd_renders_fx_cfd_cost_model_and_execution_note(
    eurusd_config: cfg.Config,
) -> None:
    from smc_prompt.models import REQUIRED_PLACEHOLDERS
    from smc_prompt.template_renderer import render

    dummy_payload = {key: "val" for key in REQUIRED_PLACEHOLDERS}
    dummy_payload["HTF_ATR14"] = "0.0050"
    dummy_payload["MTF_ATR14"] = "0.0020"
    dummy_payload["LTF_ATR14"] = "0.0008"
    exec_note = (
        "- **Konteks Eksekusi Bitunix CFD:** Bid=1.06830 | Ask=1.06839 | "
        "Spread=0.00009 (~0.9 pips) (candle=bid); "
        "candle 1d/1w berpatokan 00:00 UTC; "
        "feed OHLC-only tanpa volume (abaikan syarat Volume Spike)."
    )
    rendered = render(
        dummy_payload,
        include_atr=True,
        provider_name=eurusd_config.provider_label,
        is_fx_cfd_cost_model=(eurusd_config.provider not in cfg.CRYPTO_FAILOVER_CHAIN),
        execution_note_line=exec_note,
    ).text
    assert exec_note in rendered
    assert "spread aktual broker + komisi ECN" in rendered
    assert "BEP + buffer spread/komisi" in rendered


def test_smt_triad_warns_non_fatal_when_dxy_missing_on_bitunix_cfd() -> None:
    from smc_prompt.market_context import fetch_smt_correlation_context

    eur_cfg = cfg.build_config("EURUSD", provider=cfg.PROVIDER_BITUNIX_CFD, preset="balanced")
    base_ts = 1700000000
    candles = [
        Candle(
            open_time=datetime.fromtimestamp(base_ts + i * 900, tz=timezone.utc),
            open=Decimal("1.0680"),
            high=Decimal("1.0690"),
            low=Decimal("1.0670"),
            close=Decimal("1.0685"),
            volume=Decimal("0"),
            close_time=datetime.fromtimestamp(base_ts + (i + 1) * 900, tz=timezone.utc),
            is_closed=True,
        )
        for i in range(40)
    ]

    class _FakePeerSource:
        def __init__(self, symbol: str) -> None:
            self._symbol = symbol

        def with_config(self, config: cfg.Config, **kwargs: object) -> "_FakePeerSource":
            return _FakePeerSource(config.symbol)

        def validate_symbol(self) -> object:
            if self._symbol == "DXY":
                raise SymbolNotFoundError("symbol not enabled")
            return MagicMock(symbol=self._symbol)

        def fetch_klines(self, interval: str, limit: int) -> list[Candle]:
            return candles

    warnings: list[str] = []
    line = fetch_smt_correlation_context(
        eur_cfg,
        active_fetcher=_FakePeerSource("EURUSD"),
        asset_ltf_raw=candles,
        smt_pair="GBPUSD,DXY",
        warn_callback=warnings.append,
    )

    assert "GBPUSD" in line
    assert len(warnings) == 1
    assert "DXY" in warnings[0]
    assert "--smt-pair GBPUSD,!USDCHF" in warnings[0]
    assert "--smt-inverse" not in warnings[0]


def test_smt_triad_eurusd_uses_usdchf_inverse_without_warning() -> None:
    from smc_prompt.market_context import fetch_smt_correlation_context

    eur_cfg = cfg.build_config("EURUSD", provider=cfg.PROVIDER_BITUNIX_CFD, preset="balanced")
    base_ts = 1700000000
    candles = [
        Candle(
            open_time=datetime.fromtimestamp(base_ts + i * 900, tz=timezone.utc),
            open=Decimal("1.0680"),
            high=Decimal("1.0690"),
            low=Decimal("1.0670"),
            close=Decimal("1.0685"),
            volume=Decimal("0"),
            close_time=datetime.fromtimestamp(base_ts + (i + 1) * 900, tz=timezone.utc),
            is_closed=True,
        )
        for i in range(40)
    ]

    class _FakePeerSource:
        def __init__(self, symbol: str) -> None:
            self._symbol = symbol

        def with_config(self, config: cfg.Config, **kwargs: object) -> "_FakePeerSource":
            return _FakePeerSource(config.symbol)

        def validate_symbol(self) -> object:
            if self._symbol == "DXY":
                raise SymbolNotFoundError("symbol not enabled")
            return MagicMock(symbol=self._symbol)

        def fetch_klines(self, interval: str, limit: int) -> list[Candle]:
            return candles

    warnings: list[str] = []
    line = fetch_smt_correlation_context(
        eur_cfg,
        active_fetcher=_FakePeerSource("EURUSD"),
        asset_ltf_raw=candles,
        smt_triad=True,
        warn_callback=warnings.append,
    )

    assert "GBPUSD [Invers]" not in line
    assert "GBPUSD" in line
    assert "USDCHF [Invers]" in line
    assert warnings == []


def test_execution_context_note_spread_units_jpy_and_non_fx() -> None:
    jpy_cfg = cfg.build_config("USDJPY", provider=cfg.PROVIDER_BITUNIX_CFD)
    jpy_session = MagicMock(spec=requests.Session)
    jpy_session.get.side_effect = [
        _mock_response(
            {
                "code": "0",
                "msg": "SUCCESS",
                "data": [["1700000000", "156.100", "156.150", "156.080", "156.120"]],
            }
        ),
        _mock_response(
            {
                "code": "0",
                "msg": "SUCCESS",
                "data": [["1700000000", "156.112", "156.162", "156.092", "156.132"]],
            }
        ),
    ]
    jpy_src = BitunixCfdSource(jpy_cfg, session=jpy_session)
    jpy_src.fetch_current_price()
    assert "Spread=0.012 (~1.2 pips)" in jpy_src.execution_context_note

    xau_cfg = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_BITUNIX_CFD)
    xau_session = MagicMock(spec=requests.Session)
    xau_session.get.side_effect = [
        _mock_response(
            {
                "code": "0",
                "msg": "SUCCESS",
                "data": [["1700000000", "3593.50", "3594.00", "3593.00", "3593.70"]],
            }
        ),
        _mock_response(
            {
                "code": "0",
                "msg": "SUCCESS",
                "data": [["1700000000", "3593.85", "3594.35", "3593.35", "3594.05"]],
            }
        ),
    ]
    xau_src = BitunixCfdSource(xau_cfg, session=xau_session)
    xau_src.fetch_current_price()
    assert "Spread=0.35 (satuan harga)" in xau_src.execution_context_note
    assert "00:00 UTC" in xau_src.execution_context_note
    assert "OHLC-only" in xau_src.execution_context_note
    assert "Volume Spike" in xau_src.execution_context_note

    idx_cfg = cfg.build_config("US100", provider=cfg.PROVIDER_BITUNIX_CFD)
    idx_session = MagicMock(spec=requests.Session)
    idx_session.get.side_effect = [
        _mock_response(
            {
                "code": "0",
                "msg": "SUCCESS",
                "data": [["1700000000", "21500.0", "21510.0", "21490.0", "21505.0"]],
            }
        ),
        _mock_response(
            {
                "code": "0",
                "msg": "SUCCESS",
                "data": [["1700000000", "21501.5", "21511.5", "21491.5", "21506.5"]],
            }
        ),
    ]
    idx_src = BitunixCfdSource(idx_cfg, session=idx_session)
    idx_src.fetch_current_price()
    assert "Spread=1.5 (satuan harga)" in idx_src.execution_context_note

