"""Jembatan data JSON dua arah antara ``QuarterlyTheory.pine`` dan ``smc-prompt-cli``.

Menyediakan serialisasi, deserialisasi tervalidasi, dan penggabungan (backfill +
audit paritas siklus) untuk state Quarterly Theory berskema ``smc_qt_state.v1``
secara deterministik dan bebas jaringan (offline-safe).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

from . import config as cfg
from .errors import ConfigError
from .quarterly_theory import (
    AsiaQ1Range,
    QuarterlyPriceContext,
    TrueOpenLevel,
    classify_asia_q1_barometer,
)

SCHEMA_VERSION = "smc_qt_state.v1"
MAX_BRIDGE_FILE_BYTES = 262_144  # 256 KB batas aman file JSON bridge

_CORE_OPEN_DEFS: tuple[tuple[str, str], ...] = (
    ("TWO", "Sen 18:00"),
    ("TDO", "00:00"),
    ("TLO", "01:30"),
    ("TNYO", "07:30"),
)
_EXTENDED_OPEN_DEFS: tuple[tuple[str, str], ...] = (
    ("TAO", "19:30"),
    ("NY0830", "08:30"),
    ("NY0930", "09:30"),
    ("TPMO", "13:30"),
    ("TMO", "TMO"),
    ("TYO", "TYO"),
)
_CYCLE_KEYS: tuple[str, ...] = (
    "yearly",
    "quarterly",
    "monthly",
    "weekly",
    "daily",
    "cycle_90m",
    "micro",
)


@dataclass(frozen=True)
class QtBridgeState:
    """Representasi tervalidasi dari payload JSON ``smc_qt_state.v1``."""

    source: str
    symbol: str
    timeframe: str
    generated_at_utc: str
    ny_tz_mode: str
    cycles: dict[str, str]
    in_macro: bool
    true_opens: dict[str, Decimal | None]
    asia_q1_high: Decimal | None = None
    asia_q1_low: Decimal | None = None
    london_q2_high: Decimal | None = None
    london_q2_low: Decimal | None = None
    ny_am_q3_high: Decimal | None = None
    ny_am_q3_low: Decimal | None = None


def _parse_optional_decimal(value: Any, *, field_name: str) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ConfigError(f"Field '{field_name}' pada QT JSON tidak valid (boolean).")
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ConfigError(
            f"Field '{field_name}' pada QT JSON harus angka valid, ditemukan '{value}'."
        ) from exc
    if not dec.is_finite():
        raise ConfigError(f"Field '{field_name}' pada QT JSON bernilai non-finite.")
    return dec


def _decimal_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    norm = value.normalize()
    text = format(norm, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _normalize_cycle_token(value: str | None) -> str:
    raw = (value or "").strip().upper()
    if not raw:
        return ""
    for prefix in ("Q1", "Q2", "Q3", "Q4"):
        if raw.startswith(prefix):
            return prefix
    if "NON-Q" in raw or "JUMAT" in raw or raw.startswith("FRI"):
        return "NON-Q"
    return raw


def _extract_range_pair(
    raw_pair: Any, *, section_name: str
) -> tuple[Decimal | None, Decimal | None]:
    if raw_pair is None:
        return None, None
    if not isinstance(raw_pair, Mapping):
        raise ConfigError(
            f"Section '{section_name}' pada QT JSON harus berupa objek JSON."
        )
    hi = _parse_optional_decimal(raw_pair.get("high"), field_name=f"{section_name}.high")
    lo = _parse_optional_decimal(raw_pair.get("low"), field_name=f"{section_name}.low")
    if (hi is None) != (lo is None):
        return None, None
    if hi is not None and lo is not None and hi < lo:
        raise ConfigError(
            f"Section '{section_name}' pada QT JSON memiliki high ({hi}) < low ({lo})."
        )
    return hi, lo


def serialize_qt_state(
    ctx: QuarterlyPriceContext,
    *,
    symbol: str,
    timeframe: str,
    source: str = "smc-prompt-cli",
) -> dict[str, Any]:
    """Serialisasi :class:`QuarterlyPriceContext` menjadi dict berskema ``smc_qt_state.v1``."""

    snap = ctx.snapshot
    opens_map: dict[str, str | None] = {}
    all_open_defs = _CORE_OPEN_DEFS + _EXTENDED_OPEN_DEFS
    for code, _ in all_open_defs:
        opens_map[code] = None
    for lvl in (*ctx.true_opens, *ctx.extended_true_opens):
        opens_map[lvl.code] = _decimal_str(lvl.price)

    def _ser_range(rng: AsiaQ1Range | None) -> dict[str, str | None]:
        if rng is None:
            return {"high": None, "low": None}
        return {"high": _decimal_str(rng.high), "low": _decimal_str(rng.low)}

    return {
        "schema_version": SCHEMA_VERSION,
        "source": source,
        "symbol": symbol,
        "timeframe": timeframe,
        "generated_at_utc": cfg.fmt_generated_at(snap.moment_utc),
        "ny_tz_mode": snap.ny_tz_abbr,
        "cycles": {
            "yearly": snap.yearly_quarter,
            "quarterly": snap.quarterly_quarter,
            "monthly": snap.monthly_quarter,
            "weekly": snap.weekly_quarter,
            "daily": snap.daily_quarter,
            "cycle_90m": snap.cycle_90m_quarter,
            "micro": snap.micro_quarter,
        },
        "in_macro": snap.macro_window is not None,
        "true_opens": opens_map,
        "asia_q1_range": _ser_range(ctx.asia_q1),
        "session_ranges": {
            "london_q2": _ser_range(ctx.london_q2),
            "ny_am_q3": _ser_range(ctx.ny_am_q3),
        },
    }


def write_qt_state_json(
    path: str | Path,
    ctx: QuarterlyPriceContext,
    *,
    symbol: str,
    timeframe: str,
    source: str = "smc-prompt-cli",
) -> Path:
    """Tulis file JSON ``smc_qt_state.v1`` secara atomik ke disk."""

    target = Path(path).expanduser()
    payload = serialize_qt_state(ctx, symbol=symbol, timeframe=timeframe, source=source)
    encoded = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        tmp_path.write_text(encoded, encoding="utf-8")
        os.replace(tmp_path, target)
    except OSError as exc:
        raise ConfigError(f"Gagal menulis file QT JSON ke '{target}': {exc}") from exc
    return target


def load_qt_state_json(
    path: str | Path,
    *,
    expected_symbol: str | None = None,
) -> tuple[QtBridgeState, list[str]]:
    """Muat dan validasi file JSON ``smc_qt_state.v1`` hasil ekspor Pine atau CLI."""

    target = Path(path).expanduser()
    if not target.is_file():
        raise ConfigError(f"File QT JSON tidak ditemukan: '{target}'.")

    try:
        size = target.stat().st_size
        if size > MAX_BRIDGE_FILE_BYTES:
            raise ConfigError(
                f"Ukuran file QT JSON '{target}' melebihi batas {MAX_BRIDGE_FILE_BYTES} byte."
            )
        raw_text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Gagal membaca file QT JSON '{target}': {exc}") from exc

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Format JSON tidak valid pada '{target}': {exc}") from exc

    if not isinstance(data, Mapping):
        raise ConfigError(f"Payload QT JSON pada '{target}' harus berupa objek JSON.")

    version = str(data.get("schema_version") or "").strip()
    if version != SCHEMA_VERSION:
        raise ConfigError(
            f"schema_version QT JSON tidak didukung ('{version}'). Wajib '{SCHEMA_VERSION}'."
        )

    warnings: list[str] = []
    bridge_symbol = str(data.get("symbol") or "").strip()
    if expected_symbol and bridge_symbol:
        norm_expected = "".join(ch for ch in expected_symbol.upper() if ch.isalnum())
        norm_bridge = "".join(ch for ch in bridge_symbol.upper() if ch.isalnum())
        if norm_expected and norm_bridge and norm_expected not in norm_bridge and norm_bridge not in norm_expected:
            warnings.append(
                f"[QT Bridge] Simbol JSON '{bridge_symbol}' berbeda dengan simbol CLI '{expected_symbol}'."
            )

    raw_cycles = data.get("cycles") or {}
    if not isinstance(raw_cycles, Mapping):
        raise ConfigError("Field 'cycles' pada QT JSON harus berupa objek JSON.")
    cycles: dict[str, str] = {
        k: str(raw_cycles.get(k) or "").strip() for k in _CYCLE_KEYS if raw_cycles.get(k) is not None
    }

    raw_opens = data.get("true_opens") or {}
    if not isinstance(raw_opens, Mapping):
        raise ConfigError("Field 'true_opens' pada QT JSON harus berupa objek JSON.")
    true_opens: dict[str, Decimal | None] = {}
    for code, _ in _CORE_OPEN_DEFS + _EXTENDED_OPEN_DEFS:
        if code in raw_opens:
            true_opens[code] = _parse_optional_decimal(
                raw_opens[code], field_name=f"true_opens.{code}"
            )

    asia_hi, asia_lo = _extract_range_pair(
        data.get("asia_q1_range"), section_name="asia_q1_range"
    )
    raw_sess = data.get("session_ranges") or {}
    if not isinstance(raw_sess, Mapping):
        raise ConfigError("Field 'session_ranges' pada QT JSON harus berupa objek JSON.")
    lon_hi, lon_lo = _extract_range_pair(
        raw_sess.get("london_q2"), section_name="session_ranges.london_q2"
    )
    nyam_hi, nyam_lo = _extract_range_pair(
        raw_sess.get("ny_am_q3"), section_name="session_ranges.ny_am_q3"
    )

    state = QtBridgeState(
        source=str(data.get("source") or "QuarterlyTheory.pine").strip(),
        symbol=bridge_symbol,
        timeframe=str(data.get("timeframe") or "").strip(),
        generated_at_utc=str(data.get("generated_at_utc") or "").strip(),
        ny_tz_mode=str(data.get("ny_tz_mode") or "").strip(),
        cycles=cycles,
        in_macro=bool(data.get("in_macro", False)),
        true_opens=true_opens,
        asia_q1_high=asia_hi,
        asia_q1_low=asia_lo,
        london_q2_high=lon_hi,
        london_q2_low=lon_lo,
        ny_am_q3_high=nyam_hi,
        ny_am_q3_low=nyam_lo,
    )
    return state, warnings


def _build_bridge_true_open(
    code: str,
    label: str,
    price: Decimal,
    current_price: Decimal,
) -> TrueOpenLevel:
    if current_price > price:
        relation = "DI ATAS"
    elif current_price < price:
        relation = "DI BAWAH"
    else:
        relation = "DI LEVEL"
    dist_pct = (
        ((current_price - price) / price) * Decimal("100")
        if price > 0
        else Decimal("0")
    )
    return TrueOpenLevel(
        code=code,
        label=label,
        price=price,
        status="open",
        relation=relation,
        distance_pct=dist_pct,
        cross_note="QT-Bridge",
    )


def _build_bridge_range(
    high: Decimal,
    low: Decimal,
    *,
    htf_atr: Decimal | None = None,
) -> AsiaQ1Range:
    mid = (high + low) / Decimal("2")
    width = high - low
    atr_ratio, barometer = classify_asia_q1_barometer(width, htf_atr)
    return AsiaQ1Range(
        high=high,
        low=low,
        mid=mid,
        width=width,
        barometer=barometer,
        atr_ratio=atr_ratio,
        high_status="untested(QT-Bridge)",
        low_status="untested(QT-Bridge)",
    )


def merge_qt_context_with_bridge(
    ctx: QuarterlyPriceContext,
    bridge: QtBridgeState,
    *,
    current_price: Decimal,
    htf_atr: Decimal | None = None,
) -> tuple[QuarterlyPriceContext, list[str]]:
    """Gabungkan ``QuarterlyPriceContext`` CLI dengan state bridge Pine (backfill level kosong + audit paritas)."""

    backfilled: list[str] = []
    warnings: list[str] = []

    new_core: list[TrueOpenLevel] = []
    for lvl in ctx.true_opens:
        bridge_price = bridge.true_opens.get(lvl.code)
        if lvl.price is None and bridge_price is not None:
            new_core.append(
                _build_bridge_true_open(lvl.code, lvl.label, bridge_price, current_price)
            )
            backfilled.append(lvl.code)
        else:
            new_core.append(lvl)

    ext_by_code = {lvl.code: lvl for lvl in ctx.extended_true_opens}
    new_ext: list[TrueOpenLevel] = list(ctx.extended_true_opens)
    for code, default_label in _EXTENDED_OPEN_DEFS:
        bridge_price = bridge.true_opens.get(code)
        if bridge_price is None:
            continue
        existing = ext_by_code.get(code)
        if existing is None or existing.price is None:
            built = _build_bridge_true_open(code, default_label, bridge_price, current_price)
            if existing is None:
                new_ext.append(built)
            else:
                new_ext = [built if item.code == code else item for item in new_ext]
            backfilled.append(code)

    asia_q1 = ctx.asia_q1
    if asia_q1 is None and bridge.asia_q1_high is not None and bridge.asia_q1_low is not None:
        asia_q1 = _build_bridge_range(
            bridge.asia_q1_high, bridge.asia_q1_low, htf_atr=htf_atr
        )
        backfilled.append("AsiaQ1")

    london_q2 = ctx.london_q2
    if london_q2 is None and bridge.london_q2_high is not None and bridge.london_q2_low is not None:
        london_q2 = _build_bridge_range(bridge.london_q2_high, bridge.london_q2_low)
        backfilled.append("LondonQ2")

    ny_am_q3 = ctx.ny_am_q3
    if ny_am_q3 is None and bridge.ny_am_q3_high is not None and bridge.ny_am_q3_low is not None:
        ny_am_q3 = _build_bridge_range(bridge.ny_am_q3_high, bridge.ny_am_q3_low)
        backfilled.append("NY_AM_Q3")

    snap = ctx.snapshot
    py_cycles = {
        "yearly": snap.yearly_quarter,
        "quarterly": snap.quarterly_quarter,
        "monthly": snap.monthly_quarter,
        "weekly": snap.weekly_quarter,
        "daily": snap.daily_quarter,
        "cycle_90m": snap.cycle_90m_quarter,
        "micro": snap.micro_quarter,
    }
    cycle_diffs: list[str] = []
    for k in _CYCLE_KEYS:
        b_raw = bridge.cycles.get(k)
        if not b_raw:
            continue
        b_tok = _normalize_cycle_token(b_raw)
        p_tok = _normalize_cycle_token(py_cycles[k])
        if b_tok and p_tok and b_tok != p_tok:
            cycle_diffs.append(f"{k}: Pine={b_tok} vs CLI={p_tok}")

    if cycle_diffs:
        diff_msg = ", ".join(cycle_diffs)
        warnings.append(f"[QT Bridge] Perbedaan siklus terdeteksi ({diff_msg}).")

    notes: list[str] = [f"Source: {bridge.source}"]
    if backfilled:
        notes.append(f"Backfill: {', '.join(backfilled)}")
    notes.append("Cycles Parity: OK" if not cycle_diffs else f"Cycles Diff: {'; '.join(cycle_diffs)}")

    merged = replace(
        ctx,
        true_opens=tuple(new_core),
        extended_true_opens=tuple(new_ext),
        asia_q1=asia_q1,
        london_q2=london_q2,
        ny_am_q3=ny_am_q3,
        bridge_notes=(*ctx.bridge_notes, "; ".join(notes)),
    )
    return merged, warnings
