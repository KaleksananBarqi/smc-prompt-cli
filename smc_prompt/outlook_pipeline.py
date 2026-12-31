"""Pipeline khusus mode Market Outlook (2-tier, multi-simbol, tanpa setup eksekusi).

Mengenkapsulasi:
  1. Akuisisi multi-simbol (basket / tunggal / daftar kustom maks 5 simbol)
     hanya untuk 2 timeframe (HTF dan MTF) dengan *fetch window* penuh (90/186)
     dan *graceful degradation* per simbol.
  2. Ekstraksi konteks QT dari simbol jangkar dan deteksi SSMT lintas simbol
     di dalam basket secara lokal tanpa panggilan HTTP tambahan.
  3. Rendering template ``outlook_payload_only.j2`` atau ``outlook_compact.j2``
     dengan jendela CSV ramping (``HTF=6c``, ``MTF=10c``).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
from importlib import resources
from typing import Any, Callable, Sequence

from jinja2 import Environment, StrictUndefined, TemplateError

from . import config as cfg
from .errors import ConfigError, NetworkError, SmcPromptError
from .market_acquisition import SourceFactory
from .market_context import fetch_derivatives_context, ssmt_cycle_for_interval
from .models import Candle, TimeframeAnalysis
from .ny_session import fmt_session_killzone
from .outlook_state import (
    find_symbol_state,
    load_outlook_state_json,
    resolve_symbol_state,
)
from .provider_base import extract_tick_size
from .provider_factory import build_provider_fetcher
from .qt_bridge import QtBridgeState, resolve_qt_context_and_bridge
from .qt_context import extract_qt_price_context
from .request import RunRequest
from .ssmt_detector import detect_sequential_smt
from .structure_analyzer import analyze, atr_pct_of_price
from .template_renderer import (
    TEMPLATE_DIR,
    TEMPLATE_PACKAGE,
    _build_timeframe_payload,
    _tidy,
)

OUTLOOK_PAYLOAD_ONLY_TEMPLATE = "outlook_payload_only.j2"
OUTLOOK_COMPACT_TEMPLATE = "outlook_compact.j2"

_OUTLOOK_TEMPLATES_BY_MODE: dict[str, str] = {
    cfg.PROMPT_MODE_PAYLOAD_ONLY: OUTLOOK_PAYLOAD_ONLY_TEMPLATE,
    cfg.PROMPT_MODE_COMPACT: OUTLOOK_COMPACT_TEMPLATE,
}

#: Pasangan FX yang berkorelasi negatif satu sama lain pada evaluasi SSMT lokal.
_INVERSE_BASKET_PAIRS: frozenset[frozenset[str]] = frozenset(
    {
        frozenset({"EURUSD", "USDCHF"}),
        frozenset({"GBPUSD", "USDCHF"}),
    }
)


@dataclass(frozen=True)
class OutlookSymbolSnapshot:
    """Hasil akuisisi & analisis 2-tier untuk satu simbol di dalam basket Outlook."""

    symbol: str
    provider: str
    provider_label: str
    price_format: cfg.PriceFormat
    volume_available: bool
    current_price: Decimal
    htf_analysis: TimeframeAnalysis
    mtf_analysis: TimeframeAnalysis
    htf_table: tuple[Candle, ...]
    mtf_table: tuple[Candle, ...]
    htf_raw: tuple[Candle, ...]
    mtf_raw: tuple[Candle, ...]
    derivatives_line: str = ""
    prior_state_block: str = ""


@dataclass(frozen=True)
class OutlookBasketSnapshot:
    """Snapshot lengkap satu eksekusi Market Outlook (berhasil + parsial gagal)."""

    target: cfg.OutlookTargetSpec
    horizon: str
    htf_interval: str
    mtf_interval: str
    htf_render_candles: int
    mtf_render_candles: int
    generated_at: datetime
    provider_label: str
    symbols: tuple[OutlookSymbolSnapshot, ...]
    failed_symbols: tuple[tuple[str, str], ...]
    qt_context_block: str
    basket_smt_block: str
    warnings: tuple[str, ...]
    exported_qt_paths: tuple[str, ...] = ()


@lru_cache(maxsize=2)
def _load_outlook_template(prompt_mode: str) -> str:
    """Baca template Jinja mode Outlook sekali per proses."""

    mode = cfg.normalize_prompt_mode(prompt_mode)
    template_name = _OUTLOOK_TEMPLATES_BY_MODE.get(mode)
    if template_name is None:
        raise ConfigError(
            "Mode Market Outlook (--outlook) hanya mendukung --prompt-mode "
            f"payload-only (default) atau compact (got '{prompt_mode}')."
        )
    try:
        asset = resources.files(TEMPLATE_PACKAGE).joinpath(
            TEMPLATE_DIR, template_name
        )
        return asset.read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError) as exc:  # pragma: no cover
        raise SmcPromptError(f"Outlook template asset not found ({exc}).")


def _build_basket_candidates(config: cfg.Config, *, no_fallback: bool) -> list[str]:
    """Tentukan urutan kandidat provider untuk satu simbol Outlook."""

    if no_fallback or config.provider not in cfg.CRYPTO_FAILOVER_CHAIN:
        return [config.provider]
    start_idx = cfg.CRYPTO_FAILOVER_CHAIN.index(config.provider)
    return list(cfg.CRYPTO_FAILOVER_CHAIN[start_idx:])


def _acquire_single_outlook_symbol(
    symbol: str,
    base_config: cfg.Config,
    *,
    request: RunRequest,
    factory: SourceFactory,
    status_callback: Callable[[str], None] | None = None,
    warn_callback: Callable[[str], None] | None = None,
    fetch_derivatives: bool = False,
) -> tuple[OutlookSymbolSnapshot, datetime | None, list[str]]:
    """Tarik 2 timeframe (HTF & MTF) untuk satu simbol beserta analisis struktur."""

    candidates = _build_basket_candidates(
        base_config, no_fallback=request.no_fallback
    )
    local_warnings: list[str] = []
    last_exc: Exception | None = None
    creds = request.credentials

    for idx, candidate_provider in enumerate(candidates):
        is_fallback = candidate_provider != base_config.provider
        sym_config = replace(
            base_config,
            symbol=symbol,
            provider=candidate_provider,
            volume_available=(
                candidate_provider in (*cfg.CRYPTO_FAILOVER_CHAIN, cfg.PROVIDER_MT5)
            ),
        )

        # Validasi kompatibilitas interval HTF dan MTF pada kandidat provider.
        unsupported: str | None = None
        for intv in (sym_config.htf_interval, sym_config.mtf_interval):
            try:
                cfg.provider_interval(candidate_provider, intv)
            except ConfigError:
                unsupported = intv
                break
        if unsupported is not None:
            if is_fallback and idx + 1 < len(candidates):
                continue
            raise ConfigError(
                f"Provider '{cfg.provider_label(candidate_provider)}' does not support the "
                f"interval '{unsupported}'."
            )

        fetcher = factory(
            candidate_provider,
            sym_config,
            offline_mode=False,
            offline_htf=None,
            offline_mtf=None,
            offline_ltf=None,
            key=creds.twelvedata_key,
            token=creds.oanda_token,
            account_id=creds.oanda_account_id,
            oanda_env=creds.oanda_env,
            mt5_files_dir=creds.mt5_files_dir,
            mt5_symbol_suffix=creds.mt5_symbol_suffix,
            mt5_timeout_seconds=creds.mt5_timeout_seconds,
            status_callback=status_callback,
        )

        try:
            symbol_entry = fetcher.validate_symbol()
            tick_size = extract_tick_size(symbol_entry)
            sym_config = replace(
                sym_config,
                price_format=cfg.PriceFormat(cfg.decimals_from_tick_size(tick_size)),
            )

            server_time: datetime | None = None
            try:
                server_time = fetcher.fetch_server_time()
            except NetworkError as exc:
                msg = (
                    f"{sym_config.provider_label} server time unavailable ({exc}); "
                    f"falling back to host clock."
                )
                local_warnings.append(msg)
                if warn_callback is not None:
                    warn_callback(msg)
            if server_time is not None:
                fetcher = fetcher.with_now(server_time)

            htf_raw = list(
                fetcher.fetch_klines(sym_config.htf_interval, sym_config.htf_fetch_limit)
            )
            mtf_raw = list(
                fetcher.fetch_klines(sym_config.mtf_interval, sym_config.mtf_fetch_limit)
            )
            mtf_closed = [c for c in mtf_raw if c.is_closed]
            ref_candle = mtf_closed[-1] if mtf_closed else None
            current_price = fetcher.fetch_current_price(
                reference_candle=ref_candle, tolerance=None
            )

            htf_res, htf_table, _ = analyze(
                htf_raw,
                timeframe=sym_config.htf_interval,
                requested=sym_config.htf_candles,
                current_price=current_price,
                config=sym_config,
            )
            mtf_res, mtf_table, _ = analyze(
                mtf_raw,
                timeframe=sym_config.mtf_interval,
                requested=sym_config.mtf_candles,
                current_price=current_price,
                config=sym_config,
            )

            deriv_line = ""
            if fetch_derivatives and candidate_provider in cfg.CRYPTO_FAILOVER_CHAIN:
                try:
                    deriv_line = fetch_derivatives_context(
                        sym_config,
                        active_fetcher=fetcher,
                        offline_mode=False,
                    )
                except Exception:
                    deriv_line = ""

            if is_fallback:
                fb_msg = (
                    f"{symbol}: beralih otomatis dari {cfg.provider_label(base_config.provider)} "
                    f"ke {cfg.provider_label(candidate_provider)}."
                )
                local_warnings.append(fb_msg)

            snapshot = OutlookSymbolSnapshot(
                symbol=symbol,
                provider=candidate_provider,
                provider_label=sym_config.provider_label,
                price_format=sym_config.price_format,
                volume_available=sym_config.volume_available,
                current_price=current_price,
                htf_analysis=htf_res,
                mtf_analysis=mtf_res,
                htf_table=tuple(htf_table),
                mtf_table=tuple(mtf_table),
                htf_raw=tuple(htf_raw),
                mtf_raw=tuple(mtf_raw),
                derivatives_line=deriv_line,
            )
            return snapshot, server_time, local_warnings
        except NetworkError as exc:
            last_exc = exc
            if idx + 1 < len(candidates):
                continue
            raise

    if last_exc is not None:
        raise last_exc
    raise NetworkError(f"Tidak dapat menghubungi provider untuk {symbol}.")


def _is_inverse_pair(sym_a: str, sym_b: str) -> bool:
    """Kembalikan True jika kedua simbol berkorelasi terbalik pada basket FX."""

    return frozenset({sym_a.upper(), sym_b.upper()}) in _INVERSE_BASKET_PAIRS


def _compute_basket_smt_block(
    snapshots: Sequence[OutlookSymbolSnapshot],
    *,
    htf_interval: str,
    mtf_interval: str,
) -> str:
    """Evaluasi SSMT lintas simbol di dalam basket tanpa fetch HTTP ekstra."""

    if len(snapshots) < 2:
        return ""

    anchor = snapshots[0]
    mtf_cycle = ssmt_cycle_for_interval(mtf_interval)
    htf_cycle = ssmt_cycle_for_interval(htf_interval)
    if mtf_cycle is not None:
        cycle = mtf_cycle
        tf_label = cfg.interval_label(mtf_interval)
        anchor_candles = anchor.mtf_raw
        use_mtf = True
    elif htf_cycle is not None:
        cycle = htf_cycle
        tf_label = cfg.interval_label(htf_interval)
        anchor_candles = anchor.htf_raw
        use_mtf = False
    else:
        return ""

    findings: list[str] = []
    for peer in snapshots[1:]:
        peer_candles = peer.mtf_raw if use_mtf else peer.htf_raw
        inverse = _is_inverse_pair(anchor.symbol, peer.symbol)
        results = detect_sequential_smt(
            anchor_candles,
            peer_candles,
            timeframe=tf_label,
            cycle=cycle,
            benchmark_label=peer.symbol,
            inverse=inverse,
        )
        inv_tag = " [Invers]" if inverse else ""
        if results:
            for item in results[-2:]:
                findings.append(
                    f"  - {anchor.symbol} vs {peer.symbol}{inv_tag}: "
                    f"{item.kind} {item.direction} ({item.detail})"
                )
        else:
            findings.append(
                f"  - {anchor.symbol} vs {peer.symbol}{inv_tag}: tidak ada SSMT aktif ({cycle}, {tf_label})"
            )

    if not findings:
        return ""
    header = f"- Cross-Asset SSMT Basket (jangkar {anchor.symbol}, {cycle} @ {tf_label}):"
    return "\n".join([header, *findings])


def acquire_outlook_basket(
    target_spec: cfg.OutlookTargetSpec,
    config: cfg.Config,
    *,
    request: RunRequest,
    horizon: str,
    loaded_qt_bridge: QtBridgeState | None = None,
    qt_bridge_load_warnings: Sequence[str] = (),
    source_factory: SourceFactory | None = None,
    status_callback: Callable[[str], None] | None = None,
    warn_callback: Callable[[str], None] | None = None,
    info_callback: Callable[[str], None] | None = None,
) -> OutlookBasketSnapshot:
    """Akuisisi seluruh simbol pada basket Outlook dengan *graceful degradation*."""

    factory = source_factory or build_provider_fetcher
    warnings: list[str] = []
    failed_symbols: list[tuple[str, str]] = []
    successful: list[OutlookSymbolSnapshot] = []
    exported_qt_paths: list[str] = []
    server_times: list[datetime] = []
    last_error: Exception | None = None

    wants_deriv = (
        target_spec.asset_class == "CRYPTO_PERP"
        or config.provider in cfg.CRYPTO_FAILOVER_CHAIN
    )

    for sym in target_spec.symbols:
        if status_callback is not None:
            status_callback(
                f"[*] Outlook: mengambil {sym} ({config.htf_interval}/{config.mtf_interval})..."
            )
        try:
            snap, s_time, sym_warns = _acquire_single_outlook_symbol(
                sym,
                config,
                request=request,
                factory=factory,
                status_callback=status_callback,
                warn_callback=warn_callback,
                fetch_derivatives=(wants_deriv and len(successful) == 0),
            )
            successful.append(snap)
            if s_time is not None:
                server_times.append(s_time)
            warnings.extend(sym_warns)
        except Exception as exc:
            last_error = exc
            reason = str(exc) or type(exc).__name__
            failed_symbols.append((sym, reason))
            warn_msg = f"Simbol Outlook '{sym}' gagal diambil ({reason}); dilewati."
            warnings.append(warn_msg)
            if warn_callback is not None:
                warn_callback(warn_msg)

    if not successful:
        if last_error is not None:
            raise last_error
        raise ConfigError(
            f"Seluruh simbol pada target Outlook '{target_spec.label}' gagal diambil."
        )

    generated_at = server_times[0] if server_times else datetime.now(timezone.utc)
    anchor = successful[0]

    # Integrasi read-only state kejadian level dari Outlook sebelumnya (--outlook-state).
    if request.outlook_state:
        loaded_state, load_warns = load_outlook_state_json(
            request.outlook_state,
            now_utc=generated_at,
            expected_horizon=horizon,
        )
        for st_warn in load_warns:
            warnings.append(st_warn)
            if warn_callback is not None:
                warn_callback(st_warn)
        if loaded_state is not None:
            matched_count = 0
            enriched: list[OutlookSymbolSnapshot] = []
            for snap in successful:
                if find_symbol_state(loaded_state, snap.symbol) is not None:
                    matched_count += 1
                state_block, state_warns = resolve_symbol_state(
                    loaded_state,
                    snap.symbol,
                    current_price=snap.current_price,
                    price_format=snap.price_format,
                )
                for st_warn in state_warns:
                    warnings.append(st_warn)
                    if warn_callback is not None:
                        warn_callback(st_warn)
                enriched.append(
                    replace(snap, prior_state_block=state_block)
                    if state_block
                    else snap
                )
            successful = enriched
            if matched_count == 0:
                no_match_msg = (
                    f"Tidak ada simbol pada basket '{target_spec.label}' yang cocok "
                    f"dengan isi outlook state '{request.outlook_state}'."
                )
                warnings.append(no_match_msg)
                if warn_callback is not None:
                    warn_callback(no_match_msg)

    # Konteks Quarterly Theory dari simbol jangkar pertama.
    qt_context_block = ""
    htf_closed = [c for c in anchor.htf_raw if c.is_closed]
    mtf_closed = [c for c in anchor.mtf_raw if c.is_closed]
    try:
        qt_ctx = extract_qt_price_context(
            generated_at,
            current_price=anchor.current_price,
            htf_candles=htf_closed,
            mtf_candles=mtf_closed,
            ltf_candles=mtf_closed,
            htf_interval=config.htf_interval,
            mtf_interval=config.mtf_interval,
            ltf_interval=config.mtf_interval,
            htf_atr=anchor.htf_analysis.atr,
            mtf_turtle_soup=anchor.mtf_analysis.turtle_soup_signal,
            ltf_turtle_soup=None,
            local_tz=request.local_tz,
        )
        _, qt_context_block, bridge_warns, exported_path = resolve_qt_context_and_bridge(
            qt_ctx,
            loaded_bridge=loaded_qt_bridge,
            load_warnings=qt_bridge_load_warnings,
            export_qt_json=request.export_qt_json,
            symbol=anchor.symbol,
            timeframe=config.mtf_interval,
            current_price=anchor.current_price,
            price_format=anchor.price_format,
            htf_atr=anchor.htf_analysis.atr,
        )
        if exported_path is not None:
            exported_qt_paths.append(str(exported_path))
            if info_callback is not None:
                info_callback(f"QT JSON state exported to {exported_path}.")
        for b_warn in bridge_warns:
            warnings.append(b_warn)
            if warn_callback is not None:
                warn_callback(b_warn)
    except Exception:
        qt_context_block = ""

    basket_smt_block = ""
    if not request.no_smt and len(successful) >= 2:
        try:
            basket_smt_block = _compute_basket_smt_block(
                successful,
                htf_interval=config.htf_interval,
                mtf_interval=config.mtf_interval,
            )
        except Exception:
            basket_smt_block = ""

    htf_render = config.htf_candles if config.full_candles else config.htf_render_candles
    mtf_render = config.mtf_candles if config.full_candles else config.mtf_render_candles

    return OutlookBasketSnapshot(
        target=target_spec,
        horizon=horizon,
        htf_interval=config.htf_interval,
        mtf_interval=config.mtf_interval,
        htf_render_candles=htf_render,
        mtf_render_candles=mtf_render,
        generated_at=generated_at,
        provider_label=anchor.provider_label,
        symbols=tuple(successful),
        failed_symbols=tuple(failed_symbols),
        qt_context_block=qt_context_block,
        basket_smt_block=basket_smt_block,
        warnings=tuple(warnings),
        exported_qt_paths=tuple(exported_qt_paths),
    )


def render_outlook_prompt(
    snapshot: OutlookBasketSnapshot,
    config: cfg.Config,
) -> str:
    """Render payload Market Outlook (``payload-only`` atau ``compact``) tanpa blok LTF."""

    mode = cfg.normalize_prompt_mode(config.prompt_mode)
    template_text = _load_outlook_template(mode)

    symbol_contexts: list[dict[str, Any]] = []
    for item in snapshot.symbols:
        sym_cfg = replace(
            config,
            symbol=item.symbol,
            provider=item.provider,
            price_format=item.price_format,
            volume_available=item.volume_available,
            htf_render_candles=snapshot.htf_render_candles,
            mtf_render_candles=snapshot.mtf_render_candles,
        )
        htf_payload = _build_timeframe_payload(
            "HTF",
            item.htf_analysis,
            item.htf_table,
            interval_label=cfg.interval_label(snapshot.htf_interval),
            is_daily=not cfg.is_intraday_interval(snapshot.htf_interval),
            render_candle_count=snapshot.htf_render_candles,
            current_price=item.current_price,
            config=sym_cfg,
            filter_poi_distance=False,
        )
        mtf_payload = _build_timeframe_payload(
            "MTF",
            item.mtf_analysis,
            item.mtf_table,
            interval_label=cfg.interval_label(snapshot.mtf_interval),
            is_daily=not cfg.is_intraday_interval(snapshot.mtf_interval),
            render_candle_count=snapshot.mtf_render_candles,
            current_price=item.current_price,
            config=sym_cfg,
            filter_poi_distance=True,
        )

        htf_atr14 = (
            cfg.fmt_atr(item.htf_analysis.atr)
            if (config.include_atr and item.htf_analysis.atr is not None)
            else "n/a"
        )
        mtf_atr14 = (
            cfg.fmt_atr(item.mtf_analysis.atr)
            if (config.include_atr and item.mtf_analysis.atr is not None)
            else "n/a"
        )

        csv_cols = "stamp,o,h,l,c,v" if item.volume_available else "stamp,o,h,l,c"
        symbol_contexts.append(
            {
                "symbol": item.symbol,
                "provider_label": item.provider_label,
                "current_price": item.price_format.fmt(item.current_price),
                "atr_pct_of_price": atr_pct_of_price(
                    item.htf_analysis, item.current_price
                ),
                "derivatives_line": item.derivatives_line,
                "prior_state_block": item.prior_state_block,
                "volume_available": item.volume_available,
                "csv_columns": csv_cols,
                "htf_atr14": htf_atr14,
                "mtf_atr14": mtf_atr14,
                "htf": htf_payload,
                "mtf": mtf_payload,
            }
        )

    env = Environment(
        undefined=StrictUndefined,
        keep_trailing_newline=False,
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=False,
        newline_sequence="\n",
    )
    try:
        template = env.from_string(template_text)
        rendered = template.render(
            OUTLOOK_PROTOCOL_VERSION=cfg.OUTLOOK_PROTOCOL_VERSION,
            HORIZON_UPPER=snapshot.horizon.upper(),
            ASSET_CLASS=snapshot.target.asset_class,
            FLOWSTATE_MCP_HINT=snapshot.target.flowstate_mcp_hint,
            TARGET_LABEL=snapshot.target.label,
            SYMBOLS_CSV=", ".join(item.symbol for item in snapshot.symbols),
            GENERATED_AT_UTC=cfg.fmt_generated_at(snapshot.generated_at),
            SESSION_KILLZONE_UTC=fmt_session_killzone(snapshot.generated_at),
            HTF_INTERVAL_LABEL=cfg.interval_label(snapshot.htf_interval),
            MTF_INTERVAL_LABEL=cfg.interval_label(snapshot.mtf_interval),
            HTF_RENDER_CANDLES=snapshot.htf_render_candles,
            MTF_RENDER_CANDLES=snapshot.mtf_render_candles,
            PROVIDER_LABEL=snapshot.provider_label,
            QT_CONTEXT_BLOCK=snapshot.qt_context_block,
            BASKET_SMT_BLOCK=snapshot.basket_smt_block,
            INCLUDE_ATR=config.include_atr,
            SYMBOLS=symbol_contexts,
            FAILED_SYMBOLS=snapshot.failed_symbols,
        )
    except TemplateError as exc:
        raise SmcPromptError(f"Outlook template rendering failed: {exc}.")

    return _tidy(rendered)
