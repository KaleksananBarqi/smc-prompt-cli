"""Provider-layer tests: mapping, volume gating, parsing (network-free).

The suite drives the Twelve Data and OANDA sources through a fake HTTP session,
so no live credential or network access is required. Binance behaviour is
covered by the golden render test, which also proves the provider change left
its output byte-identical.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from smc_prompt import cli
from smc_prompt import config as cfg
from smc_prompt.errors import ConfigError, NetworkError
from smc_prompt.oanda_source import OandaSource
from smc_prompt.provider_base import (
    aggregate_candles,
    iso_to_utc,
    price_sanity_warning,
    price_within_band,
)
from smc_prompt.structure_analyzer import compute_relative_volume
from smc_prompt.twelvedata_source import TwelveDataSource
from smc_prompt.models import Candle
from smc_prompt.errors import NetworkError, SymbolNotFoundError

from .conftest import HTF_CSV, LTF_CSV, MTF_CSV, make_candle

_NOW = datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc)


# --------------------------------------------------------------------------
# Fake transport
# --------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, payload: object, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> object:
        return self._payload


class _FakeSession:
    """Routes a request to the first payload whose path substring matches.

    Routes are ordered, so a more specific path must be registered before a
    generic prefix (``/v3/accounts/1/pricing`` before ``/v3/accounts``).
    """

    def __init__(self, routes: list[tuple[str, object]]) -> None:
        self._routes = routes
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, params=None, timeout=None, headers=None):
        self.calls.append((url, dict(params or {})))
        for fragment, payload in self._routes:
            if fragment in url:
                if isinstance(payload, Exception):
                    raise payload
                return _FakeResponse(payload)
        raise AssertionError(f"no fake route matched {url}")


def _twelvedata_routes(rows: list[dict], *, quote: object = None) -> list[tuple[str, object]]:
    quote_payload = (
        quote if quote is not None else {"symbol": "XAU/USD", "close": "2405.50"}
    )
    return [
        ("/time_series", {"values": rows}),
        ("/quote", quote_payload),
    ]


def _oanda_routes(rows: list[dict], *, precision: int = 3) -> list[tuple[str, object]]:
    # Order matters: the candle URL also contains "/instruments", so the
    # specific fragments must precede the generic ones.
    return [
        ("/candles", {"candles": rows}),
        (
            "/pricing",
            {"prices": [{"bids": [{"price": "2404.00"}], "asks": [{"price": "2406.00"}]}]},
        ),
        (
            "/instruments",
            {"instruments": [{"name": "XAU_USD", "displayPrecision": precision}]},
        ),
        ("/v3/accounts", {"accounts": [{"id": "101-001-1234567-001"}]}),
    ]


def _td_row(stamp: str, close: str = "2405.50") -> dict:
    return {
        "datetime": stamp,
        "open": "2400.10",
        "high": "2410.00",
        "low": "2395.00",
        "close": close,
        "volume": "0",
    }


def _oanda_row(stamp: str, *, complete: bool = True) -> dict:
    return {
        "time": stamp,
        "volume": 4321,
        "complete": complete,
        "mid": {"o": "2400.100", "h": "2410.000", "l": "2395.000", "c": "2405.500"},
    }


@pytest.fixture
def xau_config() -> cfg.Config:
    return cfg.build_config(
        "XAUUSD", provider=cfg.PROVIDER_TWELVEDATA, htf_interval="1d"
    )


# --------------------------------------------------------------------------
# Symbol / interval mapping
# --------------------------------------------------------------------------


def test_provider_symbol_metals_use_explicit_table() -> None:
    assert cfg.provider_symbol(cfg.PROVIDER_TWELVEDATA, "xauusd") == "XAU/USD"
    assert cfg.provider_symbol(cfg.PROVIDER_OANDA, "XAUUSD") == "XAU_USD"
    assert cfg.provider_symbol(cfg.PROVIDER_BINANCE, "xauusd") == "XAUUSD"


def test_provider_symbol_currency_pair_heuristic() -> None:
    assert cfg.provider_symbol(cfg.PROVIDER_TWELVEDATA, "EURUSD") == "EUR/USD"
    assert cfg.provider_symbol(cfg.PROVIDER_OANDA, "USDJPY") == "USD_JPY"


def test_provider_symbol_non_fx_passes_through() -> None:
    assert cfg.provider_symbol(cfg.PROVIDER_OANDA, "WTICO_USD") == "WTICO_USD"


def test_provider_interval_maps_native_4h() -> None:
    # Both FX providers serve 4h natively, so the default MTF tier needs no
    # aggregation.
    assert cfg.provider_interval(cfg.PROVIDER_TWELVEDATA, "4h") == "4h"
    assert cfg.provider_interval(cfg.PROVIDER_OANDA, "4h") == "H4"
    assert cfg.provider_interval(cfg.PROVIDER_TWELVEDATA, "1d") == "1day"
    assert cfg.provider_interval(cfg.PROVIDER_OANDA, "1d") == "D"


def test_provider_interval_unsupported_raises_config_error() -> None:
    with pytest.raises(ConfigError) as excinfo:
        cfg.provider_interval(cfg.PROVIDER_OANDA, "12h")
    assert "--provider" not in str(excinfo.value)  # message names the provider
    assert "OANDA" in str(excinfo.value)
    assert "12h" in str(excinfo.value)


def test_build_config_rejects_unknown_provider() -> None:
    with pytest.raises(ConfigError):
        cfg.build_config("XAUUSD", provider="metatrader")


def test_build_config_sets_volume_availability_per_provider() -> None:
    assert cfg.build_config("BTCUSDT").volume_available is True
    for provider in (cfg.PROVIDER_TWELVEDATA, cfg.PROVIDER_OANDA):
        config = cfg.build_config("XAUUSD", provider=provider)
        assert config.volume_available is False
        assert config.provider_label in {"Twelve Data", "OANDA"}


# --------------------------------------------------------------------------
# Volume gating
# --------------------------------------------------------------------------


def test_relative_volume_disabled_returns_none() -> None:
    candles = [make_candle(i, high=10 + i, low=9 + i, volume="5") for i in range(5)]
    assert compute_relative_volume(candles, enabled=False) is None
    assert compute_relative_volume(candles, enabled=True) is not None


# --------------------------------------------------------------------------
# Timestamp / aggregation helpers
# --------------------------------------------------------------------------


def test_iso_to_utc_truncates_nanoseconds() -> None:
    parsed = iso_to_utc("2026-07-15T00:00:00.123456789Z")
    assert parsed == datetime(
        2026, 7, 15, 0, 0, 0, 123456, tzinfo=timezone.utc
    )


def test_iso_to_utc_accepts_space_separator_and_z() -> None:
    assert iso_to_utc("2026-07-15 01:30:00") == datetime(
        2026, 7, 15, 1, 30, tzinfo=timezone.utc
    )


def test_aggregate_candles_rolls_two_into_one() -> None:
    candles = [
        make_candle(0, high=10, low=8, open_="9", close="9.5", volume="2"),
        make_candle(1, high=12, low=9, open_="9.5", close="11", volume="3"),
    ]
    rolled = aggregate_candles(candles, 2)
    assert len(rolled) == 1
    assert rolled[0].open == Decimal("9")
    assert rolled[0].high == Decimal("12")
    assert rolled[0].low == Decimal("8")
    assert rolled[0].close == Decimal("11")
    assert rolled[0].volume == Decimal("5")


def test_aggregate_candles_drops_leading_partial_bucket() -> None:
    candles = [make_candle(i, high=10, low=8) for i in range(5)]
    rolled = aggregate_candles(candles, 2)
    # 5 candles -> 1 dropped lead + 2 aligned buckets.
    assert len(rolled) == 2
    assert rolled[0].open_time == candles[1].open_time


def test_aggregate_candles_is_closed_requires_all_constituents() -> None:
    candles = [
        make_candle(0, high=10, low=8, is_closed=True),
        make_candle(1, high=11, low=9, is_closed=False),
    ]
    assert aggregate_candles(candles, 2)[0].is_closed is False


def test_price_band_helpers_are_shared_with_binance() -> None:
    candle = make_candle(0, high=100, low=90)
    assert price_within_band(Decimal("95"), candle, Decimal("1")) is True
    assert price_within_band(Decimal("500"), candle, Decimal("1")) is False
    # No reference/tolerance degrades to "always plausible".
    assert price_within_band(Decimal("500"), None, None) is True


def test_price_sanity_warning_omits_binance_wording() -> None:
    candle = make_candle(0, high=100, low=90)
    message = price_sanity_warning(
        Decimal("500"), candle, Decimal("1"), symbol="XAUUSD"
    )
    assert message is not None
    assert "possible stale XAUUSD ticker data" in message
    assert "Binance" not in message


# --------------------------------------------------------------------------
# Twelve Data
# --------------------------------------------------------------------------


def test_twelvedata_fetch_klines_orders_chronologically(
    xau_config: cfg.Config,
) -> None:
    # The API is documented newest-first; the source must normalize that.
    rows = [
        _td_row("2026-07-17 00:00:00", close="2402"),
        _td_row("2026-07-16 00:00:00", close="2401"),
        _td_row("2026-07-15 00:00:00", close="2400"),
    ]
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=_FakeSession(_twelvedata_routes(rows)),
        now=lambda: _NOW,
    )
    candles = source.fetch_klines("1d", 3)
    assert [c.close for c in candles] == [
        Decimal("2400"),
        Decimal("2401"),
        Decimal("2402"),
    ]
    assert candles[0].open_time == datetime(2026, 7, 15, tzinfo=timezone.utc)


def test_twelvedata_derives_close_time_and_closure(xau_config: cfg.Config) -> None:
    rows = [_td_row("2026-07-15 00:00:00")]
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=_FakeSession(_twelvedata_routes(rows)),
        now=lambda: _NOW,
    )
    candle = source.fetch_klines("1d", 1)[0]
    # 1d interval -> close_time is the next midnight UTC.
    assert candle.close_time == datetime(2026, 7, 16, tzinfo=timezone.utc)
    assert candle.is_closed is True


def test_twelvedata_validate_symbol_yields_two_dp_tick(
    xau_config: cfg.Config,
) -> None:
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=_FakeSession(_twelvedata_routes([])),
        now=lambda: _NOW,
    )
    entry = source.validate_symbol()
    tick = cli._extract_tick_size(entry)
    assert tick is not None
    assert cfg.decimals_from_tick_size(tick) == 2
    assert entry["status"] == "TRADING"


def test_twelvedata_current_price_uses_quote_mid(xau_config: cfg.Config) -> None:
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=_FakeSession(_twelvedata_routes([], quote={"close": "2412.34"})),
        now=lambda: _NOW,
    )
    assert source.fetch_current_price() == Decimal("2412.34")


def test_twelvedata_requires_api_key(xau_config: cfg.Config) -> None:
    with pytest.raises(ConfigError):
        TwelveDataSource(xau_config, api_key="")


def test_twelvedata_error_envelope_maps_to_symbol_not_found(
    xau_config: cfg.Config,
) -> None:
    routes = [
        ("/time_series", {"status": "error", "code": 404, "message": "not found"}),
    ]
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=_FakeSession(routes),
        now=lambda: _NOW,
    )
    from smc_prompt.errors import SymbolNotFoundError

    with pytest.raises(SymbolNotFoundError):
        source.fetch_klines("1d", 10)


# --------------------------------------------------------------------------
# OANDA
# --------------------------------------------------------------------------


def _oanda_source(config: cfg.Config, rows: list[dict], *, precision: int = 3):
    return OandaSource(
        config,
        token="test-token",
        session=_FakeSession(_oanda_routes(rows, precision=precision)),
        now=lambda: _NOW,
    )


def test_oanda_fetch_klines_parses_mid_block_and_complete_flag() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    rows = [
        _oanda_row("2026-07-15T00:00:00.000000000Z", complete=True),
        _oanda_row("2026-07-16T00:00:00.000000000Z", complete=False),
    ]
    candles = _oanda_source(config, rows).fetch_klines("1d", 2)

    assert candles[0].open == Decimal("2400.100")
    assert candles[0].high == Decimal("2410.000")
    assert candles[0].close == Decimal("2405.500")
    # 9-digit nanoseconds parsed via truncation.
    assert candles[0].open_time == datetime(2026, 7, 15, tzinfo=timezone.utc)
    # ``complete`` is authoritative over the host clock.
    assert candles[0].is_closed is True
    assert candles[1].is_closed is False


def test_oanda_volume_is_zeroed_not_mislabelled() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    rows = [_oanda_row("2026-07-15T00:00:00.000000000Z")]
    candle = _oanda_source(config, rows).fetch_klines("1d", 1)[0]
    # OANDA reports a tick count; emitting it as "volume" would mislabel it as
    # [FAKTA], so the provider zeroes it.
    assert candle.volume == Decimal("0")
    assert config.volume_available is False


def test_oanda_validate_symbol_uses_venue_display_precision() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    rows = [_oanda_row("2026-07-15T00:00:00.000000000Z")]
    entry = _oanda_source(config, rows, precision=3).validate_symbol()
    tick = cli._extract_tick_size(entry)
    assert tick is not None
    assert cfg.decimals_from_tick_size(tick) == 3


def test_oanda_current_price_is_bid_ask_midpoint() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    rows = [_oanda_row("2026-07-15T00:00:00.000000000Z")]
    price = _oanda_source(config, rows).fetch_current_price()
    # (2404.00 + 2406.00) / 2
    assert price == Decimal("2405")


def test_oanda_requires_token() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    with pytest.raises(ConfigError):
        OandaSource(config, token="")


def test_oanda_rejects_unknown_environment() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    with pytest.raises(ConfigError):
        OandaSource(config, token="t", environment="staging")


def test_oanda_missing_time_key_raises_network_error() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)

    row = _oanda_row("2026-07-15T00:00:00.000000000Z")
    del row["time"]

    with pytest.raises(NetworkError, match="returned a candle without a time"):
        _oanda_source(config, [row]).fetch_klines("1d", 1)


# --------------------------------------------------------------------------
# CLI integration
# --------------------------------------------------------------------------


def test_cli_requires_key_for_twelvedata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(cli.TWELVEDATA_KEY_ENV, raising=False)
    with pytest.raises(ConfigError):
        cli.run(
            "XAUUSD",
            htf_candles=60,
            mtf_candles=120,
            ltf_candles=100,
            swing_lookback=5,
            distance_reference="nearest",
            include_atr=True,
            output_dir=str(tmp_path),
            provider=cfg.PROVIDER_TWELVEDATA,
            twelvedata_key=None,
        )


def test_cli_reads_key_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The env fallback supplies the credential when no flag is passed."""

    from smc_prompt.provider_factory import make_provider_source

    monkeypatch.setenv(cli.TWELVEDATA_KEY_ENV, "env-key")
    monkeypatch.delenv(cli.OANDA_TOKEN_ENV, raising=False)
    key, token, account = cli._resolve_credentials(None, None, None)
    assert key == "env-key"
    assert token is None and account is None

    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_TWELVEDATA)
    source = make_provider_source(
        config,
        twelvedata_key=key,
        oanda_token=token,
        oanda_account_id=account,
        oanda_env=cfg.OANDA_ENV_PRACTICE,
    )
    assert isinstance(source, TwelveDataSource)
    assert source._api_key == "env-key"


