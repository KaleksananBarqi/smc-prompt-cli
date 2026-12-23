"""Pengayaan konteks pasar tambahan (Derivatif & Acuan Struktur BTCUSDT) dengan strategi Binance-First.

Mengambil statistik derivatif (Funding Rate & Open Interest) serta acuan struktur
``BTCUSDT`` (untuk deteksi *SMT Divergence* pada altcoin) dari Binance Futures
terlebih dahulu sebagai acuan likuiditas global terdalam, lalu beralih (*fallback*)
secara anggun ke adapter provider kripto aktif (`bitunix`, `mexc`, `gate`) apabila Binance
tidak dapat dihubungi atau tidak mencantumkan simbol tersebut.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Literal, Protocol, Sequence

import requests

from . import config as cfg
from .errors import SymbolNotFoundError
from .models import Candle, SwingType
from .provider_factory import build_crypto_source, is_standard_crypto_adapter
from .ssmt_detector import (
    SSMTResult,
    detect_advanced_smt_cracks,
    detect_sequential_smt,
)
from .structure_analyzer import analyze

_BTC_SYMBOLS: frozenset[str] = frozenset({"BTCUSDT", "BTCUSDC", "BTCUSD", "BTCBUSD"})
_INVERSE_SMT_SYMBOLS: frozenset[str] = frozenset({"DXY", "USDX", "USDOLLAR", "DXYUSD"})

_DEFAULT_SMT_PAIRS: dict[str, str] = {
    "XAUUSD": "XAGUSD",
    "XAGUSD": "XAUUSD",
    "EURUSD": "GBPUSD",
    "GBPUSD": "EURUSD",
    "BTCUSDT": "ETHUSDT",
    "ETHUSDT": "BTCUSDT",
    "BTCUSD": "ETHUSD",
    "ETHUSD": "BTCUSD",
    "BTCUSDC": "ETHUSDC",
    "ETHUSDC": "BTCUSDC",
    "BTCBUSD": "ETHBUSD",
    "ETHBUSD": "BTCBUSD",
    "US100": "US500",
    "NAS100": "US500",
    "USTEC": "US500",
    "US500": "US100",
    "SPX500": "US100",
    "US30": "US500",
    "NAS100USD": "US500USD",
    "US500USD": "NAS100USD",
    "US30USD": "US500USD",
}

_DEFAULT_SMT_TRIADS: dict[str, tuple[str, ...]] = {
    "EURUSD": ("GBPUSD", "DXY"),
    "GBPUSD": ("EURUSD", "DXY"),
    "XAUUSD": ("XAGUSD", "DXY"),
    "XAGUSD": ("XAUUSD", "DXY"),
    "BTCUSDT": ("ETHUSDT", "SOLUSDT"),
    "ETHUSDT": ("BTCUSDT", "SOLUSDT"),
    "US100": ("US500", "US30"),
    "NAS100": ("US500", "US30"),
    "USTEC": ("US500", "US30"),
    "US500": ("US100", "US30"),
    "SPX500": ("US100", "US30"),
    "US30": ("US500", "US100"),
    "NAS100USD": ("US500USD", "US30USD"),
    "US500USD": ("NAS100USD", "US30USD"),
    "US30USD": ("US500USD", "NAS100USD"),
}

# Override triad default khusus provider (Bitunix CFD tidak memiliki DXY standar).
_PROVIDER_DEFAULT_SMT_TRIADS: dict[str, dict[str, tuple[str, ...]]] = {
    cfg.PROVIDER_BITUNIX_CFD: {
        "EURUSD": ("GBPUSD", "!USDCHF"),
        "GBPUSD": ("EURUSD", "!USDCHF"),
    },
}

_MT5_BASE_SUFFIX_RE = re.compile(
    r"^(BTCUSDT|ETHUSDT|BTCUSDC|ETHUSDC|BTCBUSD|ETHBUSD|US100|NAS100|USTEC|US500|SPX500|[A-Za-z]{6})"
    r"([a-z._+#-][A-Za-z0-9._+#-]*)?$"
)

# Peta alias indeks & USD index broker MT5 untuk fallback pencarian simbol peer Triad/SSMT.
_MT5_SYMBOL_ALIASES: dict[str, tuple[str, ...]] = {
    "DXY": ("USDX", "USDOLLAR", "DXYUSD"),
    "USDX": ("DXY", "USDOLLAR", "DXYUSD"),
    "US100": ("NAS100", "USTEC"),
    "NAS100": ("US100", "USTEC"),
    "USTEC": ("US100", "NAS100"),
    "US500": ("SPX500",),
    "SPX500": ("US500",),
    "US30": ("DJ30", "WS30"),
}


def _strip_mt5_suffix(symbol: str, suffix: str) -> tuple[str, str, bool]:
    """Potong suffix broker MT5 secara case-sensitive bila cocok dengan akhiran simbol."""

    raw = (symbol or "").strip()
    clean_suffix = (suffix or "").strip()
    if clean_suffix and raw.endswith(clean_suffix) and len(raw) > len(clean_suffix):
        return raw[: -len(clean_suffix)], clean_suffix, True
    return raw, clean_suffix, False


def _extract_mt5_core_and_suffix(symbol: str, configured_suffix: str = "") -> tuple[str, str]:
    """Pisahkan nama dasar simbol MT5 dan suffix broker (mengutamakan suffix terkonfigurasi)."""

    stripped, clean_cfg_suffix, matched = _strip_mt5_suffix(symbol, configured_suffix)
    if matched:
        return stripped, clean_cfg_suffix
    match = _MT5_BASE_SUFFIX_RE.match(stripped)
    if match:
        return match.group(1), match.group(2) or clean_cfg_suffix
    return stripped, clean_cfg_suffix


def build_mt5_symbol_candidates(peer_symbol: str, *, suffix: str = "") -> list[str]:
    """Bangun daftar kandidat simbol MT5 berurutan tanpa duplikat (beserta alias broker)."""

    base_raw, clean_suffix, _ = _strip_mt5_suffix(peer_symbol, suffix)
    if not base_raw:
        return []
    base_key = _normalize_symbol_key(base_raw)

    ordered: list[str] = []

    def _add(candidate: str) -> None:
        if candidate and candidate not in ordered:
            ordered.append(candidate)

    if clean_suffix:
        _add(f"{base_raw}{clean_suffix}")
    _add(base_raw)
    for alias in _MT5_SYMBOL_ALIASES.get(base_key, ()):
        if clean_suffix:
            _add(f"{alias}{clean_suffix}")
        _add(alias)
    return ordered


def _normalize_symbol_key(symbol: str) -> str:
    """Normalisasi simbol untuk pembandingan lintas-provider tanpa delimiter."""

    return re.sub(r"[/_\-\s]", "", (symbol or "").strip().upper())


def _to_decimal(value: Decimal | float | int | str | None) -> Decimal | None:
    """Konversi nilai numerik/string ke Decimal secara aman, atau None jika gagal."""

    if value is None:
        return None
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not dec.is_finite():
        return None
    return dec


def format_funding_rate(rate: Decimal | float | int | str) -> str:
    """Format rasio funding rate desimal menjadi persentase bertanda 4 desimal (contoh: ``+0.0100%``)."""

    dec = _to_decimal(rate)
    if dec is None:
        return "n/a"
    pct = dec * Decimal("100")
    sign = "+" if pct >= 0 else "-"
    return f"{sign}{abs(pct):.4f}%"


def format_open_interest(oi: Decimal | float | int | str) -> str:
    """Format nilai Open Interest secara ringkas menggunakan sufiks ``K``, ``M``, atau ``B``."""

    dec = _to_decimal(oi)
    if dec is None:
        return "n/a"
    mag = abs(dec)
    if mag >= Decimal("1000000000"):
        return f"{dec / Decimal('1000000000'):.2f}B"
    if mag >= Decimal("1000000"):
        return f"{dec / Decimal('1000000'):.2f}M"
    if mag >= Decimal("1000"):
        return f"{dec / Decimal('1000'):.2f}K"
    return f"{dec:.2f}"


_OI_CACHE_MIN_AGE_S = 3.0 * 3600
_OI_CACHE_MAX_AGE_S = 5.5 * 3600
_OI_CACHE_TARGET_AGE_S = 4.0 * 3600
_OI_CACHE_RETENTION_S = 48.0 * 3600
_OI_CACHE_APPEND_GAP_S = 300.0


def format_oi_delta(
    prev_oi: Decimal | float | int | str,
    latest_oi: Decimal | float | int | str,
    *,
    label: str = "4H",
) -> str:
    """Hitung dan format perubahan persentase Open Interest (contoh: ``(+2.45% 4H)``)."""

    prev = _to_decimal(prev_oi)
    latest = _to_decimal(latest_oi)
    if prev is None or latest is None or prev <= 0:
        return ""
    pct = ((latest - prev) / prev) * Decimal("100")
    sign = "+" if pct >= 0 else "-"
    return f"({sign}{abs(pct):.2f}% {label})"


def _oi_cache_disabled() -> bool:
    """True bila cache snapshot OI dimatikan lewat env ``SMC_DISABLE_OI_CACHE``."""

    return os.environ.get("SMC_DISABLE_OI_CACHE", "").strip().lower() in ("1", "true", "yes")


def _oi_cache_path(provider: str, symbol: str, cache_dir: Path | None) -> Path:
    """Tentukan path file cache snapshot OI per provider+simbol."""

    env_dir = os.environ.get("SMC_OI_CACHE_DIR", "").strip()
    base_dir = cache_dir or (
        Path(env_dir)
        if env_dir
        else Path.home() / ".cache" / "smc-prompt-cli" / "oi_snapshots"
    )
    safe_provider = re.sub(r"[^a-z0-9_-]+", "_", provider.strip().lower()).strip("_") or "exchange"
    safe_symbol = re.sub(r"[^A-Za-z0-9._-]+", "_", symbol.strip().upper()).strip("_") or "UNKNOWN"
    return base_dir / f"{safe_provider}_{safe_symbol}.json"


def _load_oi_records(cache_path: Path, now_ts: float) -> list[dict[str, Any]]:
    """Baca snapshot OI valid (dalam retensi 48 jam); file hilang/rusak => daftar kosong."""

    try:
        loaded = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(loaded, list):
        return []
    records: list[dict[str, Any]] = []
    for item in loaded:
        if not isinstance(item, dict):
            continue
        ts_raw = item.get("ts")
        oi_dec = _to_decimal(item.get("oi"))
        if not isinstance(ts_raw, (int, float)) or oi_dec is None or oi_dec <= 0:
            continue
        if 0 <= now_ts - float(ts_raw) <= _OI_CACHE_RETENTION_S:
            records.append({"ts": float(ts_raw), "oi": str(oi_dec)})
    return records


def _pick_previous_oi(records: Sequence[dict[str, Any]], now_ts: float) -> Decimal | None:
    """Pilih snapshot paling dekat ~4 jam lalu dalam jendela 3.0-5.5 jam; di luar jendela => ``None``."""

    best_oi: Decimal | None = None
    best_diff: float | None = None
    for item in records:
        age = now_ts - float(item["ts"])
        if not _OI_CACHE_MIN_AGE_S <= age <= _OI_CACHE_MAX_AGE_S:
            continue
        diff = abs(age - _OI_CACHE_TARGET_AGE_S)
        candidate = _to_decimal(item["oi"])
        if candidate is not None and candidate > 0 and (best_diff is None or diff < best_diff):
            best_diff = diff
            best_oi = candidate
    return best_oi


def _save_oi_records(cache_path: Path, records: Sequence[dict[str, Any]]) -> None:
    """Tulis snapshot OI secara atomik (tmp + ``os.replace``) dengan lock file bila tersedia; gagal => diabaikan."""

    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        lock_handle = None
        try:
            try:
                import fcntl

                lock_handle = open(cache_path.with_suffix(".lock"), "w")
                fcntl.flock(lock_handle, fcntl.LOCK_EX)
            except (ImportError, OSError):
                lock_handle = None
            tmp_path = cache_path.with_suffix(f".{os.getpid()}.tmp")
            tmp_path.write_text(json.dumps(list(records), ensure_ascii=True), encoding="utf-8")
            os.replace(tmp_path, cache_path)
        finally:
            if lock_handle is not None:
                lock_handle.close()
    except OSError:
        return


class OiSnapshotStore(Protocol):
    """Kontrak penyimpanan snapshot Open Interest untuk perhitungan ``OI Delta ~4H``."""

    def resolve_delta(
        self,
        provider: str,
        symbol: str,
        current_oi: Decimal | float | int | str | None,
        *,
        now_utc: datetime | None = None,
    ) -> str: ...


def _compute_and_update_oi_records(
    records: list[dict[str, Any]],
    current_dec: Decimal,
    now_ts: float,
) -> tuple[str, bool]:
    """Hitung ``OI Delta ~4H`` dari daftar snapshot dan perbarui daftar bila perlu disimpan."""

    previous = _pick_previous_oi(records, now_ts)
    delta_str = format_oi_delta(previous, current_dec, label="~4H") if previous is not None else ""
    latest_ts = max((float(r["ts"]) for r in records), default=None)
    changed = False
    if latest_ts is None or (now_ts - latest_ts) >= _OI_CACHE_APPEND_GAP_S:
        records.append({"ts": round(now_ts, 3), "oi": str(current_dec)})
        records.sort(key=lambda r: float(r["ts"]))
        changed = True
    return delta_str, changed


class DiskOiSnapshotStore:
    """Adapter store snapshot OI berbasis disk (``~/.cache/smc-prompt-cli/oi_snapshots/``)."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self._cache_dir = cache_dir

    def resolve_delta(
        self,
        provider: str,
        symbol: str,
        current_oi: Decimal | float | int | str | None,
        *,
        now_utc: datetime | None = None,
    ) -> str:
        """Catat snapshot OI ke disk dan hitung estimasi ``OI Delta ~4H`` (fail-open)."""

        if self._cache_dir is None and _oi_cache_disabled():
            return ""
        current_dec = _to_decimal(current_oi)
        if current_dec is None or current_dec <= 0:
            return ""

        now_dt = now_utc or datetime.now(timezone.utc)
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        now_ts = now_dt.timestamp()

        cache_path = _oi_cache_path(provider, symbol, self._cache_dir)
        records = _load_oi_records(cache_path, now_ts)
        delta_str, changed = _compute_and_update_oi_records(records, current_dec, now_ts)
        if changed:
            _save_oi_records(cache_path, records)
        return delta_str


