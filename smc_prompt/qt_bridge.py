"""Jembatan data JSON dua arah antara ``QuarterlyTheory.pine`` dan ``smc-prompt-cli``.

Menyediakan serialisasi, deserialisasi tervalidasi, dan penggabungan (backfill +
audit paritas siklus & level) untuk state Quarterly Theory berskema
``smc_qt_state.v1`` secara deterministik dan bebas jaringan (offline-safe).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import config as cfg
from .errors import ConfigError
from .quarterly_theory import (
    AsiaQ1Range,
    QuarterlyPriceContext,
    QuarterlySnapshot,
    TrueOpenLevel,
    classify_asia_q1_barometer,
    format_qt_context_block,
)

SCHEMA_VERSION = "smc_qt_state.v1"
MAX_BRIDGE_FILE_BYTES = 262_144  # 256 KB batas aman file JSON bridge

#: Toleransi relatif (0.05%) sebelum selisih level Pine vs CLI dilaporkan sebagai perbedaan.
LEVEL_PARITY_TOLERANCE = Decimal("0.0005")

#: Definisi (kode, label) True Open inti & tambahan; satu-satunya sumber kebenaran sisi Python.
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
_ALL_OPEN_DEFS = _CORE_OPEN_DEFS + _EXTENDED_OPEN_DEFS
_CYCLE_KEYS: tuple[str, ...] = (
    "yearly",
    "quarterly",
    "monthly",
    "weekly",
    "daily",
    "cycle_90m",
    "micro",
)
#: Token siklus yang berarti "di luar kuartal" (Jumat / akhir pekan / Q0 dari Pine).
_NON_QUARTER_TOKENS: tuple[str, ...] = ("NON-Q", "JUMAT", "FRI", "AKHIR PEKAN", "WEEKEND", "Q0")


@dataclass(frozen=True)
class BridgeRange:
    """Pasangan High/Low dan status sweep opsional satu range sesi dari payload bridge."""

    high: Decimal
    low: Decimal
    high_status: str | None = None
    low_status: str | None = None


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
    asia_q1: BridgeRange | None = None
    london_q2: BridgeRange | None = None
    ny_am_q3: BridgeRange | None = None


def _parse_optional_decimal(value: Any, *, field_name: str) -> Decimal | None:
    """Parse angka opsional menjadi ``Decimal`` finite; tolak boolean, string non-angka, NaN/Infinity."""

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
    """Format ``Decimal`` tanpa notasi ilmiah dan tanpa nol buntut; ``None`` tetap ``None``."""

    if value is None:
        return None
    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def normalize_cycle_token(value: str | None) -> str:
    """Normalkan label siklus ("Q2 (Selasa)", "Jumat (Non-Q)", "Q0") menjadi ``Q1..Q4`` atau ``NON-Q``."""

    raw = (value or "").strip().upper()
    if not raw:
        return ""
    if any(raw.startswith(tok) or tok in raw for tok in _NON_QUARTER_TOKENS):
        return "NON-Q"
    for prefix in ("Q1", "Q2", "Q3", "Q4"):
        if raw.startswith(prefix):
            return prefix
    return raw


def _normalize_symbol(symbol: str) -> str:
    """Normalkan simbol (hapus pemisah, huruf besar) untuk perbandingan longgar."""

    return "".join(ch for ch in symbol.upper() if ch.isalnum())


def _cycles_from_snapshot(snap: QuarterlySnapshot) -> dict[str, str]:
    """Petakan ``QuarterlySnapshot`` ke dict 7 siklus berkunci ``_CYCLE_KEYS``."""

    return {
        "yearly": snap.yearly_quarter,
        "quarterly": snap.quarterly_quarter,
        "monthly": snap.monthly_quarter,
        "weekly": snap.weekly_quarter,
        "daily": snap.daily_quarter,
        "cycle_90m": snap.cycle_90m_quarter,
        "micro": snap.micro_quarter,
    }


def _parse_optional_status(value: Any, *, field_name: str) -> str | None:
    """Parse status sweep opsional menjadi string bersih; ``None`` atau kosong dikembalikan ``None``."""

    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ConfigError(
            f"Field '{field_name}' pada QT JSON harus berupa string status valid."
        )
    cleaned = value.strip()
    return cleaned or None


def _extract_range_pair(
    raw_pair: Any,
    *,
    section_name: str,
    warnings: list[str],
) -> BridgeRange | None:
    """Parse objek ``{"high","low","high_status"?,"low_status"?}``; salah satu angka kosong => abaikan."""

    if raw_pair is None:
        return None
    if not isinstance(raw_pair, Mapping):
        raise ConfigError(
            f"Section '{section_name}' pada QT JSON harus berupa objek JSON."
        )
    hi = _parse_optional_decimal(raw_pair.get("high"), field_name=f"{section_name}.high")
    lo = _parse_optional_decimal(raw_pair.get("low"), field_name=f"{section_name}.low")
    if hi is None and lo is None:
        return None
    if hi is None or lo is None:
        warnings.append(
            f"[QT Bridge] Section '{section_name}' diabaikan karena hanya salah satu dari high/low yang terisi."
        )
        return None
    if hi < lo:
        raise ConfigError(
            f"Section '{section_name}' pada QT JSON memiliki high ({hi}) < low ({lo})."
        )
    high_status = _parse_optional_status(
        raw_pair.get("high_status"), field_name=f"{section_name}.high_status"
    )
    low_status = _parse_optional_status(
        raw_pair.get("low_status"), field_name=f"{section_name}.low_status"
    )
    return BridgeRange(high=hi, low=lo, high_status=high_status, low_status=low_status)


def _serialize_range(rng: AsiaQ1Range | None) -> dict[str, str | None]:
    """Serialisasi range sesi ke ``{"high","low"}`` (+ status sweep bila ``rng`` tersedia)."""

    if rng is None:
        return {"high": None, "low": None}
    return {
        "high": _decimal_str(rng.high),
        "low": _decimal_str(rng.low),
        "high_status": rng.high_status,
        "low_status": rng.low_status,
    }


def serialize_qt_state(
    ctx: QuarterlyPriceContext,
    *,
    symbol: str,
    timeframe: str,
    source: str = "smc-prompt-cli",
) -> dict[str, Any]:
    """Serialisasi :class:`QuarterlyPriceContext` menjadi dict berskema ``smc_qt_state.v1``."""

    snap = ctx.snapshot
    opens_map: dict[str, str | None] = {code: None for code, _ in _ALL_OPEN_DEFS}
    for lvl in (*ctx.true_opens, *ctx.extended_true_opens):
        opens_map[lvl.code] = _decimal_str(lvl.price)

    return {
        "schema_version": SCHEMA_VERSION,
        "source": source,
        "symbol": symbol,
        "timeframe": timeframe,
        "generated_at_utc": cfg.fmt_generated_at(snap.moment_utc),
        "ny_tz_mode": snap.ny_tz_abbr,
        "cycles": _cycles_from_snapshot(snap),
        "in_macro": snap.macro_window is not None,
        "true_opens": opens_map,
        "asia_q1_range": _serialize_range(ctx.asia_q1),
        "session_ranges": {
            "london_q2": _serialize_range(ctx.london_q2),
            "ny_am_q3": _serialize_range(ctx.ny_am_q3),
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
        raw_text = target.read_text(encoding="utf-8") if size <= MAX_BRIDGE_FILE_BYTES else ""
    except OSError as exc:
        raise ConfigError(f"Gagal membaca file QT JSON '{target}': {exc}") from exc
    if size > MAX_BRIDGE_FILE_BYTES:
        raise ConfigError(
            f"Ukuran file QT JSON '{target}' melebihi batas {MAX_BRIDGE_FILE_BYTES} byte."
        )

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
        norm_expected = _normalize_symbol(expected_symbol)
        norm_bridge = _normalize_symbol(bridge_symbol)
        if (
            norm_expected
            and norm_bridge
            and norm_expected not in norm_bridge
            and norm_bridge not in norm_expected
        ):
            warnings.append(
                f"[QT Bridge] Simbol JSON '{bridge_symbol}' berbeda dengan simbol CLI '{expected_symbol}'."
            )

    raw_cycles = data.get("cycles") or {}
    if not isinstance(raw_cycles, Mapping):
        raise ConfigError("Field 'cycles' pada QT JSON harus berupa objek JSON.")
    cycles = {
        key: str(raw_cycles[key]).strip()
        for key in _CYCLE_KEYS
        if raw_cycles.get(key) is not None
    }

    raw_opens = data.get("true_opens") or {}
    if not isinstance(raw_opens, Mapping):
        raise ConfigError("Field 'true_opens' pada QT JSON harus berupa objek JSON.")
    true_opens: dict[str, Decimal | None] = {
        code: _parse_optional_decimal(raw_opens[code], field_name=f"true_opens.{code}")
        for code, _ in _ALL_OPEN_DEFS
        if code in raw_opens
    }

    raw_sess = data.get("session_ranges") or {}
    if not isinstance(raw_sess, Mapping):
        raise ConfigError("Field 'session_ranges' pada QT JSON harus berupa objek JSON.")

    state = QtBridgeState(
        source=str(data.get("source") or "QuarterlyTheory.pine").strip(),
        symbol=bridge_symbol,
        timeframe=str(data.get("timeframe") or "").strip(),
        generated_at_utc=str(data.get("generated_at_utc") or "").strip(),
        ny_tz_mode=str(data.get("ny_tz_mode") or "").strip(),
        cycles=cycles,
        in_macro=bool(data.get("in_macro", False)),
        true_opens=true_opens,
        asia_q1=_extract_range_pair(
            data.get("asia_q1_range"), section_name="asia_q1_range", warnings=warnings
        ),
        london_q2=_extract_range_pair(
            raw_sess.get("london_q2"),
            section_name="session_ranges.london_q2",
            warnings=warnings,
        ),
        ny_am_q3=_extract_range_pair(
            raw_sess.get("ny_am_q3"),
            section_name="session_ranges.ny_am_q3",
            warnings=warnings,
        ),
    )
    return state, warnings


def _build_bridge_true_open(
    code: str,
    label: str,
    price: Decimal,
    current_price: Decimal,
) -> TrueOpenLevel:
    """Bangun ``TrueOpenLevel`` dari harga bridge dengan relasi & jarak terhadap harga terkini."""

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
    rng: BridgeRange,
    *,
    htf_atr: Decimal | None = None,
) -> AsiaQ1Range:
    """Bangun ``AsiaQ1Range`` dari range bridge; pakai status sweep bila tersedia."""

    width = rng.high - rng.low
    atr_ratio, barometer = classify_asia_q1_barometer(width, htf_atr)
    high_st = f"{rng.high_status}(QT-Bridge)" if rng.high_status else "untested(QT-Bridge)"
    low_st = f"{rng.low_status}(QT-Bridge)" if rng.low_status else "untested(QT-Bridge)"
    is_forming = rng.high_status == "forming" and rng.low_status == "forming"
    return AsiaQ1Range(
        high=rng.high,
        low=rng.low,
        mid=(rng.high + rng.low) / Decimal("2"),
        width=width,
        barometer=barometer,
        atr_ratio=atr_ratio,
        high_status=high_st,
        low_status=low_st,
        is_forming=is_forming,
    )


def _level_differs(a: Decimal, b: Decimal) -> bool:
    """True bila selisih relatif ``a`` vs ``b`` melebihi ``LEVEL_PARITY_TOLERANCE``."""

    base = max(abs(a), abs(b))
    if base == 0:
        return False
    return abs(a - b) / base > LEVEL_PARITY_TOLERANCE


def _collect_parity_diffs(
    ctx: QuarterlyPriceContext,
    bridge: QtBridgeState,
) -> list[str]:
    """Kumpulkan selisih siklus dan level (True Open, Asia Q1, London Q2, NY AM Q3) Pine vs CLI."""

    diffs: list[str] = []
    py_cycles = _cycles_from_snapshot(ctx.snapshot)
    for key in _CYCLE_KEYS:
        b_raw = bridge.cycles.get(key)
        if not b_raw:
            continue
        b_tok = normalize_cycle_token(b_raw)
        p_tok = normalize_cycle_token(py_cycles[key])
        if b_tok and p_tok and b_tok != p_tok:
            diffs.append(f"{key}: Pine={b_tok} vs CLI={p_tok}")

    for lvl in (*ctx.true_opens, *ctx.extended_true_opens):
        b_price = bridge.true_opens.get(lvl.code)
        if (
            lvl.price is not None
            and b_price is not None
            and lvl.cross_note != "QT-Bridge"
            and _level_differs(lvl.price, b_price)
        ):
            diffs.append(f"{lvl.code}: Pine={_decimal_str(b_price)} vs CLI={_decimal_str(lvl.price)}")

    range_pairs = (
        ("AsiaQ1", ctx.asia_q1, bridge.asia_q1),
        ("LondonQ2", ctx.london_q2, bridge.london_q2),
        ("NY_AM_Q3", ctx.ny_am_q3, bridge.ny_am_q3),
    )
    for name, cli_rng, pine_rng in range_pairs:
        if cli_rng is None or pine_rng is None:
            continue
        if _level_differs(cli_rng.high, pine_rng.high):
            diffs.append(
                f"{name}.high: Pine={_decimal_str(pine_rng.high)} vs CLI={_decimal_str(cli_rng.high)}"
            )
        if _level_differs(cli_rng.low, pine_rng.low):
            diffs.append(
                f"{name}.low: Pine={_decimal_str(pine_rng.low)} vs CLI={_decimal_str(cli_rng.low)}"
            )
    return diffs


def merge_qt_context_with_bridge(
    ctx: QuarterlyPriceContext,
    bridge: QtBridgeState,
    *,
    current_price: Decimal,
    htf_atr: Decimal | None = None,
    price_format: cfg.PriceFormat | None = None,
) -> tuple[QuarterlyPriceContext, list[str]]:
    """Gabungkan ``QuarterlyPriceContext`` CLI dengan state bridge Pine (backfill level kosong + audit paritas).

    ``price_format`` diterima agar signature konsisten dengan fungsi format lain;
    pemformatan akhir tetap dilakukan oleh ``format_qt_context_block``.
    """

    del price_format  # pemformatan harga dilakukan di format_qt_context_block
    backfilled: list[str] = []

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

    new_ext: list[TrueOpenLevel] = list(ctx.extended_true_opens)
    ext_index = {lvl.code: i for i, lvl in enumerate(new_ext)}
    for code, default_label in _EXTENDED_OPEN_DEFS:
        bridge_price = bridge.true_opens.get(code)
        if bridge_price is None:
            continue
        pos = ext_index.get(code)
        if pos is not None and new_ext[pos].price is not None:
            continue
        built = _build_bridge_true_open(code, default_label, bridge_price, current_price)
        if pos is None:
            new_ext.append(built)
        else:
            new_ext[pos] = built
        backfilled.append(code)

    asia_q1 = ctx.asia_q1
    if asia_q1 is None and bridge.asia_q1 is not None:
        asia_q1 = _build_bridge_range(bridge.asia_q1, htf_atr=htf_atr)
        backfilled.append("AsiaQ1")

    london_q2 = ctx.london_q2
    if london_q2 is None and bridge.london_q2 is not None:
        london_q2 = _build_bridge_range(bridge.london_q2)
        backfilled.append("LondonQ2")

    ny_am_q3 = ctx.ny_am_q3
    if ny_am_q3 is None and bridge.ny_am_q3 is not None:
        ny_am_q3 = _build_bridge_range(bridge.ny_am_q3)
        backfilled.append("NY_AM_Q3")

    diffs = _collect_parity_diffs(ctx, bridge)
    warnings: list[str] = []
    if diffs:
        warnings.append(f"[QT Bridge] Perbedaan Pine vs CLI terdeteksi ({', '.join(diffs)}).")

    notes = [f"Source: {bridge.source}"]
    if backfilled:
        notes.append(f"Backfill: {', '.join(backfilled)}")
    notes.append("QT Bridge Parity: OK" if not diffs else f"QT Bridge Parity: DIFF ({'; '.join(diffs)})")

    merged = replace(
        ctx,
        true_opens=tuple(new_core),
        extended_true_opens=tuple(new_ext),
        asia_q1=asia_q1,
        london_q2=london_q2,
        ny_am_q3=ny_am_q3,
        bridge_notes=(*ctx.bridge_notes, " | ".join(notes)),
    )
    return merged, warnings


def resolve_qt_context_and_bridge(
    qt_ctx: QuarterlyPriceContext | None,
    *,
    qt_json: str | None = None,
    loaded_bridge: QtBridgeState | None = None,
    load_warnings: Sequence[str] = (),
    export_qt_json: str | None = None,
    symbol: str,
    timeframe: str,
    current_price: Decimal,
    price_format: cfg.PriceFormat,
    htf_atr: Decimal | None = None,
) -> tuple[QuarterlyPriceContext | None, str, tuple[str, ...], Path | None]:
    """Ekspor, muat/gabungkan bridge Pine, dan format blok konteks Quarterly Theory terpadu."""

    bridge = loaded_bridge
    collected_load_warns = list(load_warnings)
    if bridge is None and qt_json:
        bridge, loaded_warns = load_qt_state_json(qt_json, expected_symbol=symbol)
        collected_load_warns.extend(loaded_warns)

    if qt_ctx is None:
        if bridge is not None or qt_json or export_qt_json:
            msg = (
                "[QT Bridge] Konteks Quarterly Theory tidak tersedia (data kurang dari 2 candle "
                "atau kalkulasi QT gagal); --qt-json / --export-qt-json dilewati."
            )
            return None, "", (msg,), None
        return None, "", (), None

    exported_path: Path | None = None
    if export_qt_json:
        exported_path = write_qt_state_json(
            export_qt_json,
            qt_ctx,
            symbol=symbol,
            timeframe=timeframe,
        )

    active_ctx = qt_ctx
    warnings_out: list[str] = []
    if bridge is not None:
        active_ctx, merge_warns = merge_qt_context_with_bridge(
            qt_ctx,
            bridge,
            current_price=current_price,
            htf_atr=htf_atr,
            price_format=price_format,
        )
        warnings_out.extend(collected_load_warns)
        warnings_out.extend(merge_warns)

    qt_block = format_qt_context_block(active_ctx, price_format=price_format)
    return active_ctx, qt_block, tuple(warnings_out), exported_path