def test_offline_run_names_the_selected_provider(tmp_path: Path) -> None:
    """The prompt's provenance line follows ``--provider`` without new bytes.

    Offline mode keeps the run network-free while still exercising the provider
    label, so this proves the frozen template can name any provider.
    """

    result = cli.run(
        "XAUUSD",
        htf_candles=60,
        mtf_candles=120,
        ltf_candles=100,
        swing_lookback=5,
        distance_reference="nearest",
        include_atr=True,
        output_dir=str(tmp_path),
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        input_csv=str(HTF_CSV),
        htf_file=str(HTF_CSV),
        mtf_file=str(MTF_CSV),
        ltf_file=str(LTF_CSV),
        provider=cfg.PROVIDER_TWELVEDATA,
    )

    assert "live market data API (Twelve Data)" in result.prompt
    assert "Binance" not in result.prompt
    # Volume facts are suppressed for a volume-less provider.
    assert "spike: unknown" in result.prompt
    assert "{{" not in result.prompt and "}}" not in result.prompt


def test_offline_run_hides_delisted_warning_when_volume_unavailable(
    tmp_path: Path,
) -> None:
    result = cli.run(
        "XAUUSD",
        htf_candles=60,
        mtf_candles=120,
        ltf_candles=100,
        swing_lookback=5,
        distance_reference="nearest",
        include_atr=True,
        output_dir=str(tmp_path),
        htf_interval="1d",
        mtf_interval="4h",
        ltf_interval="1h",
        input_csv=str(HTF_CSV),
        htf_file=str(HTF_CSV),
        mtf_file=str(MTF_CSV),
        ltf_file=str(LTF_CSV),
        provider=cfg.PROVIDER_OANDA,
    )
    assert not any("delisted" in warning for warning in result.warnings)

