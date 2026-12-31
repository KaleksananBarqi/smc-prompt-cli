"""Pengujian unit untuk parser, validator, dan renderer ``smc_prompt.outlook_state``."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from smc_prompt import config as cfg
from smc_prompt.errors import ConfigError
from smc_prompt.outlook_state import (
    DEFAULT_TTL_HOURS_BY_HORIZON,
    MAX_NOTE_LENGTH,
    MAX_OUTLOOK_STATE_BYTES,
    OUTLOOK_STATE_SCHEMA_VERSION,
    find_symbol_state,
    inspect_outlook_state_status,
    load_outlook_state_json,
    resolve_symbol_state,
)


def _write_json(path: Path, payload: Any) -> Path:
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _valid_payload(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": OUTLOOK_STATE_SCHEMA_VERSION,
        "target": "crypto",
        "horizon": "daily",
        "outlook_at_utc": "2026-12-30T05:30:00Z",
        "expires_at_utc": "2026-12-31T17:30:00Z",
        "extra_root_field": "diabaikan",
        "symbols": {
            "BTCUSDT": {
                "prior_bias": "bullish",
                "extra_symbol_field": 123,
                "levels": [
                    {
                        "kind": "INVALIDATION",
                        "price": "49627",
                        "direction": "below",
                        "watch_mode": "close",
                        "close_timeframe": "1h",
                        "status": "untested",
                        "touch_count": 0,
                        "first_touched_at_utc": None,
                        "closed_through_at_utc": None,
                        "note": "batal bias bullish",
                        "notified": False,
                        "last_checked_at_utc": "2026-12-30T10:00:00Z",
                    },
                    {
                        "kind": "BSL",
                        "price": 51723.5,
                        "direction": "above",
                        "watch_mode": "touch",
                        "close_timeframe": None,
                        "status": "touched",
                        "touch_count": 2,
                        "first_touched_at_utc": "2026-12-30T14:20:00Z",
                        "closed_through_at_utc": None,
                        "note": None,
                        "notified": True,
                        "notified_at_utc": "2026-12-30T14:20:05Z",
                    },
                    {
                        "kind": "eq",
                        "price": "49943",
                        "direction": "below",
                        "status": "closed_through",
                        "touch_count": 3,
                        "first_touched_at_utc": "2026-12-30T16:05:00Z",
                        "closed_through_at_utc": "2026-12-30T17:00:00Z",
                        "note": None,
                    },
                ],
            }
        },
    }
    data.update(overrides)
    return data


def test_load_valid_state_ignores_extra_fields(tmp_path: Path) -> None:
    path = _write_json(tmp_path / "state.json", _valid_payload())
    now = datetime(2026, 12, 30, 18, 0, tzinfo=timezone.utc)

    state, warnings = load_outlook_state_json(path, now_utc=now, expected_horizon="daily")
    assert warnings == []
    assert state is not None
    assert state.schema_version == OUTLOOK_STATE_SCHEMA_VERSION
    assert state.target == "crypto"
    assert state.horizon == "daily"
    assert state.outlook_at_utc == datetime(2026, 12, 30, 5, 30, tzinfo=timezone.utc)
    assert state.expires_at_utc == datetime(2026, 12, 31, 17, 30, tzinfo=timezone.utc)

    btc = state.symbols["BTCUSDT"]
    assert btc.prior_bias == "bullish"
    assert len(btc.levels) == 3

    inv, bsl, eq = btc.levels
    assert inv.kind == "INVALIDATION"
    assert inv.price == Decimal("49627")
    assert inv.watch_mode == "close"
    assert inv.close_timeframe == "1h"
    assert inv.status == "untested"
    assert inv.note == "batal bias bullish"

    assert bsl.kind == "BSL"
    assert bsl.price == Decimal("51723.5")
    assert bsl.status == "touched"
    assert bsl.touch_count == 2
    assert bsl.first_touched_at_utc == datetime(2026, 12, 30, 14, 20, tzinfo=timezone.utc)

    # watch_mode default "touch" dan kind dinormalisasi ke UPPER.
    assert eq.kind == "EQ"
    assert eq.watch_mode == "touch"
    assert eq.status == "closed_through"
    assert eq.touch_count == 3
    assert eq.closed_through_at_utc == datetime(2026, 12, 30, 17, 0, tzinfo=timezone.utc)

    status, dry_warns = inspect_outlook_state_status(
        path, now_utc=now, expected_horizon="daily"
    )
    assert status == "ok"
    assert dry_warns == []


def test_missing_file_returns_none_with_warning(tmp_path: Path) -> None:
    missing = tmp_path / "belum-ada.json"
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)

    state, warnings = load_outlook_state_json(missing, now_utc=now)
    assert state is None
    assert len(warnings) == 1
    assert "tidak ditemukan" in warnings[0]

    status, dry_warns = inspect_outlook_state_status(missing, now_utc=now)
    assert status == "missing"
    assert len(dry_warns) == 1


def test_expired_state_explicit_and_fallback_ttl(tmp_path: Path) -> None:
    # 1. Explicit expires_at_utc lewat.
    p_explicit = _write_json(tmp_path / "explicit.json", _valid_payload())
    after = datetime(2026, 12, 31, 17, 30, 1, tzinfo=timezone.utc)
    state, warns = load_outlook_state_json(p_explicit, now_utc=after)
    assert state is None
    assert any("kedaluwarsa" in w for w in warns)
    status, _ = inspect_outlook_state_status(p_explicit, now_utc=after)
    assert status == "expired"

    # Boundary tepat pada expires_at_utc masih valid.
    exact = datetime(2026, 12, 31, 17, 30, 0, tzinfo=timezone.utc)
    state_ok, warns_ok = load_outlook_state_json(p_explicit, now_utc=exact)
    assert state_ok is not None
    assert warns_ok == []

    # 2. Fallback TTL daily (>36h).
    outlook_t = datetime(2026, 12, 30, 0, 0, tzinfo=timezone.utc)
    p_daily = _write_json(
        tmp_path / "daily.json",
        _valid_payload(
            horizon="daily",
            outlook_at_utc="2026-12-30T00:00:00Z",
            expires_at_utc=None,
        ),
    )
    assert DEFAULT_TTL_HOURS_BY_HORIZON["daily"] == 36
    assert load_outlook_state_json(p_daily, now_utc=outlook_t + timedelta(hours=36))[0] is not None
    st_exp, w_exp = load_outlook_state_json(
        p_daily, now_utc=outlook_t + timedelta(hours=36, seconds=1)
    )
    assert st_exp is None
    assert any("kedaluwarsa" in w for w in w_exp)

    # 3. Fallback TTL weekly (>216h / 9 hari).
    p_weekly = _write_json(
        tmp_path / "weekly.json",
        _valid_payload(
            horizon="weekly",
            outlook_at_utc="2026-12-20T00:00:00Z",
            expires_at_utc=None,
        ),
    )
    assert DEFAULT_TTL_HOURS_BY_HORIZON["weekly"] == 216
    w_start = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
    assert load_outlook_state_json(p_weekly, now_utc=w_start + timedelta(hours=216))[0] is not None
    assert (
        load_outlook_state_json(p_weekly, now_utc=w_start + timedelta(hours=216, seconds=1))[0]
        is None
    )


def test_horizon_mismatch_emits_warning_but_loads(tmp_path: Path) -> None:
    path = _write_json(tmp_path / "state.json", _valid_payload(horizon="weekly"))
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)

    state, warnings = load_outlook_state_json(path, now_utc=now, expected_horizon="daily")
    assert state is not None
    assert len(warnings) == 1
    assert "weekly" in warnings[0] and "daily" in warnings[0]


@pytest.mark.parametrize(
    ("mutator", "match"),
    [
        (lambda d: d.update({"schema_version": "smc_outlook_state.v9"}), "schema_version"),
        (lambda d: d.update({"horizon": "monthly"}), "horizon"),
        (lambda d: d.update({"outlook_at_utc": "2026-12-30T05:30:00"}), "timezone"),
        (lambda d: d.update({"outlook_at_utc": True}), "timestamp"),
        (lambda d: d["symbols"]["BTCUSDT"].update({"prior_bias": "sideways"}), "prior_bias"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"kind": "UNKNOWN"}), "kind"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"direction": "left"}), "direction"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"watch_mode": "wick"}), "watch_mode"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"status": "broken"}), "status"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"price": 0}), "price"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"price": -100}), "price"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"price": True}), "boolean"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"price": "49,627"}), "price"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"price": "NaN"}), "price"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"price": "Infinity"}), "price"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"touch_count": -1}), "touch_count"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"touch_count": True}), "boolean"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"touch_count": 1.5}), "touch_count"),
        (lambda d: d["symbols"]["BTCUSDT"]["levels"][0].update({"close_timeframe": 60}), "close_timeframe"),
        (lambda d: d.update({"symbols": []}), "symbols"),
        (lambda d: d.update({"symbols": False}), "symbols"),
        (lambda d: d["symbols"]["BTCUSDT"].update({"levels": {}}), "levels"),
        (lambda d: d["symbols"]["BTCUSDT"].update({"levels": False}), "levels"),
    ],
)
def test_validation_errors_raise_config_error(
    tmp_path: Path, mutator: Any, match: str
) -> None:
    payload = _valid_payload()
    mutator(payload)
    path = _write_json(tmp_path / "bad.json", payload)
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)

    with pytest.raises(ConfigError, match=match):
        load_outlook_state_json(path, now_utc=now)


def test_corrupt_json_oversized_and_directory_raise_config_error(tmp_path: Path) -> None:
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{bukan json valid", encoding="utf-8")
    with pytest.raises(ConfigError, match="Format JSON tidak valid"):
        load_outlook_state_json(corrupt, now_utc=now)

    non_obj = tmp_path / "list.json"
    non_obj.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ConfigError, match="objek JSON"):
        load_outlook_state_json(non_obj, now_utc=now)

    oversized = tmp_path / "huge.json"
    oversized.write_text(" " * (MAX_OUTLOOK_STATE_BYTES + 1), encoding="utf-8")
    with pytest.raises(ConfigError, match="melebihi batas"):
        load_outlook_state_json(oversized, now_utc=now)

    with pytest.raises(ConfigError, match="bukan file"):
        load_outlook_state_json(tmp_path, now_utc=now)


def test_symbol_normalization_and_partial_match(tmp_path: Path) -> None:
    payload = _valid_payload(
        symbols={
            "BTC": {
                "prior_bias": "bullish",
                "levels": [
                    {
                        "kind": "BSL",
                        "price": "51000",
                        "direction": "above",
                        "status": "untested",
                    }
                ],
            },
            "ETHUSDT.P": {
                "prior_bias": "bearish",
                "levels": [
                    {
                        "kind": "SSL",
                        "price": "2900",
                        "direction": "below",
                        "status": "untested",
                    }
                ],
            },
            "SOL/USDT": {
                "prior_bias": "neutral",
                "levels": [
                    {
                        "kind": "EQ",
                        "price": "180",
                        "direction": "below",
                        "status": "untested",
                    }
                ],
            },
        }
    )
    path = _write_json(tmp_path / "state.json", payload)
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    state, warns = load_outlook_state_json(path, now_utc=now)
    assert state is not None
    assert warns == []

    assert find_symbol_state(state, "BTCUSDT") is not None
    assert find_symbol_state(state, "BTCUSDT").prior_bias == "bullish"  # type: ignore[union-attr]
    assert find_symbol_state(state, "ETHUSDT") is not None
    assert find_symbol_state(state, "ETHUSDT").prior_bias == "bearish"  # type: ignore[union-attr]
    assert find_symbol_state(state, "SOLUSDT") is not None
    assert find_symbol_state(state, "SOLUSDT").prior_bias == "neutral"  # type: ignore[union-attr]
    assert find_symbol_state(state, "XRPUSDT") is None


def test_price_sanity_check_skips_thousand_separator_bug(tmp_path: Path) -> None:
    payload = _valid_payload(
        symbols={
            "BTCUSDT": {
                "prior_bias": "bullish",
                "levels": [
                    {
                        "kind": "INVALIDATION",
                        "price": "49.627",
                        "direction": "below",
                        "watch_mode": "close",
                        "close_timeframe": "1h",
                        "status": "untested",
                    },
                    {
                        "kind": "BSL",
                        "price": "51723",
                        "direction": "above",
                        "status": "touched",
                        "touch_count": 2,
                        "first_touched_at_utc": "2026-12-30T14:20:00Z",
                    },
                ],
            }
        }
    )
    path = _write_json(tmp_path / "sanity.json", payload)
    now = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)
    state, _ = load_outlook_state_json(path, now_utc=now)
    assert state is not None

    block, warnings = resolve_symbol_state(
        state,
        "BTCUSDT",
        current_price=Decimal("50894"),
        price_format=cfg.PriceFormat(2),
    )
    assert len(warnings) == 1
    assert ">50%" in warnings[0]
    assert "49.627" in warnings[0]
    assert "pemisah ribuan" in warnings[0]
    assert "INVALIDATION" not in block
    assert "BSL 51723.00 (above, touch): touched @ 14:20Z (2x)" in block


def test_note_sanitization_truncation_and_max_levels_cap(tmp_path: Path) -> None:
    long_note = "baris satu\nbaris   dua\t" + ("x" * 80)
    levels = [
        {
            "kind": "OTHER",
            "price": str(50000 + i * 10),
            "direction": "above",
            "status": "untested",
            "note": long_note if i == 0 else None,
        }
        for i in range(12)
    ]
    payload = _valid_payload(symbols={"BTCUSDT": {"prior_bias": None, "levels": levels}})
    path = _write_json(tmp_path / "cap.json", payload)
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)

    state, warnings = load_outlook_state_json(path, now_utc=now)
    assert state is not None
    assert len(warnings) == 1
    assert "10" in warnings[0]

    btc = state.symbols["BTCUSDT"]
    assert len(btc.levels) == 10
    assert btc.levels[0].note is not None
    assert len(btc.levels[0].note) == MAX_NOTE_LENGTH
    assert "\n" not in btc.levels[0].note
    assert "\t" not in btc.levels[0].note
    assert "  " not in btc.levels[0].note


def test_format_same_day_and_cross_day_timestamps(tmp_path: Path) -> None:
    payload = _valid_payload(
        outlook_at_utc="2026-12-30T05:30:00Z",
        symbols={
            "BTCUSDT": {
                "prior_bias": "bullish",
                "levels": [
                    {
                        "kind": "INVALIDATION",
                        "price": "49627",
                        "direction": "below",
                        "watch_mode": "close",
                        "close_timeframe": "1h",
                        "status": "untested",
                        "note": "batal bias bullish",
                    },
                    {
                        "kind": "BSL",
                        "price": "51723",
                        "direction": "above",
                        "watch_mode": "touch",
                        "status": "touched",
                        "touch_count": 2,
                        "first_touched_at_utc": "2026-12-30T14:20:00Z",
                    },
                    {
                        "kind": "EQ",
                        "price": "49943",
                        "direction": "below",
                        "watch_mode": "touch",
                        "status": "closed_through",
                        "touch_count": 3,
                        "first_touched_at_utc": "2026-12-30T16:05:00Z",
                        "closed_through_at_utc": "2026-12-31T01:15:00Z",
                    },
                ],
            }
        },
    )
    path = _write_json(tmp_path / "fmt.json", payload)
    now = datetime(2026, 12, 31, 2, 0, tzinfo=timezone.utc)
    state, _ = load_outlook_state_json(path, now_utc=now)
    assert state is not None

    block, warnings = resolve_symbol_state(
        state,
        "BTCUSDT",
        current_price=Decimal("50500"),
        price_format=cfg.PriceFormat(0),
    )
    assert warnings == []
    expected = "\n".join(
        [
            "- Prior Outlook (2026-12-30 05:30Z, bias: bullish):",
            "  - INVALIDATION 49627 (below, close 1h): untested [batal bias bullish]",
            "  - BSL 51723 (above, touch): touched @ 14:20Z (2x)",
            "  - EQ 49943 (below, touch): touched @ 16:05Z (3x), closed_through @ 12-31 01:15Z",
        ]
    )
    assert block == expected