class InMemoryOiSnapshotStore:
    """Adapter store snapshot OI in-memory untuk pengujian tanpa efek samping disk."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str], list[dict[str, Any]]] = {}

    def resolve_delta(
        self,
        provider: str,
        symbol: str,
        current_oi: Decimal | float | int | str | None,
        *,
        now_utc: datetime | None = None,
    ) -> str:
        """Catat snapshot OI di memori dan hitung estimasi ``OI Delta ~4H``."""

        current_dec = _to_decimal(current_oi)
        if current_dec is None or current_dec <= 0:
            return ""

        now_dt = now_utc or datetime.now(timezone.utc)
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        now_ts = now_dt.timestamp()

        key = (provider.strip().lower(), symbol.strip().upper())
        raw_records = self._records.setdefault(key, [])
        records = [
            r for r in raw_records if 0 <= now_ts - float(r["ts"]) <= _OI_CACHE_RETENTION_S
        ]
        delta_str, _ = _compute_and_update_oi_records(records, current_dec, now_ts)
        self._records[key] = records
        return delta_str


def resolve_cached_oi_delta(
    provider: str,
    symbol: str,
    current_oi: Decimal | float | int | str | None,
    *,
    now_utc: datetime | None = None,
    cache_dir: Path | None = None,
) -> str:
    """Catat snapshot OI lokal dan hitung estimasi ``OI Delta ~4H`` (fail-open) untuk exchange tanpa REST OI history."""

    return DiskOiSnapshotStore(cache_dir=cache_dir).resolve_delta(
        provider,
        symbol,
        current_oi,
        now_utc=now_utc,
    )


def format_basis_pct(
    mark_price: Decimal | float | int | str | None,
    index_price: Decimal | float | int | str | None,
) -> str:
    """Hitung dan format Spot-Perp Basis dalam persen (contoh: ``+0.025%``)."""

    mark = _to_decimal(mark_price)
    index = _to_decimal(index_price)
    if mark is None or index is None or index <= 0:
        return ""
    pct = ((mark - index) / index) * Decimal("100")
    sign = "+" if pct >= 0 else "-"
    return f"{sign}{abs(pct):.3f}%"


def format_derivatives_context_line(
    *,
    source_label: str,
    funding_rate: Decimal | float | int | str | None = None,
    open_interest: Decimal | float | int | str | None = None,
    oi_delta_4h: str | None = None,
    mark_price: Decimal | float | int | str | None = None,
    index_price: Decimal | float | int | str | None = None,
    taker_buy_sell_ratio: Decimal | float | int | str | None = None,
    top_ls_ratio: Decimal | float | int | str | None = None,
) -> str:
    """Rakit baris tunggal ringkasan konteks derivatif & orderflow untuk header prompt."""

    funding_dec = _to_decimal(funding_rate)
    oi_dec = _to_decimal(open_interest)
    if funding_dec is None and oi_dec is None:
        return ""

    funding_str = format_funding_rate(funding_dec) if funding_dec is not None else "n/a"
    oi_str = format_open_interest(oi_dec) if oi_dec is not None else "n/a"
    delta_suffix = f" {oi_delta_4h.strip()}" if oi_delta_4h and oi_delta_4h.strip() else ""

    extras: list[str] = []
    basis_str = format_basis_pct(mark_price, index_price)
    if basis_str:
        extras.append(f"Basis: {basis_str}")
    taker_dec = _to_decimal(taker_buy_sell_ratio)
    if taker_dec is not None:
        extras.append(f"Taker B/S: {taker_dec:.2f}")
    top_dec = _to_decimal(top_ls_ratio)
    if top_dec is not None:
        extras.append(f"Top L/S: {top_dec:.2f}")

    extra_suffix = f" | {' | '.join(extras)}" if extras else ""
    return (
        f"- **Konteks Derivatif ({source_label}):** "
        f"Funding: {funding_str} | OI: {oi_str}{delta_suffix}{extra_suffix}"
    )


def format_btc_benchmark_line(
    *,
    source_label: str,
    btc_price: Decimal | float | int | str | None,
    htf_label: str,
    htf_structure: str,
    htf_recent_high: Decimal | float | int | str | None,
    htf_high_status: str,
    htf_recent_low: Decimal | float | int | str | None,
    htf_low_status: str,
    mtf_label: str,
    mtf_structure: str,
    price_format: cfg.PriceFormat | None = None,
    ssmt_summary: str = "",
) -> str:
    """Rakit baris tunggal ringkasan benchmark struktur BTCUSDT untuk evaluasi SMT Divergence."""

    price_dec = _to_decimal(btc_price)
    high_dec = _to_decimal(htf_recent_high)
    low_dec = _to_decimal(htf_recent_low)
    if price_dec is None or high_dec is None or low_dec is None:
        return ""

    pf = price_format or cfg.PriceFormat(tick_decimals=2)
    fmt_btc_price = pf.fmt(price_dec)
    fmt_high = pf.fmt(high_dec)
    fmt_low = pf.fmt(low_dec)
    ssmt_suffix = f" | SSMT: {ssmt_summary.strip()}" if ssmt_summary and ssmt_summary.strip() else ""
    return (
        f"- **Benchmark BTCUSDT ({source_label}):** {fmt_btc_price} "
        f"| HTF ({htf_label}): {htf_structure} "
        f"(Ref HIGH: {fmt_high} {htf_high_status}, Ref LOW: {fmt_low} {htf_low_status}) "
        f"| MTF ({mtf_label}): {mtf_structure}{ssmt_suffix}"
    )


def format_adapter_derivatives_info(
    info: Any,
    *,
    default_label: str,
    oi_delta_override: str | None = None,
) -> str:
    """Format payload hasil ``fetch_derivatives_info()`` dari adapter bursa menjadi satu baris murni."""

    if isinstance(info, str) and info.strip():
        return info.strip()
    if not isinstance(info, dict) or not info:
        return ""

    oi_delta = info.get("oi_delta_4h")
    if not oi_delta:
        prev_oi = info.get("prev_open_interest")
        latest_oi = info.get("latest_open_interest")
        if prev_oi is not None and latest_oi is not None:
            oi_delta = format_oi_delta(prev_oi, latest_oi)
        elif oi_delta_override:
            oi_delta = oi_delta_override

    return format_derivatives_context_line(
        source_label=str(info.get("source_label") or default_label),
        funding_rate=info.get("funding_rate"),
        open_interest=info.get("open_interest"),
        oi_delta_4h=oi_delta,
        mark_price=info.get("mark_price"),
        index_price=info.get("index_price"),
        taker_buy_sell_ratio=info.get("taker_buy_sell_ratio"),
        top_ls_ratio=info.get("top_ls_ratio"),
    )


def _resolve_http_session(
    session: requests.Session | None,
    active_fetcher: Any = None,
) -> requests.Session:
    """Ambil instance requests.Session dari argumen eksplisit, active_fetcher, atau buat baru."""

    if session is not None:
        return session
    if active_fetcher is not None:
        public_session = getattr(active_fetcher, "http_session", None)
        if public_session is not None:
            return public_session
    return requests.Session()


def fetch_derivatives_context(
    config: cfg.Config,
    *,
    active_fetcher: Any = None,
    session: requests.Session | None = None,
    offline_mode: bool = False,
    oi_store: OiSnapshotStore | None = None,
) -> str:
    """Ambil baris konteks derivatif dengan strategi Binance-First melalui adapter bursa."""

    if offline_mode or config.provider not in cfg.CRYPTO_FAILOVER_CHAIN:
        return ""

    try:
        # Jika active_fetcher adalah test double kustom yang menyediakan fetch_derivatives_info()
        if (
            active_fetcher is not None
            and not is_standard_crypto_adapter(active_fetcher)
            and hasattr(active_fetcher, "fetch_derivatives_info")
        ):
            line = format_adapter_derivatives_info(
                active_fetcher.fetch_derivatives_info(),
                default_label=config.provider_label,
            )
            if line:
                return line

        http_session = _resolve_http_session(session, active_fetcher)

        # 1. Coba Binance terlebih dahulu (Binance-First) via DataFetcher adapter
        binance_fetcher = (
            active_fetcher
            if active_fetcher is not None
            and config.provider == cfg.PROVIDER_BINANCE
            and session is None
            and is_standard_crypto_adapter(active_fetcher)
            else build_crypto_source(
                cfg.PROVIDER_BINANCE,
                replace(config, provider=cfg.PROVIDER_BINANCE),
                session=http_session,
                sleep=lambda _: None,
            )
        )
        if binance_fetcher is not None:
            binance_line = format_adapter_derivatives_info(
                binance_fetcher.fetch_derivatives_info(),
                default_label=cfg.provider_label(cfg.PROVIDER_BINANCE),
            )
            if binance_line:
                return binance_line

        # 2. Fallback ke adapter bursa kripto aktif apabila bukan Binance
        if config.provider != cfg.PROVIDER_BINANCE:
            fallback_adapter = (
                active_fetcher
                if active_fetcher is not None
                and session is None
                and is_standard_crypto_adapter(active_fetcher)
                else build_crypto_source(
                    config.provider,
                    config,
                    session=http_session,
                    sleep=lambda _: None,
                )
            )
            if fallback_adapter is not None:
                fallback_info = fallback_adapter.fetch_derivatives_info()
                oi_delta_override: str | None = None
                if (
                    isinstance(fallback_info, dict)
                    and not fallback_info.get("oi_delta_4h")
                    and not (
                        fallback_info.get("prev_open_interest") is not None
                        and fallback_info.get("latest_open_interest") is not None
                    )
                    and fallback_info.get("open_interest") is not None
                ):
                    store = oi_store or DiskOiSnapshotStore()
                    oi_delta_override = store.resolve_delta(
                        config.provider,
                        config.symbol,
                        fallback_info.get("open_interest"),
                    )
                return format_adapter_derivatives_info(
                    fallback_info,
                    default_label=config.provider_label,
                    oi_delta_override=oi_delta_override,
                )
    except Exception:
        return ""

    return ""


def is_btc_symbol(symbol: str) -> bool:
    """Kembalikan True jika simbol ternormalisasi sudah merupakan pasangan BTC."""

    return _normalize_symbol_key(symbol) in _BTC_SYMBOLS


def resolve_default_smt_pair(
    symbol: str,
    *,
    provider: str,
    mt5_symbol_suffix: str = "",
) -> str | None:
    """Petakan simbol utama ke pasangan korelasi positif default sesuai konvensi provider."""

    raw = (symbol or "").strip()
    if not raw:
        return None

    suffix = ""
    core = raw
    if provider == cfg.PROVIDER_MT5:
        core, suffix = _extract_mt5_core_and_suffix(raw, mt5_symbol_suffix)

    base = _normalize_symbol_key(core)
    target = _DEFAULT_SMT_PAIRS.get(base)
    if target is None:
        return None

    if provider == cfg.PROVIDER_MT5:
        return f"{target}{suffix}"
    return cfg.provider_symbol(provider, target)


def is_inverse_smt_symbol(symbol: str, *, explicit_inverse: bool = False) -> bool:
    """Kembalikan True jika simbol korelasi bersifat invers (seperti DXY) atau dipaksa eksplisit."""

    if explicit_inverse:
        return True
    norm = _normalize_symbol_key(symbol)
    return any(norm.startswith(inv) for inv in _INVERSE_SMT_SYMBOLS)


def ssmt_cycle_for_interval(
    interval: str,
) -> Literal["90m", "Daily", "Weekly", "Monthly"] | None:
    if interval == "5m":
        return "90m"
    if interval == "15m":
        return "Daily"
    if interval == "1h":
        return "Weekly"
    if interval == "4h":
        return "Monthly"
    return None


def _summarize_ssmt_results(results: Sequence[SSMTResult], *, checked: bool) -> str:
    if not results:
        return "None" if checked else ""

    kind_rank = {
        "Hidden SSMT": 0,
        "Normal SSMT": 1,
        "PG": 2,
        "PSP": 3,
        "SMT MSS": 4,
        "SMT Fill": 5,
        "PC": 6,
    }
    cycle_rank = {"90m": 0, "Daily": 1, "Weekly": 2, "Monthly": 3, "Crack": 4}
    prioritized = sorted(
        results,
        key=lambda r: (kind_rank.get(r.kind, 7), cycle_rank.get(r.cycle, 5)),
    )
    return "; ".join(r.detail for r in prioritized[:3])


def _parse_smt_peer_spec(raw: str) -> tuple[str, bool]:
    """Pisahkan simbol peer SMT dan prefiks invers per-peer ``!`` (contoh: ``!USDCHF``)."""

    cleaned = (raw or "").strip()
    if cleaned.startswith("!"):
        return cleaned[1:].strip(), True
    return cleaned, False


def _format_smt_peer_spec(symbol: str, *, inverse: bool) -> str:
    """Rakit kembali spesifikasi peer SMT dengan prefiks ``!`` bila invers."""

    return f"!{symbol}" if inverse else symbol


def resolve_smt_peers(
    symbol: str,
    *,
    provider: str,
    mt5_symbol_suffix: str = "",
    smt_pair: str | None = None,
    smt_triad: bool = False,
) -> list[str]:
    """Resolusi daftar pasangan pembanding (1 pasangan default atau Triad 2 pasangan)."""

    explicit = smt_pair.strip() if smt_pair and smt_pair.strip() else None
    if explicit:
        peers: list[str] = []
        for raw_item in explicit.split(","):
            core, is_inv = _parse_smt_peer_spec(raw_item)
            if not core:
                continue
            if provider == cfg.PROVIDER_MT5:
                normalized = core
            elif provider == cfg.PROVIDER_BITUNIX_CFD:
                normalized = cfg.provider_symbol(provider, core)
            else:
                normalized = (
                    cfg.provider_symbol(provider, core)
                    if "/" not in core and "_" not in core
                    else core
                )
            peers.append(_format_smt_peer_spec(normalized, inverse=is_inv))
        return peers[:2]

    if smt_triad:
        raw = (symbol or "").strip()
        suffix = ""
        core = raw
        if provider == cfg.PROVIDER_MT5:
            core, suffix = _extract_mt5_core_and_suffix(raw, mt5_symbol_suffix)
        base = _normalize_symbol_key(core)
        triad = _PROVIDER_DEFAULT_SMT_TRIADS.get(provider, {}).get(
            base
        ) or _DEFAULT_SMT_TRIADS.get(base)
        if triad:
            out: list[str] = []
            for target_spec in triad:
                target, is_inv = _parse_smt_peer_spec(target_spec)
                if provider == cfg.PROVIDER_MT5:
                    normalized = f"{target}{suffix}"
                else:
                    normalized = cfg.provider_symbol(provider, target)
                out.append(_format_smt_peer_spec(normalized, inverse=is_inv))
            return out

    single = resolve_default_smt_pair(
        symbol, provider=provider, mt5_symbol_suffix=mt5_symbol_suffix
    )
    return [single] if single else []


def evaluate_pair_ssmt(
    asset_candles: Sequence[Candle],
    pair_candles: Sequence[Candle],
    *,
    interval: str,
    pair_label: str,
    inverse: bool = False,
    cycle: Literal["90m", "Daily", "Weekly", "Monthly"] | None = None,
) -> list[SSMTResult]:
    """Jalankan evaluasi terpadu Normal/Hidden SSMT dan Cracks in Correlation lanjutan."""

    resolved_cycle = cycle or ssmt_cycle_for_interval(interval)
    if resolved_cycle is None or not asset_candles or not pair_candles:
        return []
    results = detect_sequential_smt(
        asset_candles,
        pair_candles,
        timeframe=interval,
        cycle=resolved_cycle,
        benchmark_label=pair_label,
        inverse=inverse,
    )
    results.extend(
        detect_advanced_smt_cracks(
            asset_candles,
            pair_candles,
            timeframe=interval,
            benchmark_label=pair_label,
            inverse=inverse,
        )
    )
    return results


def compute_offline_smt_context(
    *,
    pair_label: str,
    interval: str,
    asset_candles: Sequence[Candle],
    pair_candles: Sequence[Candle],
    inverse: bool = False,
) -> str:
    """Hitung ringkasan SSMT & Cracks Lanjutan deterministik dari dua deret candle offline."""

    cycle = ssmt_cycle_for_interval(interval)
    if cycle is None or not asset_candles or not pair_candles:
        return ""
    results = evaluate_pair_ssmt(
        asset_candles,
        pair_candles,
        interval=interval,
        pair_label=pair_label,
        inverse=inverse,
        cycle=cycle,
    )
    summary = _summarize_ssmt_results(results, checked=True)
    inv_suffix = " · Invers" if inverse else ""
    return f"- **Korelasi SSMT (vs {pair_label} · Offline CSV{inv_suffix}):** {summary}"


def _compute_ssmt_summary(
    btc_config: cfg.Config,
    btc_fetcher: Any,
    *,
    btc_htf_raw: Sequence[Candle] | None = None,
    btc_mtf_raw: Sequence[Candle],
    asset_htf_raw: Sequence[Candle] | None = None,
    asset_mtf_raw: Sequence[Candle] | None,
    asset_ltf_raw: Sequence[Candle] | None,
) -> str:
    """Hitung ringkasan Normal/Hidden SSMT antara aset utama dan BTCUSDT secara fail-open."""

    if asset_htf_raw is None and asset_mtf_raw is None and asset_ltf_raw is None:
        return ""

    results: list[SSMTResult] = []
    checked = False

    tier_specs: tuple[
        tuple[str, Sequence[Candle] | None, Sequence[Candle] | None, bool], ...
    ] = (
        (btc_config.htf_interval, asset_htf_raw, btc_htf_raw, False),
        (btc_config.mtf_interval, asset_mtf_raw, btc_mtf_raw, False),
        (btc_config.ltf_interval, asset_ltf_raw, None, True),
    )
    for interval, asset_raw, preloaded_btc_raw, fetch_from_fetcher in tier_specs:
        if asset_raw is None:
            continue
        cycle = ssmt_cycle_for_interval(interval)
        if cycle is None:
            continue
        if not fetch_from_fetcher and preloaded_btc_raw is None:
            continue
        try:
            btc_raw = (
                btc_fetcher.fetch_klines(interval, btc_config.ltf_fetch_limit)
                if fetch_from_fetcher
                else preloaded_btc_raw
            )
            if btc_raw is None:
                continue
            checked = True
            results.extend(
                evaluate_pair_ssmt(
                    asset_raw,
                    btc_raw,
                    interval=interval,
                    pair_label="BTC",
                    cycle=cycle,
                )
            )
        except Exception:
            pass

    return _summarize_ssmt_results(results, checked=checked)


def build_btc_benchmark_from_fetcher(
    btc_config: cfg.Config,
    btc_fetcher: Any,
    *,
    source_label: str,
    asset_htf_raw: Sequence[Candle] | None = None,
    asset_mtf_raw: Sequence[Candle] | None = None,
    asset_ltf_raw: Sequence[Candle] | None = None,
) -> str:
    """Ambil candle HTF & MTF serta harga terkini BTCUSDT dari ``btc_fetcher`` dan rakit baris benchmark."""

    htf_raw = btc_fetcher.fetch_klines(
        btc_config.htf_interval, btc_config.htf_fetch_limit
    )
    mtf_raw = btc_fetcher.fetch_klines(
        btc_config.mtf_interval, btc_config.mtf_fetch_limit
    )
    btc_price = btc_fetcher.fetch_current_price()

    htf_analysis, _, _ = analyze(
        htf_raw,
        timeframe=btc_config.htf_interval,
        requested=btc_config.htf_candles,
        current_price=btc_price,
        config=btc_config,
    )
    mtf_analysis, _, _ = analyze(
        mtf_raw,
        timeframe=btc_config.mtf_interval,
        requested=btc_config.mtf_candles,
        current_price=btc_price,
        config=btc_config,
    )

    highs = [s for s in htf_analysis.swings if s.type is SwingType.HIGH]
    lows = [s for s in htf_analysis.swings if s.type is SwingType.LOW]
    recent_high = highs[-1] if highs else htf_analysis.swing_high
    recent_low = lows[-1] if lows else htf_analysis.swing_low
    high_status = recent_high.status if highs else htf_analysis.swing_high_status
    low_status = recent_low.status if lows else htf_analysis.swing_low_status

    ssmt_summary = _compute_ssmt_summary(
        btc_config,
        btc_fetcher,
        btc_htf_raw=htf_raw,
        btc_mtf_raw=mtf_raw,
        asset_htf_raw=asset_htf_raw,
        asset_mtf_raw=asset_mtf_raw,
        asset_ltf_raw=asset_ltf_raw,
    )

    return format_btc_benchmark_line(
        source_label=source_label,
        btc_price=btc_price,
        htf_label=btc_config.htf_interval_label,
        htf_structure=htf_analysis.structure_class.value,
        htf_recent_high=recent_high.price,
        htf_high_status=high_status,
        htf_recent_low=recent_low.price,
        htf_low_status=low_status,
        mtf_label=btc_config.mtf_interval_label,
        mtf_structure=mtf_analysis.structure_class.value,
        price_format=btc_config.price_format,
        ssmt_summary=ssmt_summary,
    )


def fetch_btc_benchmark_context(
    config: cfg.Config,
    *,
    active_fetcher: Any = None,
    session: requests.Session | None = None,
    offline_mode: bool = False,
    asset_htf_raw: Sequence[Candle] | None = None,
    asset_mtf_raw: Sequence[Candle] | None = None,
    asset_ltf_raw: Sequence[Candle] | None = None,
) -> str:
    """Ambil baris acuan struktur BTCUSDT untuk deteksi SMT Divergence pada altcoin."""

    if (
        offline_mode
        or config.provider not in cfg.CRYPTO_FAILOVER_CHAIN
        or is_btc_symbol(config.symbol)
    ):
        return ""

    try:
        if active_fetcher is not None and hasattr(
            active_fetcher, "fetch_btc_benchmark_info"
        ):
            custom_info = active_fetcher.fetch_btc_benchmark_info()
            if isinstance(custom_info, str) and custom_info.strip():
                return custom_info.strip()
            if isinstance(custom_info, dict):
                line = format_btc_benchmark_line(
                    source_label=str(
                        custom_info.get("source_label") or config.provider_label
                    ),
                    btc_price=custom_info.get("btc_price"),
                    htf_label=str(
                        custom_info.get("htf_label") or config.htf_interval_label
                    ),
                    htf_structure=str(custom_info.get("htf_structure") or ""),
                    htf_recent_high=custom_info.get("htf_recent_high"),
                    htf_high_status=str(
                        custom_info.get("htf_high_status") or "untested"
                    ),
                    htf_recent_low=custom_info.get("htf_recent_low"),
                    htf_low_status=str(
                        custom_info.get("htf_low_status") or "untested"
                    ),
                    mtf_label=str(
                        custom_info.get("mtf_label") or config.mtf_interval_label
                    ),
                    mtf_structure=str(custom_info.get("mtf_structure") or ""),
                )
                if line:
                    return line

        http_session = _resolve_http_session(session, active_fetcher)

        clock_attr = getattr(active_fetcher, "clock", None) if active_fetcher is not None else None
        now_fn = clock_attr if callable(clock_attr) else None

        btc_config = replace(
            config,
            symbol="BTCUSDT",
            price_format=cfg.PriceFormat(tick_decimals=2),
            retry_max=1,
        )

        # 1. Coba Binance terlebih dahulu (Binance-First)
        try:
            binance_cfg = replace(btc_config, provider=cfg.PROVIDER_BINANCE)
            if (
                active_fetcher is not None
                and config.provider == cfg.PROVIDER_BINANCE
                and hasattr(active_fetcher, "with_config")
            ):
                binance_fetcher = active_fetcher.with_config(
                    binance_cfg,
                    session=http_session,
                    sleep=lambda _: None,
                )
            else:
                binance_fetcher = build_crypto_source(
                    cfg.PROVIDER_BINANCE,
                    binance_cfg,
                    session=http_session,
                    sleep=lambda _: None,
                    now=now_fn,
                )
            if binance_fetcher is not None:
                line = build_btc_benchmark_from_fetcher(
                    binance_cfg,
                    binance_fetcher,
                    source_label=cfg.provider_label(cfg.PROVIDER_BINANCE),
                    asset_htf_raw=asset_htf_raw,
                    asset_mtf_raw=asset_mtf_raw,
                    asset_ltf_raw=asset_ltf_raw,
                )
                if line:
                    return line
        except Exception:
            pass

        # 2. Fallback ke penyedia kripto aktif apabila bukan Binance
        if config.provider == cfg.PROVIDER_BINANCE:
            return ""
        if active_fetcher is not None and hasattr(active_fetcher, "with_config"):
            fallback_fetcher = active_fetcher.with_config(
                btc_config,
                session=http_session,
                sleep=lambda _: None,
            )
        else:
            fallback_fetcher = build_crypto_source(
                config.provider,
                btc_config,
                session=http_session,
                sleep=lambda _: None,
                now=now_fn,
            )
        if fallback_fetcher is None:
            return ""

        return build_btc_benchmark_from_fetcher(
            btc_config,
            fallback_fetcher,
            source_label=cfg.provider_label(config.provider),
            asset_htf_raw=asset_htf_raw,
            asset_mtf_raw=asset_mtf_raw,
            asset_ltf_raw=asset_ltf_raw,
        )
    except Exception:
        return ""


def _build_pair_fetcher(
    pair_config: cfg.Config,
    *,
    active_fetcher: Any,
    session: requests.Session | None,
) -> Any:
    """Bangun adapter sumber data untuk simbol pasangan korelasi lewat cloning seam."""

    http_session = _resolve_http_session(session, active_fetcher)

    if active_fetcher is not None and hasattr(active_fetcher, "with_config"):
        # Untuk adapter crypto, nonaktifkan sleep retry agar pengayaan SSMT tetap fail-open.
        sleep_fn = (
            (lambda _: None)
            if pair_config.provider in cfg.CRYPTO_FAILOVER_CHAIN
            else None
        )
        return active_fetcher.with_config(
            pair_config,
            session=http_session,
            sleep=sleep_fn,
        )

    if pair_config.provider in cfg.CRYPTO_FAILOVER_CHAIN:
        return build_crypto_source(
            pair_config.provider,
            pair_config,
            session=http_session,
            sleep=lambda _: None,
        )
    return None


def fetch_smt_correlation_context(
    config: cfg.Config,
    *,
    active_fetcher: Any = None,
    asset_htf_raw: Sequence[Candle] | None = None,
    asset_mtf_raw: Sequence[Candle] | None = None,
    asset_ltf_raw: Sequence[Candle] | None = None,
    smt_pair: str | None = None,
    smt_inverse: bool = False,
    smt_triad: bool = False,
    no_smt: bool = False,
    offline_mode: bool = False,
    mt5_symbol_suffix: str = "",
    session: requests.Session | None = None,
    warn_callback: Callable[[str], None] | None = None,
) -> str:
    """Ambil ringkasan korelasi SSMT & Cracks Lanjutan (1-on-1 atau Triad 3-Aset, fail-open)."""

    if offline_mode or no_smt:
        return ""

    explicit_pair = smt_pair.strip() if smt_pair and smt_pair.strip() else None

    # Twelve Data free tier terbatas (8 req/menit) -> hanya opt-in via --smt-pair / --smt-triad
    if config.provider == cfg.PROVIDER_TWELVEDATA and not explicit_pair and not smt_triad:
        return ""

    # Altcoin tanpa override dan tanpa triad sudah ditangani fetch_btc_benchmark_context
    if (
        config.provider in cfg.CRYPTO_FAILOVER_CHAIN
        and not is_btc_symbol(config.symbol)
        and not smt_triad
    ):
        if not explicit_pair or is_btc_symbol(_parse_smt_peer_spec(explicit_pair)[0]):
            return ""

    raw_peers = resolve_smt_peers(
        config.symbol,
        provider=config.provider,
        mt5_symbol_suffix=mt5_symbol_suffix,
        smt_pair=explicit_pair,
        smt_triad=smt_triad,
    )
    resolved_self_key = _normalize_symbol_key(
        cfg.provider_symbol(config.provider, config.symbol)
        if config.provider != cfg.PROVIDER_MT5
        else config.symbol
    )
    parsed_peers = [
        (peer_sym, is_inv)
        for peer_sym, is_inv in (_parse_smt_peer_spec(p) for p in raw_peers)
        if peer_sym and _normalize_symbol_key(peer_sym) != resolved_self_key
    ]
    if not parsed_peers:
        return ""
    any_per_peer_inverse = any(is_inv for _, is_inv in parsed_peers)

    # Pilih timeframe sync (LTF / MTF / HTF) yang cocok dengan siklus QT (termasuk 4H Monthly SSMT)
    sync_tasks: list[
        tuple[str, Literal["90m", "Daily", "Weekly", "Monthly"], Sequence[Candle], int]
    ] = []
    seen_intervals: set[str] = set()
    for interval, raw_series, fetch_limit in (
        (config.ltf_interval, asset_ltf_raw, config.ltf_fetch_limit),
        (config.mtf_interval, asset_mtf_raw, config.mtf_fetch_limit),
        (config.htf_interval, asset_htf_raw, config.htf_fetch_limit),
    ):
        if raw_series is None or interval in seen_intervals:
            continue
        cycle = ssmt_cycle_for_interval(interval)
        if cycle is not None:
            sync_tasks.append((interval, cycle, raw_series, fetch_limit))
            seen_intervals.add(interval)

    if not sync_tasks:
        return ""

    try:
        all_results: list[SSMTResult] = []
        peer_labels: list[str] = []
        cracked_peers = 0
        checked_peers = 0

        _, effective_mt5_suffix = (
            _extract_mt5_core_and_suffix(config.symbol, mt5_symbol_suffix)
            if config.provider == cfg.PROVIDER_MT5
            else ("", "")
        )

        for peer_symbol, peer_explicit_inverse in parsed_peers:
            pair_fetcher: Any = None
            pair_display = peer_symbol

            if config.provider == cfg.PROVIDER_MT5:
                candidates = build_mt5_symbol_candidates(
                    peer_symbol, suffix=effective_mt5_suffix
                )
                for candidate in candidates:
                    cand_config = replace(config, symbol=candidate, retry_max=1)
                    cand_fetcher = _build_pair_fetcher(
                        cand_config,
                        active_fetcher=active_fetcher,
                        session=session,
                    )
                    if cand_fetcher is None:
                        continue
                    if hasattr(cand_fetcher, "validate_symbol"):
                        try:
                            meta = cand_fetcher.validate_symbol()
                            pair_display = str(getattr(meta, "symbol", "") or candidate)
                            pair_fetcher = cand_fetcher
                            break
                        except Exception:
                            continue
                    pair_display = candidate
                    pair_fetcher = cand_fetcher
                    break

                if pair_fetcher is None:
                    if warn_callback is not None:
                        tried = ", ".join(candidates)
                        warn_callback(
                            f"SMT peer MT5 '{peer_symbol}' tidak ditemukan "
                            f"(kandidat dicoba: {tried}); evaluasi dilanjutkan "
                            f"dengan peer lain yang tersedia."
                        )
                    continue
            else:
                pair_config = replace(config, symbol=peer_symbol, retry_max=1)
                pair_fetcher = _build_pair_fetcher(
                    pair_config,
                    active_fetcher=active_fetcher,
                    session=session,
                )
                if pair_fetcher is None:
                    continue
                if (
                    config.provider == cfg.PROVIDER_BITUNIX_CFD
                    and hasattr(pair_fetcher, "validate_symbol")
                ):
                    try:
                        meta = pair_fetcher.validate_symbol()
                        pair_display = str(getattr(meta, "symbol", "") or peer_symbol)
                    except SymbolNotFoundError:
                        if warn_callback is not None:
                            base_sym = _normalize_symbol_key(config.symbol)
                            fallback_triad = _PROVIDER_DEFAULT_SMT_TRIADS.get(
                                cfg.PROVIDER_BITUNIX_CFD, {}
                            ).get(base_sym)
                            if (
                                _normalize_symbol_key(peer_symbol) == "DXY"
                                and fallback_triad
                            ):
                                hint = (
                                    f" Saran triad penuh: --smt-pair {','.join(fallback_triad)}."
                                )
                            else:
                                hint = ""
                            warn_callback(
                                f"SMT peer Bitunix CFD '{peer_symbol}' tidak tersedia; "
                                f"evaluasi dilanjutkan dengan peer lain yang tersedia.{hint}"
                            )
                        continue
                    except Exception as exc:
                        if warn_callback is not None:
                            warn_callback(
                                f"Gagal memvalidasi SMT peer Bitunix CFD '{peer_symbol}' ({exc}); "
                                f"evaluasi dilanjutkan dengan peer lain yang tersedia."
                            )
                        continue

            inverse_mode = is_inverse_smt_symbol(
                pair_display,
                explicit_inverse=(
                    peer_explicit_inverse
                    or (smt_inverse and not any_per_peer_inverse)
                ),
            )
            peer_results: list[SSMTResult] = []
            peer_checked = False
            for interval, cycle, asset_raw, fetch_limit in sync_tasks:
                try:
                    pair_raw = pair_fetcher.fetch_klines(interval, fetch_limit)
                    peer_checked = True
                    peer_results.extend(
                        evaluate_pair_ssmt(
                            asset_raw,
                            pair_raw,
                            interval=interval,
                            pair_label=pair_display,
                            inverse=inverse_mode,
                            cycle=cycle,
                        )
                    )
                except Exception:
                    continue

            if peer_checked:
                checked_peers += 1
                label_item = f"{pair_display} [Invers]" if inverse_mode else pair_display
                peer_labels.append(label_item)
                if peer_results:
                    cracked_peers += 1
                    all_results.extend(peer_results)

        if checked_peers == 0:
            return ""

        summary = _summarize_ssmt_results(all_results, checked=True)
        peers_str = " + ".join(peer_labels)
        if len(peer_labels) >= 2:
            return (
                f"- **Korelasi Triad ({peers_str} · {config.provider_label} | "
                f"{cracked_peers}/{checked_peers} konfirmasi crack):** {summary}"
            )
        return f"- **Korelasi SSMT (vs {peers_str} · {config.provider_label}):** {summary}"
    except Exception:
        return ""