def test_oanda_init_kwargs() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    sleep_called = False
    rand_called = False
    def my_sleep(s): nonlocal sleep_called; sleep_called = True
    def my_rand(): nonlocal rand_called; rand_called = True; return 0.5

    source = OandaSource(config, token="test", sleep=my_sleep, rand=my_rand)
    # The HTTP client should use the provided functions
    source._http._sleep(0.1)
    source._http._rand()
    assert sleep_called
    assert rand_called

def test_oanda_price_notes() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    source = _oanda_source(config, [])
    assert source.price_notes == ()
    source._price_notes.append("test note")
    assert source.price_notes == ("test note",)

def test_oanda_with_now() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    source = _oanda_source(config, [])
    source._display_precision = 4
    moment = datetime(2027, 1, 1, tzinfo=timezone.utc)
    clone = source.with_now(moment)
    assert clone._now() == moment
    assert clone._display_precision == 4

def test_oanda_server_time() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    source = OandaSource(config, token="test")
    # Returns datetime.now(timezone.utc)
    t = source.fetch_server_time()
    assert t.tzinfo == timezone.utc

def test_oanda_resolve_account_id_errors() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)

    # NetworkError
    source1 = OandaSource(
        config, token="test",
        session=_FakeSession([("/v3/accounts", NetworkError("fail"))])
    )
    assert source1._resolve_account_id() is None

    # Missing/invalid accounts
    source2 = OandaSource(
        config, token="test",
        session=_FakeSession([("/v3/accounts", {})])
    )
    assert source2._resolve_account_id() is None

    # Invalid accounts list
    source3 = OandaSource(
        config, token="test",
        session=_FakeSession([("/v3/accounts", {"accounts": [123]})])
    )
    assert source3._resolve_account_id() is None

    # Account missing ID
    source4 = OandaSource(
        config, token="test",
        session=_FakeSession([("/v3/accounts", {"accounts": [{"no_id": True}]})])
    )
    assert source4._resolve_account_id() is None

    # Valid but cached later
    source5 = OandaSource(
        config, token="test",
        session=_FakeSession([("/v3/accounts", {"accounts": [{"id": "acc-1"}]})])
    )
    assert source5._resolve_account_id() == "acc-1"
    assert source5._resolve_account_id() == "acc-1"  # Hit cache

