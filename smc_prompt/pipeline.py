"""Deep module orkestrasi pipeline eksekusi lintas 3 mode (`prompt`, `validate_setup`, `candles_only`).

Memisahkan alur persiapan (:func:`prepare_plan`), akuisisi & analisis hingga rendering
(:func:`execute_plan`) dari shell CLI (Click, ``.env``, terminal echo, disk/clipboard).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Sequence

from . import config as cfg
from .errors import ConfigError, DelistedWarning
from .market_acquisition import (
    MarketSnapshot,
    SourceFactory,
    acquire_market_snapshot,
    resolve_mode_intervals,
)
from .models import Candle, MarketRegime, TimeframeAnalysis
from .provider_factory import ProviderCredentials, build_provider_fetcher
from .qt_bridge import (
    QtBridgeState,
    load_qt_state_json,
    resolve_qt_context_and_bridge,
)
from .qt_clock import (
    QuarterlyAssessment,
    QuarterlySnapshot,
    describe_qt_moment,
    evaluate_qt_timing,
    format_qt_cli_custom_info,
    format_qt_cli_info,
    format_qt_cli_warning,
    infer_preset_from_intervals,
)
from .qt_context import (
    QuarterlyPriceContext,
    extract_qt_price_context,
    format_qt_context_block,
)
from .request import AcquisitionMode, RunRequest
from .review_renderer import TradeJournalSpec, render_review_markdown
from .setup_validator import (
    SetupSpec,
    analyze_setup,
    render_validation_prompt,
)
from .structure_analyzer import analyze, reference_sanity_warnings
from .template_renderer import (
    _compute_regime_flags,
    build_payload,
    render,
    render_structure_context_block,
)
from .trade_plan import ExcursionResult, build_trade_plan, compute_excursion

TWELVEDATA_KEY_ENV = "TWELVEDATA_API_KEY"
OANDA_TOKEN_ENV = "OANDA_API_TOKEN"
OANDA_ACCOUNT_ENV = "OANDA_ACCOUNT_ID"
MT5_FILES_DIR_ENV = "MT5_FILES_DIR"
MT5_SYMBOL_SUFFIX_ENV = "MT5_SYMBOL_SUFFIX"
MT5_TIMEOUT_ENV = "MT5_TIMEOUT_SECONDS"
PROMPT_MODE_ENV = cfg.ENV_PROMPT_MODE


def resolve_prompt_mode(prompt_mode: str | None) -> str:
    """Resolusi ``prompt_mode`` dengan prioritas flag CLI > environment > .env > ``full``."""

    raw = prompt_mode if prompt_mode is not None else env_value(PROMPT_MODE_ENV)
    return cfg.normalize_prompt_mode(raw)


@dataclass(frozen=True)
class ExecutionPlan:
    """Rencana eksekusi tervalidasi yang menggantikan tuple mentah persiapan mode."""

    request: RunRequest
    config: cfg.Config
    offline_mode: bool
    offline_htf: str | None
    offline_mtf: str | None
    offline_ltf: str | None
    inferred_direction: str | None
    resolved_order_status: str | None
    loaded_qt_bridge: QtBridgeState | None
    qt_bridge_load_warnings: tuple[str, ...]
    outlook_target: cfg.OutlookTargetSpec | None = None
    outlook_horizon: str | None = None


@dataclass(frozen=True)
class PipelineOutput:
    """Keluaran murni hasil eksekusi pipeline sebelum diserahkan ke shell/disk."""

    text: str
    mode: AcquisitionMode
    config: cfg.Config
    generated_at: datetime
    warnings: tuple[str, ...]
    info_messages: tuple[str, ...] = ()
    exported_qt_paths: tuple[str, ...] = ()


def env_value(name: str) -> str | None:
    """Kembalikan nilai environment variable non-kosong atau ``None``."""

    value = os.environ.get(name)
    return value.strip() if value and value.strip() else None


def resolve_credentials(
    twelvedata_key: str | None,
    oanda_token: str | None,
    oanda_account_id: str | None,
) -> tuple[str | None, str | None, str | None]:
    """Terapkan fallback environment variable untuk kredensial provider."""

    return (
        twelvedata_key or env_value(TWELVEDATA_KEY_ENV),
        oanda_token or env_value(OANDA_TOKEN_ENV),
        oanda_account_id or env_value(OANDA_ACCOUNT_ENV),
    )


def resolve_mt5_options(
    mt5_files_dir: str | None,
    mt5_symbol_suffix: str | None,
    mt5_timeout_seconds: float | None,
) -> tuple[str | None, str | None, float]:
    """Resolusi konfigurasi MT5 Lokal dengan prioritas flag CLI > env > default."""

    resolved_dir = mt5_files_dir or env_value(MT5_FILES_DIR_ENV)
    resolved_suffix = (
        mt5_symbol_suffix
        if mt5_symbol_suffix is not None
        else env_value(MT5_SYMBOL_SUFFIX_ENV)
    )

    if mt5_timeout_seconds is not None:
        resolved_timeout = float(mt5_timeout_seconds)
    else:
        raw_timeout = env_value(MT5_TIMEOUT_ENV)
        if raw_timeout is not None:
            try:
                resolved_timeout = float(raw_timeout)
            except ValueError as exc:
                raise ConfigError(
                    f"{MT5_TIMEOUT_ENV}='{raw_timeout}' bukan angka detik yang valid."
                ) from exc
        else:
            resolved_timeout = cfg.DEFAULT_MT5_TIMEOUT_SECONDS

    return resolved_dir, resolved_suffix, resolved_timeout


def resolve_input_files(
    input_csv: str | None,
    htf_file: str | None,
    mtf_file: str | None,
    ltf_file: str | None,
) -> tuple[str | None, str | None, str | None]:
    """Resolusi trio CSV offline atau ``(None, None, None)`` untuk jalur jaringan."""

    if input_csv:
        return (
            htf_file or input_csv,
            mtf_file or input_csv,
            ltf_file or input_csv,
        )
    if htf_file or mtf_file or ltf_file:
        raise ConfigError(
            "--htf-file / --mtf-file / --ltf-file require --input-csv as well; "
            "offline mode is enabled explicitly so the default network path is "
            "never changed implicitly."
        )
    return None, None, None


def resolve_effective_qt_preset(
    preset: str | None,
    config: cfg.Config,
) -> str | None:
    """Tentukan preset QT aktif dari flag ``--preset`` atau cocokkan trio interval."""

    if preset:
        return preset.strip().lower()
    return infer_preset_from_intervals(
        config.htf_interval,
        config.mtf_interval,
        config.ltf_interval,
    )


def evaluate_qt_status(
    moment_utc: datetime,
    *,
    preset: str | None,
    config: cfg.Config,
    local_tz: str | None,
) -> tuple[QuarterlyAssessment | None, QuarterlySnapshot, str | None]:
    """Evaluasi status waktu Quarterly Theory untuk eksekusi maupun ``--dry-run``."""

    eff_qt_preset = resolve_effective_qt_preset(preset, config)
    if eff_qt_preset is None:
        qt_snap, tz_warn = describe_qt_moment(moment_utc, local_tz=local_tz)
        return None, qt_snap, tz_warn
    qt_a, tz_warn = evaluate_qt_timing(
        moment_utc,
        preset=eff_qt_preset,
        provider=config.provider,
        local_tz=local_tz,
    )
    return qt_a, qt_a.snapshot, tz_warn


def prompt_size_notes(text: str, config: cfg.Config) -> list[str]:
    """Periksa batas ukuran byte prompt pasca-render dan hasilkan catatan peringatan."""

    size = len(text.encode("utf-8"))
    if config.max_prompt_bytes is not None and size > config.max_prompt_bytes:
        raise ConfigError(
            f"Rendered prompt is {size} bytes, exceeding --max-prompt-bytes "
            f"({config.max_prompt_bytes}). Reduce "
            f"--htf-candles/--mtf-candles/--ltf-candles or raise the limit."
        )

    notes: list[str] = []
    if config.prompt_bytes_warn is not None and size > config.prompt_bytes_warn:
        approx_tokens = size // cfg.PROMPT_BYTES_PER_TOKEN
        notes.append(
            f"Rendered prompt is {size} bytes (~{approx_tokens} tokens), above "
            f"the {config.prompt_bytes_warn}-byte warning threshold."
        )
    return notes


def prepare_plan(request: RunRequest) -> ExecutionPlan:
    """Validasi ``RunRequest``, selesaikan preset/kredensial/CSV offline, dan bangun ``ExecutionPlan``."""

    p_htf, p_mtf, p_ltf = (
        cfg.resolve_preset(request.preset)
        if request.preset
        else (cfg.HTF_INTERVAL, cfg.MTF_INTERVAL, cfg.LTF_INTERVAL)
    )  # type: ignore[misc]
    eff_htf = p_htf if request.htf_interval is cfg.UNSET else str(request.htf_interval)
    eff_mtf = p_mtf if request.mtf_interval is cfg.UNSET else str(request.mtf_interval)
    eff_ltf = p_ltf if request.ltf_interval is cfg.UNSET else str(request.ltf_interval)

    resolved_prompt_mode = resolve_prompt_mode(request.prompt_mode)
    eff_validate_candles = request.validate_candles
    if request.candles_only and request.validate_setup:
        raise ConfigError("Cannot specify both --candles-only and --validate-setup.")
    if request.outlook and (request.candles_only or request.validate_setup):
        raise ConfigError(
            "Cannot combine --outlook with --validate-setup or --candles-only/--review."
        )
    if request.outlook_state and not request.outlook:
        raise ConfigError(
            "--outlook-state hanya dapat digunakan pada mode Market Outlook (--outlook / --otl)."
        )

    outlook_target: cfg.OutlookTargetSpec | None = None
    outlook_horizon: str | None = None
    eff_provider = request.provider
    eff_symbol = request.symbol
    eff_htf_render: int | object = cfg.UNSET
    eff_mtf_render: int | object = cfg.UNSET

    if request.outlook:
        outlook_horizon = cfg.validate_outlook_horizon(request.horizon)
        if request.prompt_mode is not None:
            explicit_mode = cfg.normalize_prompt_mode(request.prompt_mode)
            if explicit_mode == cfg.PROMPT_MODE_FULL:
                raise ConfigError(
                    "Mode Market Outlook (--outlook) hanya mendukung --prompt-mode "
                    "payload-only (default) atau compact."
                )
            resolved_prompt_mode = explicit_mode
        else:
            raw_env_mode = env_value(PROMPT_MODE_ENV)
            env_mode = cfg.normalize_prompt_mode(raw_env_mode) if raw_env_mode else None
            resolved_prompt_mode = (
                cfg.PROMPT_MODE_PAYLOAD_ONLY
                if (env_mode is None or env_mode == cfg.PROMPT_MODE_FULL)
                else env_mode
            )

        explicit_prov = (
            request.provider
            if (request.provider_explicit or request.provider != cfg.PROVIDER_BINANCE)
            else None
        )
        outlook_target = cfg.resolve_outlook_target(
            request.symbol, explicit_provider=explicit_prov
        )
        eff_provider = outlook_target.resolved_provider
        eff_symbol = outlook_target.label

        h_htf, h_mtf = cfg.OUTLOOK_HORIZON_INTERVALS[outlook_horizon]
        eff_htf = h_htf if request.htf_interval is cfg.UNSET else str(request.htf_interval)
        eff_mtf = h_mtf if request.mtf_interval is cfg.UNSET else str(request.mtf_interval)
        if eff_htf == eff_mtf:
            raise ConfigError(
                "Pada mode Outlook, --htf-interval dan --mtf-interval harus berbeda "
                f"(got htf={eff_htf}, mtf={eff_mtf})."
            )
        # Pilih interval LTF dummy distinct agar build_config() tetap lolos validasi 3 tier.
        for candidate_ltf in ("15m", "5m", "1m", "30m", "2h"):
            if candidate_ltf not in (eff_htf, eff_mtf):
                eff_ltf = candidate_ltf
                break

        eff_htf_render = (
            request.htf_candles if request.full_candles else cfg.OUTLOOK_HTF_RENDER_CANDLES
        )
        eff_mtf_render = (
            request.mtf_candles if request.full_candles else cfg.OUTLOOK_MTF_RENDER_CANDLES
        )

    resolved_entry1 = request.resolved_entry1
    resolved_tp1 = request.resolved_tp1
    inferred_direction: str | None = None
    resolved_order_status: str | None = None

    if request.validate_setup:
        if request.unfilled and request.filled:
            raise ConfigError("Cannot specify both --unfilled and --filled.")
        if request.partial and (request.unfilled or request.filled):
            raise ConfigError("Cannot specify both --partial and other status flags.")

        if request.unfilled:
            resolved_order_status = "unfilled"
        elif request.filled:
            resolved_order_status = "filled"
        elif request.partial:
            resolved_order_status = "partial"
        elif request.order_status is not None:
            resolved_order_status = cfg.normalize_order_status(request.order_status)
        else:
            raise ConfigError(
                "--validate-setup requires specifying order status: use --status [unfilled|partial|filled] "
                "(or flag --unfilled / --partial / --filled)."
            )

        if resolved_entry1 is None or resolved_tp1 is None:
            raise ConfigError("--validate-setup requires both --entry and --tp.")

        plan = build_trade_plan(
            direction=request.direction,
            entry1=resolved_entry1,
            entry2=request.entry2,
            sl=request.sl,
            tp1=resolved_tp1,
            tp2=request.tp2,
        )
        inferred_direction = plan.direction

        cfg.validate_interval(request.validate_interval, flag="--validate-interval")
        cfg.provider_interval(request.provider, request.validate_interval)
        if (
            cfg.is_compact_prompt_mode(resolved_prompt_mode)
            and not request.full_candles
            and not request.validate_candles_explicit
            and request.validate_candles == cfg.DEFAULT_VALIDATE_CANDLES
        ):
            eff_validate_candles = cfg.COMPACT_VALIDATE_CANDLES
        cfg.validate_validate_candles(eff_validate_candles)
        eff_htf, eff_mtf, eff_ltf = resolve_mode_intervals(
            eff_htf,
            eff_mtf,
            eff_ltf,
            target_interval=request.validate_interval,
        )
    elif request.candles_only:
        cfg.validate_interval(request.review_interval, flag="--review-interval")
        cfg.provider_interval(request.provider, request.review_interval)
        cfg.validate_review_candles(request.review_candles)
        eff_htf, eff_mtf, eff_ltf = resolve_mode_intervals(
            eff_htf,
            eff_mtf,
            eff_ltf,
            target_interval=request.review_interval,
        )

        if resolved_entry1 is not None and resolved_tp1 is not None:
            plan = build_trade_plan(
                direction=request.direction,
                entry1=resolved_entry1,
                entry2=request.entry2,
                sl=request.sl,
                tp1=resolved_tp1,
                tp2=request.tp2,
            )
            inferred_direction = plan.direction
        elif request.direction is not None:
            dir_clean = request.direction.lower().strip()
            if dir_clean not in ("long", "short"):
                raise ConfigError(
                    f"Invalid direction '{request.direction}'; must be 'long' or 'short'."
                )
            inferred_direction = dir_clean

    creds = request.credentials
    key, token, account_id = resolve_credentials(
        creds.twelvedata_key, creds.oanda_token, creds.oanda_account_id
    )
    resolved_mt5_dir, resolved_mt5_suffix, resolved_mt5_timeout = resolve_mt5_options(
        creds.mt5_files_dir, creds.mt5_symbol_suffix, creds.mt5_timeout_seconds
    )
    resolved_request = replace(
        request,
        provider=eff_provider,
        prompt_mode=resolved_prompt_mode,
        validate_candles=eff_validate_candles,
        horizon=outlook_horizon if outlook_horizon is not None else request.horizon,
        credentials=ProviderCredentials(
            twelvedata_key=key,
            oanda_token=token,
            oanda_account_id=account_id,
            oanda_env=creds.oanda_env,
            mt5_files_dir=resolved_mt5_dir,
            mt5_symbol_suffix=resolved_mt5_suffix,
            mt5_timeout_seconds=resolved_mt5_timeout,
        ),
    )

    config = cfg.build_config(
        eff_symbol,
        preset=None if request.outlook else request.preset,
        htf_candles=request.htf_candles,
        mtf_candles=request.mtf_candles,
        ltf_candles=request.ltf_candles,
        full_candles=request.full_candles,
        htf_render_candles=eff_htf_render,
        mtf_render_candles=eff_mtf_render,
        prompt_mode=resolved_prompt_mode,
        swing_lookback=request.swing_lookback,
        distance_reference=request.distance_reference,
        include_atr=request.include_atr,
        htf_interval=eff_htf,
        mtf_interval=eff_mtf,
        ltf_interval=eff_ltf,
        output_dir=request.output_dir,
        max_prompt_bytes=request.max_prompt_bytes,
        base_urls=request.base_urls,
        provider=eff_provider,
    )

    offline_htf, offline_mtf, offline_ltf = resolve_input_files(
        request.input_csv, request.htf_file, request.mtf_file, request.ltf_file
    )
    offline_mode = (
        offline_htf is not None
        and offline_mtf is not None
        and offline_ltf is not None
    )
    if request.smt_csv and not offline_mode:
        raise ConfigError(
            "--smt-csv requires --input-csv as well; offline SSMT comparison only runs in offline mode."
        )

    loaded_qt_bridge: QtBridgeState | None = None
    qt_bridge_load_warnings: list[str] = []
    if request.qt_json:
        loaded_qt_bridge, qt_bridge_load_warnings = load_qt_state_json(
            request.qt_json, expected_symbol=config.symbol
        )

    return ExecutionPlan(
        request=resolved_request,
        config=config,
        offline_mode=offline_mode,
        offline_htf=offline_htf,
        offline_mtf=offline_mtf,
        offline_ltf=offline_ltf,
        inferred_direction=inferred_direction,
        resolved_order_status=resolved_order_status,
        loaded_qt_bridge=loaded_qt_bridge,
        qt_bridge_load_warnings=tuple(qt_bridge_load_warnings),
        outlook_target=outlook_target,
        outlook_horizon=outlook_horizon,
    )


def _analyze_single_tf_structure(
    closed_candles: Sequence[Candle],
    *,
    interval: str,
    config: cfg.Config,
    no_structure: bool,
) -> TimeframeAnalysis | None:
    """Jalankan analisis struktur Layer-A untuk mode single-timeframe tanpa merender markdown."""

    if no_structure or len(closed_candles) < 25:
        return None
    try:
        curr_p = closed_candles[-1].close
        struct_res, _, _ = analyze(
            list(closed_candles),
            timeframe=interval,
            requested=min(len(closed_candles), 40),
            current_price=curr_p,
            config=config,
        )
        return struct_res
    except Exception:
        return None


def _extract_single_tf_qt(
    snapshot: MarketSnapshot,
    *,
    closed_candles: Sequence[Candle],
    interval: str,
    config: cfg.Config,
    local_tz: str | None,
) -> tuple[QuarterlyPriceContext | None, str]:
    """Ekstrak konteks harga/siklus QT untuk mode single-timeframe jika belum tersedia."""

    if snapshot.qt_context is not None or snapshot.qt_context_block:
        return snapshot.qt_context, snapshot.qt_context_block
    if len(closed_candles) < 2:
        return None, ""
    try:
        qt_ctx = extract_qt_price_context(
            snapshot.generated_at,
            current_price=closed_candles[-1].close,
            htf_candles=list(closed_candles) if interval == "1d" else (),
            mtf_candles=list(closed_candles) if interval in ("1h", "4h") else (),
            ltf_candles=list(closed_candles),
            htf_interval=interval if interval == "1d" else config.htf_interval,
            mtf_interval=interval if interval in ("1h", "4h") else config.mtf_interval,
            ltf_interval=interval,
            local_tz=local_tz,
        )
        qt_block = format_qt_context_block(qt_ctx, price_format=config.price_format)
        return qt_ctx, qt_block
    except Exception:
        return None, ""


def _resolve_bridge_for_mode(
    qt_ctx: QuarterlyPriceContext | None,
    *,
    existing_block: str,
    plan: ExecutionPlan,
    timeframe: str,
    current_price: Decimal,
    price_format: cfg.PriceFormat,
    warnings: list[str],
    info_messages: list[str],
    exported_paths: list[str],
    warn_callback: Callable[[str], None] | None,
    info_callback: Callable[[str], None] | None,
    htf_atr: Decimal | None = None,
    always_format: bool = False,
) -> tuple[QuarterlyPriceContext | None, str]:
    """Jalankan resolusi QT JSON Bridge secara seragam lintas 3 mode."""

    if not always_format and plan.loaded_qt_bridge is None and not plan.request.export_qt_json:
        return qt_ctx, existing_block

    resolved_ctx, resolved_block, bridge_warns, exported_path = resolve_qt_context_and_bridge(
        qt_ctx,
        loaded_bridge=plan.loaded_qt_bridge,
        load_warnings=plan.qt_bridge_load_warnings,
        export_qt_json=plan.request.export_qt_json,
        symbol=plan.config.symbol,
        timeframe=timeframe,
        current_price=current_price,
        price_format=price_format,
        htf_atr=htf_atr,
    )
    if exported_path is not None:
        exported_paths.append(str(exported_path))
        export_msg = f"QT JSON state exported to {exported_path}."
        info_messages.append(export_msg)
        if info_callback is not None:
            info_callback(export_msg)
    for msg in bridge_warns:
        warnings.append(msg)
        if warn_callback is not None:
            warn_callback(msg)
    if not resolved_block and existing_block:
        resolved_block = existing_block
    return resolved_ctx, resolved_block


def _resolve_single_tf_structure_block(
    closed_candles: Sequence[Candle],
    *,
    interval: str,
    current_price: Decimal,
    config: cfg.Config,
    no_structure: bool,
) -> str | None:
    """Analisis dan render blok struktur single-timeframe jika memenuhi syarat."""

    analysis = _analyze_single_tf_structure(
        closed_candles,
        interval=interval,
        config=config,
        no_structure=no_structure,
    )
    if analysis is None:
        return None
    return render_structure_context_block(
        analysis,
        timeframe=interval,
        current_price=current_price,
        config=config,
    )


def _render_review_mode(
    plan: ExecutionPlan,
    snapshot: MarketSnapshot,
    *,
    config: cfg.Config,
    warnings: list[str],
    info_messages: list[str],
    exported_paths: list[str],
    warn_callback: Callable[[str], None] | None,
    info_callback: Callable[[str], None] | None,
) -> str:
    """Render output mode ``--candles-only`` (post-trade review)."""

    request = plan.request
    selected_candles = list(snapshot.selected_candles)
    closed_candles = list(snapshot.closed_candles) or selected_candles
    resolved_entry1 = request.resolved_entry1
    resolved_tp1 = request.resolved_tp1

    e1_dec = Decimal(str(resolved_entry1)) if resolved_entry1 is not None else None
    e2_dec = Decimal(str(request.entry2)) if request.entry2 is not None else None
    tp1_dec = Decimal(str(resolved_tp1)) if resolved_tp1 is not None else None
    tp2_dec = Decimal(str(request.tp2)) if request.tp2 is not None else None
    sl_dec = Decimal(str(request.sl)) if request.sl is not None else None
    exit_dec = Decimal(str(request.exit_price)) if request.exit_price is not None else None

    excursion_res: ExcursionResult | None = None
    if e1_dec is not None and tp1_dec is not None:
        try:
            rev_plan = build_trade_plan(
                direction=plan.inferred_direction or request.direction,
                entry1=e1_dec,
                entry2=e2_dec,
                sl=sl_dec,
                tp1=tp1_dec,
                tp2=tp2_dec,
            )
            excursion_res = compute_excursion(
                rev_plan,
                selected_candles,
                order_status="filled",
            )
        except Exception:
            excursion_res = None

    journal = TradeJournalSpec(
        direction=plan.inferred_direction or request.direction,
        entry_price=e1_dec,
        entry2_price=e2_dec,
        sl_price=sl_dec,
        tp_price=tp1_dec,
        tp2_price=tp2_dec,
        exit_price=exit_dec,
        outcome=request.outcome,
        notes=request.notes,
        excursion=excursion_res,
    )

    qt_ctx, existing_qt_block = _extract_single_tf_qt(
        snapshot,
        closed_candles=closed_candles,
        interval=request.review_interval,
        config=config,
        local_tz=request.local_tz,
    )
    _, review_qt_block = _resolve_bridge_for_mode(
        qt_ctx,
        existing_block=existing_qt_block,
        plan=plan,
        timeframe=request.review_interval,
        current_price=selected_candles[-1].close,
        price_format=config.price_format,
        warnings=warnings,
        info_messages=info_messages,
        exported_paths=exported_paths,
        warn_callback=warn_callback,
        info_callback=info_callback,
    )
    review_aux = replace(snapshot.auxiliary_context, qt_context_block=review_qt_block)
    review_structure_block = _resolve_single_tf_structure_block(
        closed_candles,
        interval=request.review_interval,
        current_price=selected_candles[-1].close,
        config=config,
        no_structure=request.no_structure,
    )
    return render_review_markdown(
        symbol=config.symbol,
        interval=request.review_interval,
        candles=selected_candles,
        provider_label=config.provider_label,
        generated_at=snapshot.generated_at,
        price_format=config.price_format,
        journal=journal,
        structure_block=review_structure_block,
        auxiliary_context=review_aux,
    )


def _render_validate_mode(
    plan: ExecutionPlan,
    snapshot: MarketSnapshot,
    *,
    config: cfg.Config,
    warnings: list[str],
    info_messages: list[str],
    exported_paths: list[str],
    warn_callback: Callable[[str], None] | None,
    info_callback: Callable[[str], None] | None,
) -> str:
    """Render output mode ``--validate-setup``."""

    request = plan.request
    selected_candles = list(snapshot.selected_candles)
    closed_candles = list(snapshot.closed_candles) or selected_candles
    resolved_entry1 = request.resolved_entry1
    resolved_tp1 = request.resolved_tp1
    assert plan.inferred_direction is not None
    assert plan.resolved_order_status is not None
    assert resolved_entry1 is not None
    assert resolved_tp1 is not None

    setup_spec = SetupSpec(
        symbol=config.symbol,
        direction=plan.inferred_direction,
        entry_price=Decimal(str(resolved_entry1)),
        entry2_price=Decimal(str(request.entry2)) if request.entry2 is not None else None,
        tp_price=Decimal(str(resolved_tp1)),
        tp2_price=Decimal(str(request.tp2)) if request.tp2 is not None else None,
        sl_price=Decimal(str(request.sl)) if request.sl is not None else None,
        order_status=plan.resolved_order_status,
    )
    analysis = analyze_setup(setup_spec, selected_candles)

    qt_ctx, existing_qt_block = _extract_single_tf_qt(
        snapshot,
        closed_candles=closed_candles,
        interval=request.validate_interval,
        config=config,
        local_tz=request.local_tz,
    )
    _, val_qt_block = _resolve_bridge_for_mode(
        qt_ctx,
        existing_block=existing_qt_block,
        plan=plan,
        timeframe=request.validate_interval,
        current_price=selected_candles[-1].close,
        price_format=config.price_format,
        warnings=warnings,
        info_messages=info_messages,
        exported_paths=exported_paths,
        warn_callback=warn_callback,
        info_callback=info_callback,
    )
    val_aux = replace(snapshot.auxiliary_context, qt_context_block=val_qt_block)
    is_compact_mode = cfg.is_compact_prompt_mode(config.prompt_mode)
    val_analysis = _analyze_single_tf_structure(
        closed_candles,
        interval=request.validate_interval,
        config=config,
        no_structure=request.no_structure,
    )
    val_structure_block = (
        render_structure_context_block(
            val_analysis,
            timeframe=request.validate_interval,
            current_price=selected_candles[-1].close,
            config=config,
            compact=is_compact_mode,
        )
        if val_analysis is not None
        else None
    )
    has_range_regime = (
        val_analysis.market_regime is MarketRegime.HORIZONTAL_RANGE
        if val_analysis is not None
        else False
    )
    is_fx_cfd_cost_model = config.provider not in cfg.CRYPTO_FAILOVER_CHAIN
    return render_validation_prompt(
        setup=setup_spec,
        analysis=analysis,
        candles=selected_candles,
        interval=request.validate_interval,
        provider_label=config.provider_label,
        generated_at=snapshot.generated_at,
        price_format=config.price_format,
        structure_block=val_structure_block,
        auxiliary_context=val_aux,
        prompt_mode=config.prompt_mode,
        volume_available=config.volume_available,
        has_range_regime=has_range_regime,
        is_fx_cfd_cost_model=is_fx_cfd_cost_model,
        is_offline=plan.offline_mode,
    )


def _render_prompt_mode(
    plan: ExecutionPlan,
    snapshot: MarketSnapshot,
    *,
    config: cfg.Config,
    warnings: list[str],
    info_messages: list[str],
    exported_paths: list[str],
    warn_callback: Callable[[str], None] | None,
    info_callback: Callable[[str], None] | None,
) -> str:
    """Jalankan analisis 3-tier dan render prompt SMC/ICT lengkap."""

    request = plan.request
    htf_raw = list(snapshot.htf_raw)
    mtf_raw = list(snapshot.mtf_raw)
    ltf_raw = list(snapshot.ltf_raw)
    current_price = snapshot.current_price
    assert current_price is not None
    generated_at = snapshot.generated_at

    htf_result, htf_table, htf_stats = analyze(
        htf_raw,
        timeframe=config.htf_interval,
        requested=config.htf_candles,
        current_price=current_price,
        config=config,
    )
    mtf_result, mtf_table, mtf_stats = analyze(
        mtf_raw,
        timeframe=config.mtf_interval,
        requested=config.mtf_candles,
        current_price=current_price,
        config=config,
    )
    ltf_result, ltf_table, ltf_stats = analyze(
        ltf_raw,
        timeframe=config.ltf_interval,
        requested=config.ltf_candles,
        current_price=current_price,
        config=config,
    )

    for interval_str, stats in (
        (config.htf_interval, htf_stats),
        (config.mtf_interval, mtf_stats),
        (config.ltf_interval, ltf_stats),
    ):
        if stats.was_reduced:
            warnings.append(
                f"Only {stats.emitted_count} closed {interval_str} candles "
                f"available (requested {stats.requested_count}). "
                f"Reduced table to {stats.emitted_count}."
            )

    if config.volume_available:
        for stats in (htf_stats, mtf_stats, ltf_stats):
            if stats.zero_volume_streak >= config.delisted_zero_volume_streak:
                warnings.append(
                    DelistedWarning(
                        config.symbol, stats.zero_volume_streak
                    ).message()
                )

    warnings.extend(reference_sanity_warnings(htf_result, config))
    warnings.extend(reference_sanity_warnings(mtf_result, config))
    warnings.extend(reference_sanity_warnings(ltf_result, config))

    qt_info_line: str | None = None
    if request.emit_qt_warning and not plan.offline_mode:
        qt_assessment, qt_snap, tz_warn = evaluate_qt_status(
            generated_at,
            preset=request.preset,
            config=config,
            local_tz=request.local_tz,
        )
        if tz_warn:
            warnings.append(tz_warn)
        if qt_assessment is None:
            qt_info_line = format_qt_cli_custom_info(qt_snap)
        elif qt_assessment.level == "WARN":
            warnings.append(format_qt_cli_warning(qt_assessment))
        else:
            qt_info_line = format_qt_cli_info(qt_assessment)
            if qt_assessment.extra_notes:
                for extra in qt_assessment.extra_notes:
                    warnings.append(f"[Quarterly Theory] {extra}")

    if warn_callback is not None:
        for message in warnings:
            warn_callback(message)
    if qt_info_line:
        info_messages.append(qt_info_line)
        if info_callback is not None:
            info_callback(qt_info_line)

    htf_closed_full = [c for c in htf_raw if c.is_closed]
    mtf_closed_full = [c for c in mtf_raw if c.is_closed]
    ltf_closed_full = [c for c in ltf_raw if c.is_closed]
    qt_price_ctx = extract_qt_price_context(
        generated_at,
        current_price=current_price,
        htf_candles=htf_closed_full,
        mtf_candles=mtf_closed_full,
        ltf_candles=ltf_closed_full,
        htf_interval=config.htf_interval,
        mtf_interval=config.mtf_interval,
        ltf_interval=config.ltf_interval,
        htf_atr=htf_result.atr,
        mtf_turtle_soup=mtf_result.turtle_soup_signal,
        ltf_turtle_soup=ltf_result.turtle_soup_signal,
        local_tz=request.local_tz,
    )
    qt_price_ctx, qt_context_block = _resolve_bridge_for_mode(
        qt_price_ctx,
        existing_block="",
        plan=plan,
        timeframe=config.ltf_interval,
        current_price=current_price,
        price_format=config.price_format,
        warnings=warnings,
        info_messages=info_messages,
        exported_paths=exported_paths,
        warn_callback=warn_callback,
        info_callback=info_callback,
        htf_atr=htf_result.atr,
        always_format=True,
    )
    prompt_aux = replace(
        snapshot.auxiliary_context,
        qt_context_block=qt_context_block,
        qt_context=qt_price_ctx,
    )

    payload = build_payload(
        symbol=config.symbol,
        generated_at=generated_at,
        current_price=current_price,
        htf=htf_result,
        mtf=mtf_result,
        ltf=ltf_result,
        htf_candles=htf_table,
        mtf_candles=mtf_table,
        ltf_candles=ltf_table,
        config=config,
    )
    is_fx_cfd_cost_model = config.provider not in cfg.CRYPTO_FAILOVER_CHAIN
    regime_flags = _compute_regime_flags(htf_result, mtf_result, ltf_result)
    rendered = render(
        payload,
        include_atr=config.include_atr,
        provider_name=config.provider_label,
        auxiliary_context=prompt_aux,
        is_fx_cfd_cost_model=is_fx_cfd_cost_model,
        is_offline=plan.offline_mode,
        prompt_mode=config.prompt_mode,
        regime_flags=regime_flags,
        volume_available=config.volume_available,
    )
    prompt_text = rendered.text
    for note in prompt_size_notes(prompt_text, config):
        if warn_callback is not None:
            warn_callback(note)
    return prompt_text


def execute_plan(
    plan: ExecutionPlan,
    *,
    source_factory: SourceFactory | None = None,
    snapshot_acquirer: Callable[..., MarketSnapshot] | None = None,
    status_callback: Callable[[str], None] | None = None,
    warn_callback: Callable[[str], None] | None = None,
    info_callback: Callable[[str], None] | None = None,
) -> PipelineOutput:
    """Jalankan akuisisi, analisis, QT context/bridge, dan render lintas 4 mode."""

    if plan.request.outlook:
        from .outlook_pipeline import acquire_outlook_basket, render_outlook_prompt

        assert plan.outlook_target is not None
        assert plan.outlook_horizon is not None
        basket_snapshot = acquire_outlook_basket(
            plan.outlook_target,
            plan.config,
            request=plan.request,
            horizon=plan.outlook_horizon,
            loaded_qt_bridge=plan.loaded_qt_bridge,
            qt_bridge_load_warnings=plan.qt_bridge_load_warnings,
            source_factory=source_factory or build_provider_fetcher,
            status_callback=status_callback,
            warn_callback=warn_callback,
            info_callback=info_callback,
        )
        rendered_text = render_outlook_prompt(basket_snapshot, plan.config)
        for note in prompt_size_notes(rendered_text, plan.config):
            if warn_callback is not None:
                warn_callback(note)
        return PipelineOutput(
            text=rendered_text,
            mode="outlook",
            config=plan.config,
            generated_at=basket_snapshot.generated_at,
            warnings=basket_snapshot.warnings,
            exported_qt_paths=basket_snapshot.exported_qt_paths,
        )

    acquirer = snapshot_acquirer or acquire_market_snapshot
    snapshot = acquirer(
        plan.config,
        request=plan.request,
        offline_mode=plan.offline_mode,
        offline_htf=plan.offline_htf,
        offline_mtf=plan.offline_mtf,
        offline_ltf=plan.offline_ltf,
        status_callback=status_callback,
        source_factory=source_factory or build_provider_fetcher,
        warn_callback=warn_callback,
    )
    active_config = snapshot.active_config
    warnings = list(snapshot.warnings)
    info_messages: list[str] = []
    exported_paths: list[str] = []

    if snapshot.mode == "candles_only":
        rendered_text = _render_review_mode(
            plan,
            snapshot,
            config=active_config,
            warnings=warnings,
            info_messages=info_messages,
            exported_paths=exported_paths,
            warn_callback=warn_callback,
            info_callback=info_callback,
        )
    elif snapshot.mode == "validate_setup":
        rendered_text = _render_validate_mode(
            plan,
            snapshot,
            config=active_config,
            warnings=warnings,
            info_messages=info_messages,
            exported_paths=exported_paths,
            warn_callback=warn_callback,
            info_callback=info_callback,
        )
    else:
        rendered_text = _render_prompt_mode(
            plan,
            snapshot,
            config=active_config,
            warnings=warnings,
            info_messages=info_messages,
            exported_paths=exported_paths,
            warn_callback=warn_callback,
            info_callback=info_callback,
        )

    return PipelineOutput(
        text=rendered_text,
        mode=snapshot.mode,
        config=active_config,
        generated_at=snapshot.generated_at,
        warnings=tuple(warnings),
        info_messages=tuple(info_messages),
        exported_qt_paths=tuple(exported_paths),
    )
