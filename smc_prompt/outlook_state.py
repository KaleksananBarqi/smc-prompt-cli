"""Parser, validator, dan renderer *read-only* untuk state kejadian level Outlook.

Membaca file JSON berskema ``smc_outlook_state.v1`` yang diperbarui oleh script
pemantau harga eksternal (0 token LLM), memvalidasi format & skala harga secara
ketat (offline-safe), lalu memformat blok ``[FAKTA-STATE]`` ringkas per simbol
untuk disisipkan ke payload mode ``--outlook``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

from . import config as cfg
from .errors import ConfigError

OUTLOOK_STATE_SCHEMA_VERSION: str = "smc_outlook_state.v1"
MAX_OUTLOOK_STATE_BYTES: int = 262_144  # 256 KB, selaras dengan qt_bridge.py
MAX_LEVELS_PER_SYMBOL: int = 10
MAX_NOTE_LENGTH: int = 60
PRICE_SANITY_MAX_DEVIATION_RATIO: Decimal = Decimal("0.50")

#: Batas masa berlaku default bila ``expires_at_utc`` tidak diisi pada file state.
DEFAULT_TTL_HOURS_BY_HORIZON: dict[str, int] = {
    "daily": 36,
    "weekly": 216,  # 9 hari
}

VALID_LEVEL_KINDS: frozenset[str] = frozenset(
    {
        "BSL",
        "SSL",
        "EQ",
        "PDH",
        "PDL",
        "PWH",
        "PWL",
        "RANGE_HIGH",
        "RANGE_LOW",
        "FVG",
        "OB",
        "VWAP",
        "INVALIDATION",
        "OTHER",
    }
)
VALID_DIRECTIONS: frozenset[str] = frozenset({"above", "below"})
VALID_WATCH_MODES: frozenset[str] = frozenset({"touch", "close"})
VALID_STATUSES: frozenset[str] = frozenset({"untested", "touched", "closed_through"})
VALID_PRIOR_BIASES: frozenset[str] = frozenset({"bullish", "bearish", "neutral"})

_CRYPTO_QUOTE_SUFFIXES: tuple[str, ...] = ("USDT", "USDC", "BUSD")
_PERP_SUFFIXES: tuple[str, ...] = (".P", "-PERP", "_PERP")


@dataclass(frozen=True)
class TrackedLevelEvent:
    """Satu level kunci dari Outlook sebelumnya beserta status kejadian faktualnya."""

    kind: str
    price: Decimal
    direction: str
    watch_mode: str
    close_timeframe: str | None
    status: str
    touch_count: int
    first_touched_at_utc: datetime | None
    closed_through_at_utc: datetime | None
    note: str | None


@dataclass(frozen=True)
class SymbolOutlookState:
    """Ringkasan bias sebelumnya dan daftar level terpantau untuk satu simbol."""

    symbol: str
    prior_bias: str | None
    levels: tuple[TrackedLevelEvent, ...]


@dataclass(frozen=True)
class OutlookLevelState:
    """Representasi tervalidasi dari dokumen JSON ``smc_outlook_state.v1``."""

    schema_version: str
    target: str
    horizon: str
    outlook_at_utc: datetime
    expires_at_utc: datetime | None
    symbols: dict[str, SymbolOutlookState]


def _decimal_str(value: Decimal) -> str:
    """Format ``Decimal`` tanpa notasi ilmiah dan tanpa nol buntut."""

    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _parse_utc_timestamp(
    value: Any,
    *,
    field_name: str,
    required: bool,
) -> datetime | None:
    """Parse string timestamp ISO-8601 bertimezone ke UTC (kompatibel Python 3.10+)."""

    if value is None or value == "":
        if required:
            raise ConfigError(
                f"Field '{field_name}' pada outlook state wajib berupa timestamp UTC ISO-8601."
            )
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ConfigError(
            f"Field '{field_name}' pada outlook state harus berupa string timestamp ISO-8601."
        )
    raw = value.strip()
    # Python 3.10 belum mendukung akhiran 'Z' langsung pada datetime.fromisoformat().
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ConfigError(
            f"Field '{field_name}' pada outlook state bukan timestamp ISO-8601 valid ('{value}')."
        ) from exc
    if parsed.tzinfo is None:
        raise ConfigError(
            f"Field '{field_name}' pada outlook state wajib menyertakan timezone (mis. akhiran 'Z')."
        )
    return parsed.astimezone(timezone.utc)


def _parse_positive_price(value: Any, *, field_name: str) -> Decimal:
    """Parse harga positif berformat angka internasional tanpa pemisah ribuan."""

    if isinstance(value, bool):
        raise ConfigError(
            f"Field '{field_name}' pada outlook state tidak valid (boolean)."
        )
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ConfigError(
            f"Field '{field_name}' pada outlook state wajib berupa angka positif."
        )
    if not isinstance(value, (int, float, str)):
        raise ConfigError(
            f"Field '{field_name}' pada outlook state harus angka valid, ditemukan '{value}'."
        )
    text = str(value).strip()
    try:
        dec = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ConfigError(
            f"Field '{field_name}' pada outlook state harus angka valid tanpa pemisah ribuan, ditemukan '{value}'."
        ) from exc
    if not dec.is_finite() or dec <= 0:
        raise ConfigError(
            f"Field '{field_name}' pada outlook state harus bernilai finite > 0, ditemukan '{value}'."
        )
    return dec


def _parse_touch_count(value: Any, *, field_name: str) -> int:
    """Parse jumlah sentuhan level sebagai integer >= 0 (tolak boolean dan float)."""

    if value is None or value == "":
        return 0
    if isinstance(value, bool):
        raise ConfigError(
            f"Field '{field_name}' pada outlook state tidak valid (boolean)."
        )
    if not isinstance(value, int) or value < 0:
        raise ConfigError(
            f"Field '{field_name}' pada outlook state harus integer >= 0, ditemukan '{value}'."
        )
    return value


def _parse_enum_str(
    value: Any,
    *,
    field_name: str,
    allowed: frozenset[str],
    upper: bool = False,
    default: str | None = None,
    allow_none: bool = False,
) -> str | None:
    """Parse field string enum dengan normalisasi huruf besar/kecil."""

    if value is None or (isinstance(value, str) and not value.strip()):
        if default is not None:
            return default
        if allow_none:
            return None
        allowed_list = ", ".join(sorted(allowed))
        raise ConfigError(
            f"Field '{field_name}' pada outlook state wajib salah satu dari: {allowed_list}."
        )
    if isinstance(value, bool) or not isinstance(value, str):
        raise ConfigError(
            f"Field '{field_name}' pada outlook state harus berupa string."
        )
    normalized = value.strip().upper() if upper else value.strip().lower()
    if normalized not in allowed:
        allowed_list = ", ".join(sorted(allowed))
        raise ConfigError(
            f"Field '{field_name}' pada outlook state tidak valid ('{value}'). "
            f"Pilihan valid: {allowed_list}."
        )
    return normalized


def _parse_optional_str(value: Any, *, field_name: str) -> str | None:
    """Parse string opsional; string kosong dikembalikan sebagai ``None``."""

    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ConfigError(
            f"Field '{field_name}' pada outlook state harus berupa string atau null."
        )
    cleaned = value.strip()
    return cleaned or None


def _sanitize_note(value: Any, *, field_name: str) -> str | None:
    """Sanitasi newline/tab dan pangkas catatan level ke maksimal 60 karakter."""

    cleaned = _parse_optional_str(value, field_name=field_name)
    if cleaned is None:
        return None
    collapsed = re.sub(r"\s+", " ", cleaned).strip()
    if not collapsed:
        return None
    return collapsed[:MAX_NOTE_LENGTH]


def _normalize_symbol_key(symbol: str) -> str:
    """Normalkan simbol dengan menghapus suffix kontrak perpetual dan karakter pemisah."""

    raw = symbol.strip().upper()
    for suffix in _PERP_SUFFIXES:
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)]
            break
    return "".join(ch for ch in raw if ch.isalnum())


def _parse_level_entry(raw: Any, *, field_prefix: str) -> TrackedLevelEvent:
    """Validasi satu entri level di dalam array ``symbols.<SYM>.levels``."""

    if not isinstance(raw, Mapping):
        raise ConfigError(
            f"Entri '{field_prefix}' pada outlook state harus berupa objek JSON."
        )
    kind = _parse_enum_str(
        raw.get("kind"),
        field_name=f"{field_prefix}.kind",
        allowed=VALID_LEVEL_KINDS,
        upper=True,
    )
    price = _parse_positive_price(
        raw.get("price"), field_name=f"{field_prefix}.price"
    )
    direction = _parse_enum_str(
        raw.get("direction"),
        field_name=f"{field_prefix}.direction",
        allowed=VALID_DIRECTIONS,
    )
    watch_mode = _parse_enum_str(
        raw.get("watch_mode"),
        field_name=f"{field_prefix}.watch_mode",
        allowed=VALID_WATCH_MODES,
        default="touch",
    )
    close_timeframe = _parse_optional_str(
        raw.get("close_timeframe"), field_name=f"{field_prefix}.close_timeframe"
    )
    status = _parse_enum_str(
        raw.get("status"),
        field_name=f"{field_prefix}.status",
        allowed=VALID_STATUSES,
    )
    touch_count = _parse_touch_count(
        raw.get("touch_count"), field_name=f"{field_prefix}.touch_count"
    )
    first_touched = _parse_utc_timestamp(
        raw.get("first_touched_at_utc"),
        field_name=f"{field_prefix}.first_touched_at_utc",
        required=False,
    )
    closed_through = _parse_utc_timestamp(
        raw.get("closed_through_at_utc"),
        field_name=f"{field_prefix}.closed_through_at_utc",
        required=False,
    )
    note = _sanitize_note(raw.get("note"), field_name=f"{field_prefix}.note")

    assert kind is not None
    assert direction is not None
    assert watch_mode is not None
    assert status is not None
    # Field ekstra dari script pemantau (mis. notified, last_checked_at_utc) diabaikan senyap.
    return TrackedLevelEvent(
        kind=kind,
        price=price,
        direction=direction,
        watch_mode=watch_mode,
        close_timeframe=close_timeframe,
        status=status,
        touch_count=touch_count,
        first_touched_at_utc=first_touched,
        closed_through_at_utc=closed_through,
        note=note,
    )


def _load_outlook_state_with_status(
    path: str | Path,
    *,
    now_utc: datetime,
    expected_horizon: str | None = None,
) -> tuple[OutlookLevelState | None, str, list[str]]:
    """Muat dan validasi state outlook beserta label status (``ok`` | ``missing`` | ``expired``)."""

    target = Path(path).expanduser()
    if not target.exists():
        return (
            None,
            "missing",
            [f"Outlook state file tidak ditemukan ('{target}'); dilewati."],
        )
    if not target.is_file():
        raise ConfigError(
            f"Path outlook state bukan file reguler: '{target}'."
        )

    try:
        size = target.stat().st_size
        raw_text = (
            target.read_text(encoding="utf-8")
            if size <= MAX_OUTLOOK_STATE_BYTES
            else ""
        )
    except OSError as exc:
        raise ConfigError(
            f"Gagal membaca file outlook state '{target}': {exc}"
        ) from exc
    if size > MAX_OUTLOOK_STATE_BYTES:
        raise ConfigError(
            f"Ukuran file outlook state '{target}' melebihi batas {MAX_OUTLOOK_STATE_BYTES} byte."
        )

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"Format JSON tidak valid pada outlook state '{target}': {exc}"
        ) from exc
    if not isinstance(data, Mapping):
        raise ConfigError(
            f"Payload outlook state pada '{target}' harus berupa objek JSON."
        )

    version = str(data.get("schema_version") or "").strip()
    if version != OUTLOOK_STATE_SCHEMA_VERSION:
        raise ConfigError(
            f"schema_version outlook state tidak didukung ('{version}'). "
            f"Wajib '{OUTLOOK_STATE_SCHEMA_VERSION}'."
        )

    horizon = _parse_enum_str(
        data.get("horizon"),
        field_name="horizon",
        allowed=frozenset(DEFAULT_TTL_HOURS_BY_HORIZON.keys()),
    )
    assert horizon is not None

    outlook_at = _parse_utc_timestamp(
        data.get("outlook_at_utc"), field_name="outlook_at_utc", required=True
    )
    assert outlook_at is not None

    expires_at = _parse_utc_timestamp(
        data.get("expires_at_utc"), field_name="expires_at_utc", required=False
    )

    now_norm = (
        now_utc.replace(tzinfo=timezone.utc)
        if now_utc.tzinfo is None
        else now_utc.astimezone(timezone.utc)
    )
    effective_expiry = (
        expires_at
        if expires_at is not None
        else outlook_at + timedelta(hours=DEFAULT_TTL_HOURS_BY_HORIZON[horizon])
    )
    if now_norm > effective_expiry:
        return (
            None,
            "expired",
            [
                f"Outlook state sudah kedaluwarsa ({cfg.fmt_generated_at(effective_expiry)}); dilewati."
            ],
        )

    warnings: list[str] = []
    if expected_horizon is not None:
        exp_clean = expected_horizon.strip().lower()
        if exp_clean and exp_clean != horizon:
            warnings.append(
                f"Horizon outlook state ('{horizon}') berbeda dengan horizon run saat ini ('{exp_clean}')."
            )

    raw_symbols = data.get("symbols")
    if raw_symbols is None:
        raw_symbols = {}
    if not isinstance(raw_symbols, Mapping):
        raise ConfigError(
            "Field 'symbols' pada outlook state harus berupa objek JSON."
        )

    symbols: dict[str, SymbolOutlookState] = {}
    for sym_key, raw_sym in raw_symbols.items():
        sym_name = str(sym_key).strip()
        if not sym_name:
            continue
        if not isinstance(raw_sym, Mapping):
            raise ConfigError(
                f"Entry 'symbols.{sym_name}' pada outlook state harus berupa objek JSON."
            )
        prior_bias = _parse_enum_str(
            raw_sym.get("prior_bias"),
            field_name=f"symbols.{sym_name}.prior_bias",
            allowed=VALID_PRIOR_BIASES,
            allow_none=True,
        )
        raw_levels = raw_sym.get("levels")
        if raw_levels is None:
            raw_levels = []
        if not isinstance(raw_levels, list):
            raise ConfigError(
                f"Field 'symbols.{sym_name}.levels' pada outlook state harus berupa array JSON."
            )
        if len(raw_levels) > MAX_LEVELS_PER_SYMBOL:
            warnings.append(
                f"Simbol '{sym_name}' memiliki {len(raw_levels)} level; "
                f"hanya {MAX_LEVELS_PER_SYMBOL} level pertama yang dipakai."
            )
            raw_levels = raw_levels[:MAX_LEVELS_PER_SYMBOL]
        levels = tuple(
            _parse_level_entry(
                entry, field_prefix=f"symbols.{sym_name}.levels[{idx}]"
            )
            for idx, entry in enumerate(raw_levels)
        )
        symbols[sym_name] = SymbolOutlookState(
            symbol=sym_name,
            prior_bias=prior_bias,
            levels=levels,
        )

    state = OutlookLevelState(
        schema_version=version,
        target=str(data.get("target") or "").strip(),
        horizon=horizon,
        outlook_at_utc=outlook_at,
        expires_at_utc=expires_at,
        symbols=symbols,
    )
    return state, "ok", warnings


def load_outlook_state_json(
    path: str | Path,
    *,
    now_utc: datetime,
    expected_horizon: str | None = None,
) -> tuple[OutlookLevelState | None, list[str]]:
    """Muat dan validasi file state outlook secara ramah cron (missing/expired => None)."""

    state, _, warnings = _load_outlook_state_with_status(
        path, now_utc=now_utc, expected_horizon=expected_horizon
    )
    return state, warnings


def inspect_outlook_state_status(
    path: str | Path,
    *,
    now_utc: datetime,
    expected_horizon: str | None = None,
) -> tuple[str, list[str]]:
    """Periksa status file state outlook (``ok`` | ``missing`` | ``expired``) untuk ``--dry-run``."""

    _, status, warnings = _load_outlook_state_with_status(
        path, now_utc=now_utc, expected_horizon=expected_horizon
    )
    return status, warnings


def _strip_crypto_quote(normalized_symbol: str) -> str:
    """Lepas suffix quote kripto standar (``USDT``/``USDC``/``BUSD``) jika ada."""

    for quote in _CRYPTO_QUOTE_SUFFIXES:
        if normalized_symbol.endswith(quote) and len(normalized_symbol) > len(quote):
            return normalized_symbol[: -len(quote)]
    return normalized_symbol


def find_symbol_state(
    state: OutlookLevelState,
    symbol: str,
) -> SymbolOutlookState | None:
    """Cari state simbol dengan normalisasi kasus, suffix ``.P``, dan alias quote kripto."""

    target_norm = _normalize_symbol_key(symbol)
    if not target_norm:
        return None

    # Prioritas 1: kecocokan persis kunci ternormalisasi.
    normalized_map: list[tuple[str, SymbolOutlookState]] = []
    for key, sym_state in state.symbols.items():
        key_norm = _normalize_symbol_key(key)
        if key_norm == target_norm:
            return sym_state
        normalized_map.append((key_norm, sym_state))

    # Prioritas 2: alias base kripto (mis. BTC <-> BTCUSDT).
    target_base = _strip_crypto_quote(target_norm)
    if len(target_base) >= 2:
        for key_norm, sym_state in normalized_map:
            if _strip_crypto_quote(key_norm) == target_base:
                return sym_state
    return None


def _fmt_event_ts(moment_utc: datetime, *, ref_outlook_utc: datetime) -> str:
    """Format stempel waktu event secara ringkas relatif terhadap tanggal Outlook UTC."""

    ev_utc = moment_utc.astimezone(timezone.utc)
    ref_utc = ref_outlook_utc.astimezone(timezone.utc)
    if ev_utc.date() == ref_utc.date():
        return ev_utc.strftime("%H:%MZ")
    return ev_utc.strftime("%m-%d %H:%MZ")


def _format_touched_segment(
    level: TrackedLevelEvent,
    *,
    ref_outlook_utc: datetime,
) -> str:
    """Format segmen jejak sentuhan (``touched [@ ts] [(Nx)]``)."""

    parts = ["touched"]
    if level.first_touched_at_utc is not None:
        parts.append(
            f"@ {_fmt_event_ts(level.first_touched_at_utc, ref_outlook_utc=ref_outlook_utc)}"
        )
    if level.touch_count > 1:
        parts.append(f"({level.touch_count}x)")
    return " ".join(parts)


def _format_level_status(
    level: TrackedLevelEvent,
    *,
    ref_outlook_utc: datetime,
) -> str:
    """Format bagian status faktual satu level (``untested`` / ``touched`` / ``closed_through``)."""

    if level.status == "untested":
        return "untested"

    if level.status == "touched":
        return _format_touched_segment(level, ref_outlook_utc=ref_outlook_utc)

    # Status closed_through: tampilkan jejak sentuhan bila tersedia.
    segments: list[str] = []
    if level.first_touched_at_utc is not None or level.touch_count > 0:
        segments.append(
            _format_touched_segment(level, ref_outlook_utc=ref_outlook_utc)
        )

    close_parts = ["closed_through"]
    if level.closed_through_at_utc is not None:
        close_parts.append(
            f"@ {_fmt_event_ts(level.closed_through_at_utc, ref_outlook_utc=ref_outlook_utc)}"
        )
    segments.append(" ".join(close_parts))
    return ", ".join(segments)


def resolve_symbol_state(
    state: OutlookLevelState,
    symbol: str,
    *,
    current_price: Decimal,
    price_format: cfg.PriceFormat,
) -> tuple[str, list[str]]:
    """Render blok ``Prior Outlook`` ringkas untuk satu simbol beserta *price sanity check*."""

    sym_state = find_symbol_state(state, symbol)
    if sym_state is None:
        return "", []

    warnings: list[str] = []
    valid_lines: list[str] = []
    for level in sym_state.levels:
        if current_price > 0:
            deviation = abs(level.price - current_price) / current_price
            if deviation > PRICE_SANITY_MAX_DEVIATION_RATIO:
                warnings.append(
                    f"Level {level.kind} {_decimal_str(level.price)} pada {symbol} "
                    f"terpaut >50% dari harga sekarang ({price_format.fmt(current_price)}); "
                    f"kemungkinan typo pemisah ribuan (mis. 49.627 vs 49627); dilewati."
                )
                continue

        watch_label = (
            f"close {level.close_timeframe}"
            if (level.watch_mode == "close" and level.close_timeframe)
            else level.watch_mode
        )
        status_label = _format_level_status(
            level, ref_outlook_utc=state.outlook_at_utc
        )
        note_suffix = f" [{level.note}]" if level.note else ""
        valid_lines.append(
            f"  - {level.kind} {price_format.fmt(level.price)} "
            f"({level.direction}, {watch_label}): {status_label}{note_suffix}"
        )

    outlook_stamp = state.outlook_at_utc.astimezone(timezone.utc).strftime(
        "%Y-%m-%d %H:%MZ"
    )
    bias_part = f", bias: {sym_state.prior_bias}" if sym_state.prior_bias else ""
    if not valid_lines:
        if sym_state.prior_bias is None:
            return "", warnings
        return (
            f"- Prior Outlook ({outlook_stamp}{bias_part}): (tanpa level aktif)",
            warnings,
        )

    header = f"- Prior Outlook ({outlook_stamp}{bias_part}):"
    return "\n".join([header, *valid_lines]), warnings