def test_oanda_read_display_precision_errors() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)

    # account_id is None -> None
    source1 = OandaSource(
        config, token="test",
        session=_FakeSession([("/v3/accounts", NetworkError("fail"))])
    )
    assert source1._read_display_precision() is None

    # Network error on instruments
    source2 = OandaSource(
        config, token="test",
        session=_FakeSession([
            ("/v3/accounts/acc-1/instruments", NetworkError("fail")),
            ("/v3/accounts", {"accounts": [{"id": "acc-1"}]})
        ])
    )
    assert source2._read_display_precision() is None

    # Missing instruments
    source3 = OandaSource(
        config, token="test",
        session=_FakeSession([
            ("/v3/accounts/acc-1/instruments", {}),
            ("/v3/accounts", {"accounts": [{"id": "acc-1"}]})
        ])
    )
    assert source3._read_display_precision() is None

    # Invalid instrument entry, bad name, invalid precision
    source4 = OandaSource(
        config, token="test",
        session=_FakeSession([
            ("/v3/accounts/acc-1/instruments", {"instruments": [
                123,
                {"name": "OTHER"},
                {"name": "XAU_USD", "displayPrecision": "invalid"},
            ]}),
            ("/v3/accounts", {"accounts": [{"id": "acc-1"}]})
        ])
    )
    assert source4._read_display_precision() is None

    # Invalid precision type that raises ValueError/TypeError inside int()
    source5 = OandaSource(
        config, token="test",
        session=_FakeSession([
            ("/v3/accounts/acc-1/instruments", {"instruments": [
                {"name": "XAU_USD", "displayPrecision": None},
            ]}),
            ("/v3/accounts", {"accounts": [{"id": "acc-1"}]})
        ])
    )
    assert source5._read_display_precision() is None

    # Out of bounds precision
    source6 = OandaSource(
        config, token="test",
        session=_FakeSession([
            ("/v3/accounts/acc-1/instruments", {"instruments": [
                {"name": "XAU_USD", "displayPrecision": 99},
            ]}),
            ("/v3/accounts", {"accounts": [{"id": "acc-1"}]})
        ])
    )
    assert source6._read_display_precision() is None

    # Success, verify caching
    source7 = OandaSource(
        config, token="test",
        session=_FakeSession([
            ("/v3/accounts/acc-1/instruments", {"instruments": [
                {"name": "XAU_USD", "displayPrecision": 4},
            ]}),
            ("/v3/accounts", {"accounts": [{"id": "acc-1"}]})
        ])
    )
    assert source7._read_display_precision() == 4
    assert source7._read_display_precision() == 4  # Hits cache


def test_oanda_candle_from_row_errors() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    source = _oanda_source(config, [])

    # Missing price data
    with pytest.raises(NetworkError, match="without price data"):
        source._candle_from_row({}, canonical_interval="1d", context="test")

    # Missing time
    with pytest.raises(NetworkError, match="without a time"):
        source._candle_from_row({"mid": {"o": "1", "h": "1", "l": "1", "c": "1"}}, canonical_interval="1d", context="test")

    # Unparseable time
    with pytest.raises(NetworkError, match="unparseable time"):
        source._candle_from_row({
            "mid": {"o": "1", "h": "1", "l": "1", "c": "1"},
            "time": "invalid_time"
        }, canonical_interval="1d", context="test")

def test_oanda_candle_from_row_fallback_closure() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    now_moment = datetime(2026, 7, 16, 0, 0, 0, tzinfo=timezone.utc)
    source = OandaSource(config, token="test", now=lambda: now_moment)

    # Not using 'complete' field boolean, fall back to comparing with host clock
    row = {
        "mid": {"o": "1", "h": "1", "l": "1", "c": "1"},
        "time": "2026-07-15T00:00:00.000000000Z",
        "complete": "not_a_bool"
    }
    # For "1d", close_time is 2026-07-16 00:00:00
    # Host clock is exactly 2026-07-16 00:00:00.
    # The condition is is_closed = self._now() >= close_time + timedelta(seconds=1)
    # 2026-07-16 00:00:00 is not >= 2026-07-16 00:00:01, so is_closed is False
    candle = source._candle_from_row(row, canonical_interval="1d", context="test")
    assert candle.is_closed is False

    # Move time slightly past close_time + 1s
    source2 = OandaSource(
        config, token="test",
        now=lambda: datetime(2026, 7, 16, 0, 0, 1, tzinfo=timezone.utc)
    )
    candle2 = source2._candle_from_row(row, canonical_interval="1d", context="test")
    assert candle2.is_closed is True


def test_oanda_validate_symbol_not_found() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    source = OandaSource(
        config, token="test",
        session=_FakeSession([
            ("/v3/instruments/XAU_USD/candles", {"candles": []})
        ])
    )
    with pytest.raises(SymbolNotFoundError, match="is not available on OANDA"):
        source.validate_symbol()

def test_oanda_fetch_klines_errors() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)

    # Unexpected payload (not a dict)
    source1 = OandaSource(
        config, token="test",
        session=_FakeSession([
            ("/v3/instruments/XAU_USD/candles", ["not_a_dict"])
        ])
    )
    with pytest.raises(NetworkError, match="Unexpected"):
        source1.fetch_klines("1d", 10)

    # Missing/empty candles array
    source2 = OandaSource(
        config, token="test",
        session=_FakeSession([
            ("/v3/instruments/XAU_USD/candles", {"candles": []})
        ])
    )
    with pytest.raises(NetworkError, match="returned no"):
        source2.fetch_klines("1d", 10)

def test_oanda_first_price_and_midpoint_edge_cases() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    source = _oanda_source(config, [])

    # _first_price logic
    assert source._first_price(None) is None
    assert source._first_price([123]) is None  # item not dict
    assert source._first_price([{"no_price": True}]) is None
    assert source._first_price([{"price": "123.45"}]) == Decimal("123.45")

    # _midpoint logic
    with pytest.raises(NetworkError, match="returned no usable side"):
        source._midpoint(None, None)

    assert source._midpoint(Decimal("10"), None) == Decimal("10")
    assert source._midpoint(None, Decimal("20")) == Decimal("20")
    assert source._midpoint(Decimal("10"), Decimal("20")) == Decimal("15")

def test_oanda_fetch_current_price_errors_and_fallback() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)

    # We need a fallback candles route to test fallback properly.
    def make_fallback_routes(pricing_payload, acc_id_payload=None):
        if acc_id_payload is None:
            acc_id_payload = {"accounts": [{"id": "acc-1"}]}
        return [
            ("/v3/instruments/XAU_USD/candles", {"candles": [
                _oanda_row("2026-07-15T00:00:00Z")
            ]}),
            ("/pricing", pricing_payload),
            ("/v3/accounts", acc_id_payload)
        ]

    # No account id available
    source1 = OandaSource(
        config, token="test",
        session=_FakeSession(make_fallback_routes({"prices": []}, NetworkError("fail")))
    )
    assert source1.fetch_current_price() == Decimal("2405.500")
    assert "cannot query /pricing" in source1.price_notes[0]

    # Empty prices array
    source2 = OandaSource(
        config, token="test",
        session=_FakeSession(make_fallback_routes({"prices": []}))
    )
    assert source2.fetch_current_price() == Decimal("2405.500")
    assert "returned no price entry" in source2.price_notes[0]

    # Using closeoutBid / closeoutAsk when bids/asks missing
    source3 = OandaSource(
        config, token="test",
        session=_FakeSession(make_fallback_routes({
            "prices": [{
                "closeoutBid": "2000",
                "closeoutAsk": "2010"
            }]
        }))
    )
    # closeout midpoint is 2005
    # Band check: ref candle not passed, so tolerance is None -> returns True
    assert source3.fetch_current_price() == Decimal("2005")

    # Both sets missing
    source4 = OandaSource(
        config, token="test",
        session=_FakeSession(make_fallback_routes({
            "prices": [{}]
        }))
    )
    assert source4.fetch_current_price() == Decimal("2405.500")
    assert "returned neither bid nor ask" in source4.price_notes[0]

    # Negative price logic
    source5 = OandaSource(
        config, token="test",
        session=_FakeSession(make_fallback_routes({
            "prices": [{
                "closeoutBid": "-10",
                "closeoutAsk": "0"
            }]
        }))
    )
    assert source5.fetch_current_price() == Decimal("2405.500")
    assert "invalid non-positive price (-5)" in source5.price_notes[0]

    # Out of band logic
    source6 = OandaSource(
        config, token="test",
        session=_FakeSession(make_fallback_routes({
            "prices": [{"bids": [{"price": "5000"}], "asks": [{"price": "5000"}]}]
        }))
    )
    ref_candle = Candle(
        open_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
        open=Decimal("100"), high=Decimal("110"), low=Decimal("90"), close=Decimal("100"),
        volume=Decimal("1"), close_time=datetime(2026, 1, 2, tzinfo=timezone.utc), is_closed=True
    )
    assert source6.fetch_current_price(reference_candle=ref_candle, tolerance=Decimal("10")) == Decimal("2405.500")
    assert "outside the last closed candle range" in source6.price_notes[0]


def test_oanda_read_display_precision_empty_instruments_loop() -> None:
    config = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_OANDA)
    # Instruments list has items, but none of them match the requested instrument
    source = OandaSource(
        config, token="test",
        session=_FakeSession([
            ("/v3/accounts/acc-1/instruments", {"instruments": [
                {"name": "NOT_XAU_USD", "displayPrecision": 4},
                {"name": "ALSO_NOT", "displayPrecision": 3},
            ]}),
            ("/v3/accounts", {"accounts": [{"id": "acc-1"}]})
        ])
    )
    assert source._read_display_precision() is None


def test_twelvedata_sleep_and_rand_args(xau_config: cfg.Config) -> None:
    def fake_sleep(t: float) -> None:
        pass
    def fake_rand() -> float:
        return 0.5
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        sleep=fake_sleep,
        rand=fake_rand,
    )
    assert source._http._sleep == fake_sleep
    assert source._http._rand == fake_rand

def test_twelvedata_with_now_and_fetch_server_time(xau_config: cfg.Config) -> None:
    source = TwelveDataSource(xau_config, api_key="test-key")
    now_point = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    new_source = source.with_now(now_point)
    assert new_source._now() == now_point

    server_time = source.fetch_server_time()
    assert isinstance(server_time, datetime)
    assert server_time.tzinfo == timezone.utc

def test_twelvedata_fetch_klines_missing_datetime(xau_config: cfg.Config) -> None:
    rows = [{"open": "1", "high": "2", "low": "1", "close": "1"}]
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=_FakeSession(_twelvedata_routes(rows)),
        now=lambda: _NOW,
    )
    from smc_prompt.errors import NetworkError
    with pytest.raises(NetworkError, match="returned a row without a datetime"):
        source.fetch_klines("1d", 1)

def test_twelvedata_fetch_klines_invalid_datetime(xau_config: cfg.Config) -> None:
    rows = [{"datetime": "not-a-date", "open": "1", "high": "2", "low": "1", "close": "1"}]
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=_FakeSession(_twelvedata_routes(rows)),
        now=lambda: _NOW,
    )
    from smc_prompt.errors import NetworkError
    with pytest.raises(NetworkError, match="returned an unparseable datetime"):
        source.fetch_klines("1d", 1)

def test_twelvedata_validate_symbol_no_symbol(xau_config: cfg.Config) -> None:
    routes = [("/quote", {"not_symbol": "x"})]
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=_FakeSession(routes),
        now=lambda: _NOW,
    )
    from smc_prompt.errors import SymbolNotFoundError
    with pytest.raises(SymbolNotFoundError, match="is not available on Twelve Data"):
        source.validate_symbol()

def test_twelvedata_fetch_klines_invalid_payload(xau_config: cfg.Config) -> None:
    routes = [("/time_series", "not-a-dict")]
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=_FakeSession(routes),
        now=lambda: _NOW,
    )
    from smc_prompt.errors import NetworkError
    with pytest.raises(NetworkError, match="Unexpected XAU/USD 1d candles payload"):
        source.fetch_klines("1d", 1)

def test_twelvedata_fetch_klines_no_values(xau_config: cfg.Config) -> None:
    routes = [("/time_series", {"status": "ok"})]
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=_FakeSession(routes),
        now=lambda: _NOW,
    )
    from smc_prompt.errors import NetworkError
    with pytest.raises(NetworkError, match="Twelve Data returned no XAU/USD 1d candles"):
        source.fetch_klines("1d", 1)

def test_twelvedata_fetch_current_price_errors(xau_config: cfg.Config) -> None:
    from smc_prompt.errors import NetworkError

    # Missing close field
    routes1 = [
        ("/quote", {"symbol": "XAU/USD"}),
        ("/time_series", {"values": [_td_row("2026-07-15 00:00:00")]})
    ]
    source1 = TwelveDataSource(xau_config, api_key="test", session=_FakeSession(routes1), now=lambda: _NOW)
    assert source1.fetch_current_price() == Decimal("2405.50")
    assert "returned no close field" in source1.price_notes[0]

    # Non-positive price
    routes2 = [
        ("/quote", {"symbol": "XAU/USD", "close": "0"}),
        ("/time_series", {"values": [_td_row("2026-07-15 00:00:00")]})
    ]
    source2 = TwelveDataSource(xau_config, api_key="test", session=_FakeSession(routes2), now=lambda: _NOW)
    assert source2.fetch_current_price() == Decimal("2405.50")
    assert "invalid non-positive price" in source2.price_notes[0]

    # Outside band
    routes3 = [
        ("/quote", {"symbol": "XAU/USD", "close": "3000"}),
        ("/time_series", {"values": [_td_row("2026-07-15 00:00:00")]})
    ]
    source3 = TwelveDataSource(xau_config, api_key="test", session=_FakeSession(routes3), now=lambda: _NOW)
    from smc_prompt.models import Candle
    ref = Candle(
        open_time=datetime(2026, 7, 15, tzinfo=timezone.utc),
        open=Decimal("2400"), high=Decimal("2410"), low=Decimal("2390"), close=Decimal("2405"), volume=Decimal("0"),
        close_time=datetime(2026, 7, 16, tzinfo=timezone.utc), is_closed=True
    )
    assert source3.fetch_current_price(reference_candle=ref, tolerance=Decimal("1")) == Decimal("2405.50")
    assert "outside the last closed candle range" in source3.price_notes[0]


class _RichResponse:
    def __init__(
        self,
        payload: object,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}

    def json(self) -> object:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _SequenceSession:
    def __init__(self, responses: list[_RichResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, params=None, timeout=None, headers=None):
        self.calls.append((url, dict(params or {})))
        if not self._responses:
            raise AssertionError(f"No more fake responses for {url}")
        return self._responses.pop(0)


def test_twelvedata_json_429_retries_and_raises_network_error(
    xau_config: cfg.Config,
) -> None:
    scalp_cfg = cfg.build_config("XAUUSD", preset="scalp", provider=cfg.PROVIDER_TWELVEDATA)
    err_body = {
        "status": "error",
        "code": 429,
        "message": "You have run out of API credits for the current minute.",
    }
    session = _SequenceSession([
        _RichResponse(err_body),
        _RichResponse(err_body),
        _RichResponse(err_body),
    ])
    sleeps: list[float] = []
    source = TwelveDataSource(
        scalp_cfg,
        api_key="test-key",
        session=session,
        sleep=sleeps.append,
        now=lambda: _NOW,
    )
    with pytest.raises(NetworkError, match="rate limit exceeded"):
        source.fetch_klines("5m", 10)
    assert len(session.calls) == scalp_cfg.retry_max
    assert len(sleeps) == scalp_cfg.retry_max - 1


def test_twelvedata_json_429_recovers_on_retry(xau_config: cfg.Config) -> None:
    err_body = {"status": "error", "code": 429, "message": "Rate limit"}
    ok_body = {"values": [_td_row("2026-07-15 00:00:00", close="2410.00")]}
    session = _SequenceSession([_RichResponse(err_body), _RichResponse(ok_body)])
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=session,
        sleep=lambda _: None,
        now=lambda: _NOW,
    )
    candles = source.fetch_klines("1d", 1)
    assert len(candles) == 1
    assert candles[0].close == Decimal("2410.00")


def test_twelvedata_json_401_and_403_raise_config_error(
    xau_config: cfg.Config,
) -> None:
    for code in (401, 403):
        session = _SequenceSession([
            _RichResponse({"status": "error", "code": code, "message": "denied"}),
        ])
        source = TwelveDataSource(
            xau_config,
            api_key="test-key",
            session=session,
            sleep=lambda _: None,
            now=lambda: _NOW,
        )
        with pytest.raises(ConfigError):
            source.validate_symbol()
        assert len(session.calls) == 1


def test_twelvedata_json_500_raises_network_error(xau_config: cfg.Config) -> None:
    err_body = {"status": "error", "code": 500, "message": "Internal error"}
    session = _SequenceSession([
        _RichResponse(err_body),
        _RichResponse(err_body),
        _RichResponse(err_body),
    ])
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=session,
        sleep=lambda _: None,
        now=lambda: _NOW,
    )
    with pytest.raises(NetworkError, match="server error"):
        source.fetch_klines("1d", 1)


def test_twelvedata_http_429_respects_retry_after_and_surfaces_rate_limit() -> None:
    scalp_cfg = cfg.build_config("XAUUSD", preset="scalp", provider=cfg.PROVIDER_TWELVEDATA)
    body = {"status": "error", "code": 429, "message": "API credits exhausted"}
    session = _SequenceSession([
        _RichResponse(body, status_code=429, headers={"Retry-After": "7"}),
        _RichResponse(body, status_code=429, headers={"Retry-After": "9"}),
        _RichResponse(body, status_code=429, headers={"Retry-After": "11"}),
    ])
    sleeps: list[float] = []
    source = TwelveDataSource(
        scalp_cfg,
        api_key="test-key",
        session=session,
        sleep=sleeps.append,
        now=lambda: _NOW,
    )
    with pytest.raises(NetworkError, match="Rate limit exceeded.*API credits exhausted"):
        source.fetch_klines("5m", 10)
    assert sleeps == [7.0, 9.0]


def test_twelvedata_fetch_current_price_degrades_to_reference_candle_on_rate_limit() -> None:
    scalp_cfg = cfg.build_config("XAUUSD", preset="scalp", provider=cfg.PROVIDER_TWELVEDATA)
    body = {"status": "error", "code": 429, "message": "API credits exhausted"}
    session = _SequenceSession([
        _RichResponse(body, status_code=429),
        _RichResponse(body, status_code=429),
        _RichResponse(body, status_code=429),
        _RichResponse(body, status_code=429),
        _RichResponse(body, status_code=429),
        _RichResponse(body, status_code=429),
    ])
    source = TwelveDataSource(
        scalp_cfg,
        api_key="test-key",
        session=session,
        sleep=lambda _: None,
        now=lambda: _NOW,
    )
    ref = Candle(
        open_time=datetime(2026, 7, 15, 0, 0, tzinfo=timezone.utc),
        open=Decimal("3720"),
        high=Decimal("3735"),
        low=Decimal("3718"),
        close=Decimal("3728.73"),
        volume=Decimal("0"),
        close_time=datetime(2026, 7, 15, 0, 5, tzinfo=timezone.utc),
        is_closed=True,
    )
    price = source.fetch_current_price(reference_candle=ref, tolerance=Decimal("5"))
    assert price == Decimal("3728.73")
    assert len(source.price_notes) == 1
    assert "3728.73" in source.price_notes[0]


def test_twelvedata_with_now_preserves_sleep_and_rand(xau_config: cfg.Config) -> None:
    def fake_sleep(t: float) -> None:
        pass

    def fake_rand() -> float:
        return 0.5

    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        sleep=fake_sleep,
        rand=fake_rand,
    )
    cloned = source.with_now(_NOW)
    assert cloned._http.sleep_fn == fake_sleep
    assert cloned._http.rand_fn == fake_rand


def test_twelvedata_http_429_caps_retry_after_and_ignores_non_finite() -> None:
    scalp_cfg = cfg.build_config("XAUUSD", preset="scalp", provider=cfg.PROVIDER_TWELVEDATA)
    body = {"status": "error", "code": 429, "message": "API credits exhausted"}
    session = _SequenceSession([
        _RichResponse(body, status_code=429, headers={"Retry-After": "120"}),
        _RichResponse(body, status_code=429, headers={"Retry-After": "nan"}),
        _RichResponse({"values": [_td_row("2026-07-15 00:00:00", close="2415.00")]}),
    ])
    sleeps: list[float] = []
    source = TwelveDataSource(
        scalp_cfg,
        api_key="test-key",
        session=session,
        sleep=sleeps.append,
        rand=lambda: 0.5,
        now=lambda: _NOW,
    )
    candles = source.fetch_klines("5m", 1)
    assert candles[0].close == Decimal("2415.00")
    assert sleeps[0] == 60.0
    assert sleeps[1] == scalp_cfg.retry_backoff_base * scalp_cfg.retry_backoff_factor


def test_twelvedata_http_4xx_5xx_extracts_json_details(xau_config: cfg.Config) -> None:
    # HTTP 401 -> ConfigError with JSON message
    s401 = _SequenceSession([_RichResponse({"message": "invalid api key"}, status_code=401)])
    src401 = TwelveDataSource(xau_config, api_key="k", session=s401, sleep=lambda _: None)
    with pytest.raises(ConfigError, match="Details: invalid api key"):
        src401.validate_symbol()

    # HTTP 404 -> SymbolNotFoundError with JSON message
    s404 = _SequenceSession([_RichResponse({"message": "unknown pair"}, status_code=404)])
    src404 = TwelveDataSource(xau_config, api_key="k", session=s404, sleep=lambda _: None)
    with pytest.raises(SymbolNotFoundError, match="Details: unknown pair"):
        src404.validate_symbol()

    # HTTP 403 -> NetworkError with JSON message
    s403 = _SequenceSession([_RichResponse({"message": "plan blocked"}, status_code=403)])
    src403 = TwelveDataSource(xau_config, api_key="k", session=s403, sleep=lambda _: None)
    with pytest.raises(NetworkError, match="HTTP 403 from .*: plan blocked"):
        src403.validate_symbol()

    # HTTP 500 -> NetworkError with JSON message after retries
    s500 = _SequenceSession([
        _RichResponse({"message": "upstream down"}, status_code=500),
        _RichResponse({"message": "upstream down"}, status_code=500),
        _RichResponse({"message": "upstream down"}, status_code=500),
    ])
    src500 = TwelveDataSource(xau_config, api_key="k", session=s500, sleep=lambda _: None)
    with pytest.raises(NetworkError, match="HTTP 500 from .*: upstream down"):
        src500.validate_symbol()


def test_twelvedata_string_200_code_not_treated_as_error(xau_config: cfg.Config) -> None:
    session = _SequenceSession([
        _RichResponse({"code": "200", "values": [_td_row("2026-07-15 00:00:00", close="2408.00")]})
    ])
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=session,
        sleep=lambda _: None,
        now=lambda: _NOW,
    )
    candles = source.fetch_klines("1d", 1)
    assert candles[0].close == Decimal("2408.00")


def test_twelvedata_fetch_current_price_rejects_unclosed_reference_candle(
    xau_config: cfg.Config,
) -> None:
    body = {"status": "error", "code": 429, "message": "API credits exhausted"}
    session = _SequenceSession([
        _RichResponse(body, status_code=429) for _ in range(6)
    ])
    source = TwelveDataSource(
        xau_config,
        api_key="test-key",
        session=session,
        sleep=lambda _: None,
        now=lambda: _NOW,
    )
    unclosed_ref = Candle(
        open_time=datetime(2026, 7, 15, 0, 0, tzinfo=timezone.utc),
        open=Decimal("3720"),
        high=Decimal("3735"),
        low=Decimal("3718"),
        close=Decimal("3728.73"),
        volume=Decimal("0"),
        close_time=datetime(2026, 7, 15, 0, 5, tzinfo=timezone.utc),
        is_closed=False,
    )
    with pytest.raises(NetworkError, match="Rate limit exceeded"):
        source.fetch_current_price(reference_candle=unclosed_ref, tolerance=Decimal("5"))


def test_all_adapters_implement_with_config_preserving_credentials_and_seams(
    tmp_path: Path,
) -> None:
    """Seluruh 8 adapter mendukung kloning ``with_config`` tanpa membocorkan atribut privat."""

    import requests

    from smc_prompt.bitunix_source import BitunixSource
    from smc_prompt.csv_source import LocalCsvSource
    from smc_prompt.data_fetcher import DataFetcher
    from smc_prompt.gate_source import GateSource
    from smc_prompt.mexc_source import MexcSource
    from smc_prompt.mt5_source import Mt5Source
    from smc_prompt.oanda_source import OandaSource
    from tests.conftest import HTF_CSV, LTF_CSV, MTF_CSV

    sess = requests.Session()
    fixed_now = lambda: _NOW  # noqa: E731
    noop_sleep = lambda _: None  # noqa: E731

    # 1-4: Crypto adapters
    for prov, cls in (
        (cfg.PROVIDER_BINANCE, DataFetcher),
        (cfg.PROVIDER_BITUNIX, BitunixSource),
        (cfg.PROVIDER_MEXC, MexcSource),
        (cfg.PROVIDER_GATE, GateSource),
    ):
        c1 = cfg.build_config("BTCUSDT", provider=prov)
        c2 = cfg.build_config("ETHUSDT", provider=prov)
        src = cls(c1, session=sess, sleep=noop_sleep, now=fixed_now)
        cloned = src.with_config(c2)
        assert isinstance(cloned, cls)
        assert cloned._config.symbol == "ETHUSDT"
        assert cloned.http_session is sess
        assert cloned._now() == _NOW

    # 5: OandaSource
    o1 = cfg.build_config("EURUSD", provider=cfg.PROVIDER_OANDA)
    o2 = cfg.build_config("GBPUSD", provider=cfg.PROVIDER_OANDA)
    o_src = OandaSource(
        o1,
        token="tok-123",
        environment=cfg.OANDA_ENV_LIVE,
        account_id="acc-9",
        session=sess,
        sleep=noop_sleep,
        now=fixed_now,
    )
    o_clone = o_src.with_config(o2)
    assert isinstance(o_clone, OandaSource)
    assert o_clone.instrument == "GBP_USD"
    assert o_clone._token == "tok-123"
    assert o_clone._environment == cfg.OANDA_ENV_LIVE
    assert o_clone._account_id == "acc-9"
    assert o_clone.http_session is sess

    # 6: TwelveDataSource
    t1 = cfg.build_config("XAUUSD", provider=cfg.PROVIDER_TWELVEDATA)
    t2 = cfg.build_config("XAGUSD", provider=cfg.PROVIDER_TWELVEDATA)
    t_src = TwelveDataSource(
        t1,
        api_key="td-key-1",
        session=sess,
        sleep=noop_sleep,
        now=fixed_now,
    )
    t_clone = t_src.with_config(t2)
    assert isinstance(t_clone, TwelveDataSource)
    assert t_clone._config.symbol == "XAGUSD"
    assert t_clone._api_key == "td-key-1"
    assert t_clone.http_session is sess

    # 7: Mt5Source
    m1 = cfg.build_config("XAUUSDm", provider=cfg.PROVIDER_MT5)
    m2 = cfg.build_config("XAGUSDm", provider=cfg.PROVIDER_MT5)
    m_src = Mt5Source(
        m1,
        files_dir=str(tmp_path),
        symbol_suffix="m",
        timeout_seconds=12.0,
        now=fixed_now,
    )
    m_clone = m_src.with_config(m2)
    assert isinstance(m_clone, Mt5Source)
    assert m_clone._config.symbol == "XAGUSDm"
    assert m_clone._symbol_suffix == "m"
    assert m_clone._files_dir == tmp_path
    assert m_clone._timeout_seconds == 12.0

    # 8: LocalCsvSource
    l1 = cfg.build_config("BTCUSDT", htf_interval="1d", mtf_interval="4h", ltf_interval="1h")
    l2 = cfg.build_config("ETHUSDT", htf_interval="1d", mtf_interval="4h", ltf_interval="1h")
    l_src = LocalCsvSource(l1, htf_file=str(HTF_CSV), mtf_file=str(MTF_CSV), ltf_file=str(LTF_CSV))
    l_clone = l_src.with_config(l2)
    assert isinstance(l_clone, LocalCsvSource)
    assert l_clone._config.symbol == "ETHUSDT"
