"""Click entrypoint and the single orchestration function.

``cli.py`` is the only module that writes to stdout/stderr and the only module
that maps exceptions to process exit codes. It contains no analysis logic.
"""

from __future__ import annotations

import os
import sys
import traceback
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Sequence

import click

from . import __version__, config as cfg
from .env_loader import load_env_file
from .errors import (
    ConfigError,
    DelistedWarning,
    NetworkError,
    SmcPromptError,
    SymbolStatusWarning,
    exit_code_for,
)
from .market_acquisition import (
    MarketSnapshot,
    acquire_market_snapshot,
    extract_tick_size as _extract_tick_size_impl,
    resolve_mode_intervals,
)
from .market_context import fetch_btc_benchmark_context, fetch_derivatives_context
from .models import AuxiliaryContext, Candle
from .output import deliver
from .provider_base import price_sanity_warning
from .provider_factory import ProviderCredentials, build_provider_fetcher
from .quarterly_theory import (
    QuarterlyAssessment,
    QuarterlyPriceContext,
    QuarterlySnapshot,
    describe_qt_moment,
    evaluate_qt_timing,
    extract_qt_price_context,
    format_alternative_presets_label,
    format_qt_cli_custom_info,
    format_qt_cli_info,
    format_qt_cli_warning,
    format_qt_schedule_report,
    infer_preset_from_intervals,
)
from .qt_bridge import (
    QtBridgeState,
    load_qt_state_json,
    resolve_qt_context_and_bridge,
)
from .request import AcquisitionMode, RunRequest, RunResult
from .review_renderer import TradeJournalSpec, render_review_markdown
from .setup_validator import (
    SetupSpec,
    analyze_setup,
    render_validation_prompt,
)
from .structure_analyzer import (
    analyze,
    compute_atr,
    reference_sanity_warnings,
)
from .template_renderer import build_payload, render, render_structure_context_block
from .trade_plan import ExcursionResult, TradePlan, build_trade_plan, compute_excursion

PROG = "smc-prompt"

#: Environment-variable fallbacks for the provider credentials, so a normal
#: shell profile does not have to repeat the key on every invocation.
TWELVEDATA_KEY_ENV = "TWELVEDATA_API_KEY"
OANDA_TOKEN_ENV = "OANDA_API_TOKEN"
OANDA_ACCOUNT_ENV = "OANDA_ACCOUNT_ID"
MT5_FILES_DIR_ENV = "MT5_FILES_DIR"
MT5_SYMBOL_SUFFIX_ENV = "MT5_SYMBOL_SUFFIX"
MT5_TIMEOUT_ENV = "MT5_TIMEOUT_SECONDS"

#: Credential precedence, strongest first. Documented here because it is split
#: across two mechanisms: the flag beats the environment inside
#: :func:`_resolve_credentials`, and the shell environment beats ``.env``
#: because :func:`load_env_file` never overrides existing variables.
CREDENTIAL_PRECEDENCE = "CLI flag > environment variable > .env file"


def _ensure_utf8_streams() -> None:
    """Force UTF-8 on stdout/stderr.

    The template contains non-ASCII characters (e.g. ``⚠️``, em dashes). On
    Windows the console defaults to cp1252 and would raise
    ``UnicodeEncodeError`` mid-write, corrupting output. Reconfiguring keeps
    the rendered bytes exactly as specified.
    """

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", newline="")
        except (ValueError, OSError):  # pragma: no cover - defensive
            pass


def _warn(message: str) -> None:
    click.echo(f"[{PROG}] WARN: {message}", err=True)


def _info(message: str) -> None:
    """Cetak pesan informasi non-peringatan ke stderr tanpa mengotori stdout."""
    click.echo(f"[{PROG}] {message}", err=True)


def _resolve_effective_qt_preset(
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


def _evaluate_cli_qt(
    moment_utc: datetime,
    *,
    preset: str | None,
    config: cfg.Config,
    local_tz: str | None,
) -> tuple[QuarterlyAssessment | None, QuarterlySnapshot, str | None]:
    """Evaluasi konteks QT untuk ``run()`` dan ``--dry-run`` tanpa duplikasi."""
    eff_qt_preset = _resolve_effective_qt_preset(preset, config)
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


def _status(message: str) -> None:
    """Tampilkan pesan progres interaktif ke stderr tanpa mengotori stdout."""
    click.secho(message, fg="cyan", err=True)


def _error(message: str) -> None:
    click.echo(f"[{PROG}] ERROR: {message}", err=True)


def _env_value(name: str) -> str | None:
    """Return a non-empty environment value, or ``None``."""

    value = os.environ.get(name)
    return value.strip() if value and value.strip() else None


def _load_dotenv_or_warn(env_file: str | None, *, no_dotenv: bool) -> None:
    """Populate ``os.environ`` from ``.env``, warning instead of failing.

    Called from :func:`main` only — never from :func:`run`. The test suite
    drives ``run()`` directly, so keeping the loader at the CLI boundary leaves
    the suite hermetic and stops a developer's real ``.env`` from leaking into
    it. A ``.env`` that exists while ``python-dotenv`` is missing produces a
    WARN and the run continues (exit code stays ``0``).
    """

    result = load_env_file(env_file, enabled=not no_dotenv)
    if result.is_warning:
        _warn(result.warning_message())


def _resolve_credentials(
    twelvedata_key: str | None,
    oanda_token: str | None,
    oanda_account_id: str | None,
) -> tuple[str | None, str | None, str | None]:
    """Apply the environment fallbacks for the provider credentials."""

    return (
        twelvedata_key or _env_value(TWELVEDATA_KEY_ENV),
        oanda_token or _env_value(OANDA_TOKEN_ENV),
        oanda_account_id or _env_value(OANDA_ACCOUNT_ENV),
    )


def _resolve_mt5_options(
    mt5_files_dir: str | None,
    mt5_symbol_suffix: str | None,
    mt5_timeout_seconds: float | None,
) -> tuple[str | None, str | None, float]:
    """Resolusi konfigurasi MT5 Lokal dengan prioritas flag CLI > env > default."""

    resolved_dir = mt5_files_dir or _env_value(MT5_FILES_DIR_ENV)
    resolved_suffix = (
        mt5_symbol_suffix
        if mt5_symbol_suffix is not None
        else _env_value(MT5_SYMBOL_SUFFIX_ENV)
    )

    if mt5_timeout_seconds is not None:
        resolved_timeout = float(mt5_timeout_seconds)
    else:
        raw_timeout = _env_value(MT5_TIMEOUT_ENV)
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


def _resolve_input_files(
    input_csv: str | None,
    htf_file: str | None,
    mtf_file: str | None,
    ltf_file: str | None,
) -> tuple[str | None, str | None, str | None]:
    """Resolve the offline CSV trio (or ``(None, None, None)`` for the network).

    Offline mode is enabled *only* by ``--input-csv`` so the default network path
    is never switched implicitly. ``--htf-file`` / ``--mtf-file`` / ``--ltf-file``
    refine which CSV feeds each timeframe; any may be omitted to fall back to
    ``--input-csv``.
    """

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


def _extract_tick_size(entry: dict) -> str | None:
    """Pull ``PRICE_FILTER.tickSize`` out of an exchangeInfo symbol entry.

    Binance lists several filters per symbol; only ``PRICE_FILTER`` carries the
    ``tickSize`` that defines the price precision. Returns ``None`` when absent
    so the caller falls back to the magnitude-bucketed formatting rule.
    """

    return _extract_tick_size_impl(entry)


def _print_resolved_settings(
    config: cfg.Config,
    request: RunRequest,
    *,
    offline_mode: bool,
    htf_file: str | None,
    mtf_file: str | None,
    ltf_file: str | None,
    inferred_direction: str | None = None,
    resolved_order_status: str | None = None,
) -> None:
    """Cetak ringkasan konfigurasi teresolusi untuk mode ``--dry-run``."""

    source = (
        "offline CSV"
        if offline_mode
        else f"{config.provider_label} network"
    )
    if offline_mode:
        source = (
            f"{source} (HTF={htf_file}, MTF={mtf_file}, LTF={ltf_file})"
        )

    eff_entry = request.resolved_entry1
    eff_tp = request.resolved_tp1
    eff_direction = inferred_direction or request.direction

    if request.candles_only:
        journal_info: list[str] = []
        if eff_direction:
            journal_info.append(f"direction={eff_direction}")
        if eff_entry is not None:
            journal_info.append(f"entry={eff_entry}")
        if request.sl is not None:
            journal_info.append(f"sl={request.sl}")
        if eff_tp is not None:
            journal_info.append(f"tp={eff_tp}")
        if request.outcome:
            journal_info.append(f"outcome={request.outcome}")
        if request.exit_price is not None:
            journal_info.append(f"exit={request.exit_price}")
        if request.notes:
            journal_info.append(f"notes={request.notes}")

        lines = [
            f"[{PROG}] DRY RUN — review mode, no file written, no klines fetched.",
            f"[{PROG}] symbol={config.symbol}",
            f"[{PROG}] provider={config.provider}",
            f"[{PROG}] data source={source}",
            f"[{PROG}] review_interval={request.review_interval} ({cfg.interval_label(request.review_interval)})",
            f"[{PROG}] review_candles={request.review_candles}",
        ]
        if journal_info:
            lines.append(f"[{PROG}] journal={' '.join(journal_info)}")
        lines.append(f"[{PROG}] output_dir={config.output_dir} stdout={request.print_stdout}")
        for line in lines:
            click.echo(line, err=True)
        return

    if request.validate_setup:
        lines = [
            f"[{PROG}] DRY RUN — setup validation mode, no file written, no klines fetched.",
            f"[{PROG}] symbol={config.symbol}",
            f"[{PROG}] provider={config.provider}",
            f"[{PROG}] data source={source}",
            f"[{PROG}] direction={eff_direction} order_status={resolved_order_status} entry={eff_entry} tp={eff_tp} sl={request.sl}",
            f"[{PROG}] validate_interval={request.validate_interval} ({cfg.interval_label(request.validate_interval)})",
            f"[{PROG}] validate_candles={request.validate_candles}",
            f"[{PROG}] output_dir={config.output_dir} stdout={request.print_stdout}",
        ]
        for line in lines:
            click.echo(line, err=True)
        return

    lines = [
        f"[{PROG}] DRY RUN — no file written, no klines fetched.",
        f"[{PROG}] symbol={config.symbol}",
        f"[{PROG}] provider={config.provider}",
        f"[{PROG}] data source={source}",
        f"[{PROG}] htf_interval={config.htf_interval} "
        f"({config.htf_interval_label}) mtf_interval={config.mtf_interval} "
        f"({config.mtf_interval_label}) ltf_interval={config.ltf_interval} "
        f"({config.ltf_interval_label})",
        f"[{PROG}] htf_candles={config.htf_candles} "
        f"mtf_candles={config.mtf_candles} "
        f"ltf_candles={config.ltf_candles} "
        f"swing_lookback={config.swing_lookback}",
        f"[{PROG}] distance_reference={config.distance_reference} "
        f"include_atr={config.include_atr}",
        f"[{PROG}] htf_fetch_limit={config.htf_fetch_limit} "
        f"mtf_fetch_limit={config.mtf_fetch_limit} "
        f"ltf_fetch_limit={config.ltf_fetch_limit}",
        f"[{PROG}] output_dir={config.output_dir} stdout={request.print_stdout}",
        f"[{PROG}] volume_mean_period={config.volume_mean_period} "
        f"volume_spike_mult={cfg.fmt_ratio(config.volume_spike_mult)} "
        f"volume_available={config.volume_available}",
        f"[{PROG}] prompt_bytes_warn={config.prompt_bytes_warn} "
        f"max_prompt_bytes={request.max_prompt_bytes}",
    ]
    if not offline_mode:
        qt_a, qt_snap, tz_warn = _evaluate_cli_qt(
            datetime.now(timezone.utc),
            preset=request.preset,
            config=config,
            local_tz=request.local_tz,
        )
        if tz_warn:
            lines.append(f"[{PROG}] WARN: {tz_warn}")
        if qt_a is not None:
            lines.append(f"[{PROG}] qt_timing=[{qt_a.level}] {qt_a.headline}")
            if qt_a.recommended_hours_local:
                lines.append(
                    f"[{PROG}] qt_recommended_hours ({qt_a.snapshot.local_tz_abbr})="
                    f"{qt_a.recommended_hours_local}"
                )
            if qt_a.level == "WARN":
                if qt_a.next_slot_hint:
                    lines.append(f"[{PROG}] qt_next_slot={qt_a.next_slot_hint}")
                if qt_a.alternative_presets:
                    alt_lbl = format_alternative_presets_label(qt_a.alternative_level)
                    lines.append(
                        f"[{PROG}] qt_alternatives ({alt_lbl})="
                        f"{', '.join(qt_a.alternative_presets)}"
                    )
        else:
            lines.append(f"[{PROG}] qt_timing={format_qt_cli_custom_info(qt_snap)}")
    for line in lines:
        click.echo(line, err=True)


def _prompt_size_notes(text: str, config: cfg.Config) -> list[str]:
    """Post-render prompt-size guard (Phase 5, #11).

    Raises :class:`ConfigError` when an explicit ``--max-prompt-bytes`` hard
    limit is exceeded; otherwise returns a WARN string (with the byte and
    approximate token count) when the configurable warning threshold is
    crossed, or an empty list.
    """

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


def _resolve_bridge_for_mode(
    qt_ctx: QuarterlyPriceContext | None,
    *,
    existing_block: str,
    loaded_bridge: QtBridgeState | None,
    load_warnings: Sequence[str],
    export_qt_json: str | None,
    symbol: str,
    timeframe: str,
    current_price: Decimal,
    price_format: cfg.PriceFormat,
    warnings: list[str],
    htf_atr: Decimal | None = None,
    always_format: bool = False,
) -> tuple[QuarterlyPriceContext | None, str]:
    """Jalankan resolusi QT JSON Bridge secara seragam lintas mode."""

    if not always_format and loaded_bridge is None and not export_qt_json:
        return qt_ctx, existing_block

    resolved_ctx, resolved_block, bridge_warns, exported_path = resolve_qt_context_and_bridge(
        qt_ctx,
        loaded_bridge=loaded_bridge,
        load_warnings=load_warnings,
        export_qt_json=export_qt_json,
        symbol=symbol,
        timeframe=timeframe,
        current_price=current_price,
        price_format=price_format,
        htf_atr=htf_atr,
    )
    if exported_path is not None:
        click.echo(f"[{PROG}] QT JSON state exported to {exported_path}.", err=True)
    for msg in bridge_warns:
        warnings.append(msg)
        _warn(msg)
    if not resolved_block and existing_block:
        resolved_block = existing_block
    return resolved_ctx, resolved_block


def _resolve_single_tf_structure_block(
    snapshot: MarketSnapshot,
    *,
    interval: str,
    current_price: Decimal,
    config: cfg.Config,
) -> str | None:
    """Render blok struktur single-timeframe jika hasil analisis tersedia."""

    if snapshot.single_tf_analysis is not None:
        return render_structure_context_block(
            snapshot.single_tf_analysis,
            timeframe=interval,
            current_price=current_price,
            config=config,
        )
    return snapshot.structure_block


def _deliver_mode_output(
    text: str,
    *,
    config: cfg.Config,
    generated_at: datetime,
    print_stdout: bool,
    warnings: Sequence[str],
    mode: AcquisitionMode,
) -> RunResult:
    """Tulis hasil ke stdout/file/clipboard dan kembalikan :class:`RunResult`."""

    if print_stdout:
        click.echo(text, nl=False)

    is_review = mode == "candles_only"
    is_validation = mode == "validate_setup"
    result = deliver(
        text,
        symbol=config.symbol,
        output_dir=config.output_dir,
        moment=generated_at,
        is_review=is_review,
        is_validation=is_validation,
    )
    output_path = str(result.output_path)
    label = (
        "Candle review"
        if is_review
        else ("Setup validation prompt" if is_validation else "Prompt")
    )
    click.echo(f"[{PROG}] {label} written to {output_path}.", err=True)
    if result.clipboard_warning:
        _warn(result.clipboard_warning)
    else:
        click.echo(f"[{PROG}] {label} copied to clipboard.", err=True)

    return RunResult(
        text,
        output_path,
        result.copied_to_clipboard,
        print_stdout,
        tuple(warnings),
    )


def _prepare_execution(
    request: RunRequest,
) -> tuple[
    RunRequest,
    cfg.Config,
    bool,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    QtBridgeState | None,
    list[str],
]:
    """Validasi request, selesaikan preset/kredensial/file offline, dan bangun Config."""

    p_htf, p_mtf, p_ltf = (
        cfg.resolve_preset(request.preset)
        if request.preset
        else (cfg.HTF_INTERVAL, cfg.MTF_INTERVAL, cfg.LTF_INTERVAL)
    )  # type: ignore[misc]
    eff_htf = p_htf if request.htf_interval is cfg.UNSET else str(request.htf_interval)
    eff_mtf = p_mtf if request.mtf_interval is cfg.UNSET else str(request.mtf_interval)
    eff_ltf = p_ltf if request.ltf_interval is cfg.UNSET else str(request.ltf_interval)

    if request.candles_only and request.validate_setup:
        raise ConfigError("Cannot specify both --candles-only and --validate-setup.")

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
        cfg.validate_validate_candles(request.validate_candles)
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
    key, token, account_id = _resolve_credentials(
        creds.twelvedata_key, creds.oanda_token, creds.oanda_account_id
    )
    resolved_mt5_dir, resolved_mt5_suffix, resolved_mt5_timeout = _resolve_mt5_options(
        creds.mt5_files_dir, creds.mt5_symbol_suffix, creds.mt5_timeout_seconds
    )
    resolved_request = replace(
        request,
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
        request.symbol,
        preset=request.preset,
        htf_candles=request.htf_candles,
        mtf_candles=request.mtf_candles,
        ltf_candles=request.ltf_candles,
        full_candles=request.full_candles,
        swing_lookback=request.swing_lookback,
        distance_reference=request.distance_reference,
        include_atr=request.include_atr,
        htf_interval=eff_htf,
        mtf_interval=eff_mtf,
        ltf_interval=eff_ltf,
        output_dir=request.output_dir,
        max_prompt_bytes=request.max_prompt_bytes,
        base_urls=request.base_urls,
        provider=request.provider,
    )

    offline_htf, offline_mtf, offline_ltf = _resolve_input_files(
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

    return (
        resolved_request,
        config,
        offline_mode,
        offline_htf,
        offline_mtf,
        offline_ltf,
        inferred_direction,
        resolved_order_status,
        loaded_qt_bridge,
        qt_bridge_load_warnings,
    )


def _render_review_mode(
    request: RunRequest,
    snapshot: MarketSnapshot,
    *,
    config: cfg.Config,
    inferred_direction: str | None,
    loaded_qt_bridge: QtBridgeState | None,
    qt_bridge_load_warnings: Sequence[str],
    warnings: list[str],
) -> str:
    """Render output mode ``--candles-only`` (post-trade review)."""

    selected_candles = list(snapshot.selected_candles)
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
                direction=inferred_direction or request.direction,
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
        direction=inferred_direction or request.direction,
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

    _, review_qt_block = _resolve_bridge_for_mode(
        snapshot.qt_context,
        existing_block=snapshot.qt_context_block,
        loaded_bridge=loaded_qt_bridge,
        load_warnings=qt_bridge_load_warnings,
        export_qt_json=request.export_qt_json,
        symbol=config.symbol,
        timeframe=request.review_interval,
        current_price=selected_candles[-1].close,
        price_format=config.price_format,
        warnings=warnings,
    )
    review_aux = replace(snapshot.auxiliary_context, qt_context_block=review_qt_block)
    review_structure_block = _resolve_single_tf_structure_block(
        snapshot,
        interval=request.review_interval,
        current_price=selected_candles[-1].close,
        config=config,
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
    request: RunRequest,
    snapshot: MarketSnapshot,
    *,
    config: cfg.Config,
    inferred_direction: str | None,
    resolved_order_status: str | None,
    loaded_qt_bridge: QtBridgeState | None,
    qt_bridge_load_warnings: Sequence[str],
    warnings: list[str],
) -> str:
    """Render output mode ``--validate-setup``."""

    selected_candles = list(snapshot.selected_candles)
    resolved_entry1 = request.resolved_entry1
    resolved_tp1 = request.resolved_tp1
    assert inferred_direction is not None
    assert resolved_order_status is not None
    assert resolved_entry1 is not None
    assert resolved_tp1 is not None

    setup_spec = SetupSpec(
        symbol=config.symbol,
        direction=inferred_direction,
        entry_price=Decimal(str(resolved_entry1)),
        entry2_price=Decimal(str(request.entry2)) if request.entry2 is not None else None,
        tp_price=Decimal(str(resolved_tp1)),
        tp2_price=Decimal(str(request.tp2)) if request.tp2 is not None else None,
        sl_price=Decimal(str(request.sl)) if request.sl is not None else None,
        order_status=resolved_order_status,
    )
    analysis = analyze_setup(setup_spec, selected_candles)

    _, val_qt_block = _resolve_bridge_for_mode(
        snapshot.qt_context,
        existing_block=snapshot.qt_context_block,
        loaded_bridge=loaded_qt_bridge,
        load_warnings=qt_bridge_load_warnings,
        export_qt_json=request.export_qt_json,
        symbol=config.symbol,
        timeframe=request.validate_interval,
        current_price=selected_candles[-1].close,
        price_format=config.price_format,
        warnings=warnings,
    )
    val_aux = replace(snapshot.auxiliary_context, qt_context_block=val_qt_block)
    val_structure_block = _resolve_single_tf_structure_block(
        snapshot,
        interval=request.validate_interval,
        current_price=selected_candles[-1].close,
        config=config,
    )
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
    )


def _render_prompt_mode(
    request: RunRequest,
    snapshot: MarketSnapshot,
    *,
    config: cfg.Config,
    offline_mode: bool,
    loaded_qt_bridge: QtBridgeState | None,
    qt_bridge_load_warnings: Sequence[str],
    warnings: list[str],
) -> str:
    """Jalankan analisis 3-tier dan render prompt SMC/ICT lengkap."""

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
    if request.emit_qt_warning and not offline_mode:
        qt_assessment, qt_snap, tz_warn = _evaluate_cli_qt(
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

    for message in warnings:
        _warn(message)
    if qt_info_line:
        _info(qt_info_line)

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
        loaded_bridge=loaded_qt_bridge,
        load_warnings=qt_bridge_load_warnings,
        export_qt_json=request.export_qt_json,
        symbol=config.symbol,
        timeframe=config.ltf_interval,
        current_price=current_price,
        price_format=config.price_format,
        warnings=warnings,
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
    rendered = render(
        payload,
        include_atr=config.include_atr,
        provider_name=config.provider_label,
        auxiliary_context=prompt_aux,
    )
    prompt_text = rendered.text
    for note in _prompt_size_notes(prompt_text, config):
        _warn(note)
    return prompt_text


def execute_request(
    request: RunRequest,
    *,
    source_factory: Any = None,
) -> RunResult:
    """Jalankan orkestrasi lengkap ``RunRequest`` secara linear lintas seluruh mode."""

    (
        resolved_request,
        config,
        offline_mode,
        offline_htf,
        offline_mtf,
        offline_ltf,
        inferred_direction,
        resolved_order_status,
        loaded_qt_bridge,
        qt_bridge_load_warnings,
    ) = _prepare_execution(request)

    if resolved_request.dry_run:
        _print_resolved_settings(
            config,
            resolved_request,
            offline_mode=offline_mode,
            htf_file=offline_htf,
            mtf_file=offline_mtf,
            ltf_file=offline_ltf,
            inferred_direction=inferred_direction,
            resolved_order_status=resolved_order_status,
        )
        return RunResult("", "", False, False, (), dry_run=True)

    snapshot = acquire_market_snapshot(
        config,
        request=resolved_request,
        offline_mode=offline_mode,
        offline_htf=offline_htf,
        offline_mtf=offline_mtf,
        offline_ltf=offline_ltf,
        status_callback=_status,
        source_factory=source_factory or build_provider_fetcher,
        warn_callback=_warn,
    )
    config = snapshot.active_config
    warnings = list(snapshot.warnings)

    if snapshot.mode == "candles_only":
        rendered_text = _render_review_mode(
            resolved_request,
            snapshot,
            config=config,
            inferred_direction=inferred_direction,
            loaded_qt_bridge=loaded_qt_bridge,
            qt_bridge_load_warnings=qt_bridge_load_warnings,
            warnings=warnings,
        )
    elif snapshot.mode == "validate_setup":
        rendered_text = _render_validate_mode(
            resolved_request,
            snapshot,
            config=config,
            inferred_direction=inferred_direction,
            resolved_order_status=resolved_order_status,
            loaded_qt_bridge=loaded_qt_bridge,
            qt_bridge_load_warnings=qt_bridge_load_warnings,
            warnings=warnings,
        )
    else:
        rendered_text = _render_prompt_mode(
            resolved_request,
            snapshot,
            config=config,
            offline_mode=offline_mode,
            loaded_qt_bridge=loaded_qt_bridge,
            qt_bridge_load_warnings=qt_bridge_load_warnings,
            warnings=warnings,
        )

    return _deliver_mode_output(
        rendered_text,
        config=config,
        generated_at=snapshot.generated_at,
        print_stdout=resolved_request.print_stdout,
        warnings=warnings,
        mode=snapshot.mode,
    )


def run(
    symbol: str,
    *,
    preset: str | None = None,
    htf_candles: int = cfg.DEFAULT_HTF_CANDLES,
    ltf_candles: int = cfg.DEFAULT_LTF_CANDLES,
    full_candles: bool = False,
    swing_lookback: int = cfg.DEFAULT_SWING_LOOKBACK,
    distance_reference: str = cfg.DISTANCE_REFERENCE_NEAREST,
    include_atr: bool = True,
    output_dir: str = cfg.DEFAULT_OUTPUT_DIR,
    htf_interval: str | object = cfg.UNSET,
    mtf_candles: int = cfg.DEFAULT_MTF_CANDLES,
    mtf_interval: str | object = cfg.UNSET,
    ltf_interval: str | object = cfg.UNSET,
    print_stdout: bool = False,
    base_urls: tuple[str, ...] | None = None,
    input_csv: str | None = None,
    htf_file: str | None = None,
    mtf_file: str | None = None,
    ltf_file: str | None = None,
    max_prompt_bytes: int | None = None,
    dry_run: bool = False,
    provider: str = cfg.PROVIDER_BINANCE,
    twelvedata_key: str | None = None,
    oanda_token: str | None = None,
    oanda_account_id: str | None = None,
    oanda_env: str = cfg.OANDA_ENV_PRACTICE,
    mt5_files_dir: str | None = None,
    mt5_symbol_suffix: str | None = None,
    mt5_timeout_seconds: float | None = None,
    candles_only: bool = False,
    review_interval: str = cfg.DEFAULT_REVIEW_INTERVAL,
    review_candles: int = cfg.DEFAULT_REVIEW_CANDLES,
    validate_setup: bool = False,
    entry: float | None = None,
    tp: float | None = None,
    sl: float | None = None,
    direction: str | None = None,
    order_status: str | None = None,
    unfilled: bool = False,
    filled: bool = False,
    outcome: str | None = None,
    notes: str | None = None,
    exit_price: float | None = None,
    validate_interval: str = cfg.DEFAULT_VALIDATE_INTERVAL,
    validate_candles: int = cfg.DEFAULT_VALIDATE_CANDLES,
    no_fallback: bool = False,
    entry1: float | None = None,
    entry2: float | None = None,
    tp1: float | None = None,
    tp2: float | None = None,
    partial: bool = False,
    no_structure: bool = False,
    local_tz: str | None = None,
    emit_qt_warning: bool = True,
    smt_pair: str | None = None,
    smt_inverse: bool = False,
    smt_triad: bool = False,
    smt_csv: str | None = None,
    no_smt: bool = False,
    qt_json: str | None = None,
    export_qt_json: str | None = None,
) -> RunResult:
    """Wrapper kompatibilitas untuk :func:`execute_request` berbasis :class:`RunRequest`."""

    request = RunRequest(
        symbol=symbol,
        preset=preset,
        htf_candles=htf_candles,
        mtf_candles=mtf_candles,
        ltf_candles=ltf_candles,
        full_candles=full_candles,
        swing_lookback=swing_lookback,
        distance_reference=distance_reference,
        include_atr=include_atr,
        output_dir=output_dir,
        htf_interval=htf_interval,
        mtf_interval=mtf_interval,
        ltf_interval=ltf_interval,
        print_stdout=print_stdout,
        base_urls=base_urls,
        input_csv=input_csv,
        htf_file=htf_file,
        mtf_file=mtf_file,
        ltf_file=ltf_file,
        max_prompt_bytes=max_prompt_bytes,
        dry_run=dry_run,
        provider=provider,
        credentials=ProviderCredentials(
            twelvedata_key=twelvedata_key,
            oanda_token=oanda_token,
            oanda_account_id=oanda_account_id,
            oanda_env=oanda_env,
            mt5_files_dir=mt5_files_dir,
            mt5_symbol_suffix=mt5_symbol_suffix,
            mt5_timeout_seconds=mt5_timeout_seconds,
        ),
        candles_only=candles_only,
        review_interval=review_interval,
        review_candles=review_candles,
        validate_setup=validate_setup,
        entry=entry,
        tp=tp,
        sl=sl,
        direction=direction,
        order_status=order_status,
        unfilled=unfilled,
        filled=filled,
        outcome=outcome,
        notes=notes,
        exit_price=exit_price,
        validate_interval=validate_interval,
        validate_candles=validate_candles,
        no_fallback=no_fallback,
        entry1=entry1,
        entry2=entry2,
        tp1=tp1,
        tp2=tp2,
        partial=partial,
        no_structure=no_structure,
        local_tz=local_tz,
        emit_qt_warning=emit_qt_warning,
        smt_pair=smt_pair,
        smt_inverse=smt_inverse,
        smt_triad=smt_triad,
        smt_csv=smt_csv,
        no_smt=no_smt,
        qt_json=qt_json,
        export_qt_json=export_qt_json,
    )
    return execute_request(request)


@click.command(
    name=PROG,
    context_settings={"help_option_names": ["-h", "--help"]},
    help=(
        "Generate a mechanical SMC/ICT [FAKTA] prompt payload from read-only "
        "public market data (Binance / Bitunix / MEXC / Gate.io / Twelve Data / OANDA). Useful for "
        "crypto and FX/metals. Run without arguments or with -i for Interactive Mode. "
        "No LLM calls, no reasoning, no trading."
    ),
)
@click.argument("symbol", required=False, default=None)
@click.option(
    "-i",
    "--interactive",
    "interactive",
    is_flag=True,
    default=False,
    help="Luncurkan Terminal Interactive Wizard (mode panduan interaktif ramah pengguna).",
)
@click.option(
    "--provider",
    type=click.Choice(list(cfg.PROVIDERS)),
    default=cfg.PROVIDER_BINANCE,
    show_default=True,
    help=(
        "Data provider. Binance, Bitunix, MEXC, and Gate.io serve crypto futures; "
        "Twelve Data, OANDA, and mt5 (local MetaTrader 5) serve FX/metals/broker symbols."
    ),
)
@click.option(
    "--twelvedata-key",
    "twelvedata_key",
    default=None,
    help=(
        f"Twelve Data API key. Falls back to the {TWELVEDATA_KEY_ENV} "
        f"environment variable."
    ),
)
@click.option(
    "--oanda-token",
    "oanda_token",
    default=None,
    help=(
        f"OANDA v20 API token. Falls back to the {OANDA_TOKEN_ENV} "
        f"environment variable."
    ),
)
@click.option(
    "--oanda-account-id",
    "oanda_account_id",
    default=None,
    help=(
        f"OANDA v20 account id (optional; auto-discovered). Falls back to the "
        f"{OANDA_ACCOUNT_ENV} environment variable."
    ),
)
@click.option(
    "--oanda-env",
    "oanda_env",
    type=click.Choice(list(cfg.OANDA_ENVS)),
    default=cfg.OANDA_ENV_PRACTICE,
    show_default=True,
    help="OANDA environment: practice (free demo) or live (funded account).",
)
@click.option(
    "--mt5-files-dir",
    "mt5_files_dir",
    type=click.Path(file_okay=False),
    default=None,
    help=(
        f"Path ke direktori MQL5/Files milik MT5 lokal. Mengambil nilai dari "
        f"{MT5_FILES_DIR_ENV} atau auto-detect instalasi Wine default."
    ),
)
@click.option(
    "--mt5-symbol-suffix",
    "mt5_symbol_suffix",
    default=None,
    help=(
        f"Suffix simbol broker MT5 (case-sensitive, mis. 'm' untuk EURUSDm). "
        f"Fallback ke {MT5_SYMBOL_SUFFIX_ENV}."
    ),
)
@click.option(
    "--mt5-timeout",
    "mt5_timeout_seconds",
    type=float,
    default=None,
    help=(
        f"Batas tunggu (detik) respons bridge MT5 (default {cfg.DEFAULT_MT5_TIMEOUT_SECONDS:g}s). "
        f"Fallback ke {MT5_TIMEOUT_ENV}."
    ),
)
@click.option(
    "--htf-candles",
    type=int,
    default=cfg.DEFAULT_HTF_CANDLES,
    show_default=True,
    help="Number of CLOSED HTF-interval candles in the HTF raw table (>= 10).",
)
@click.option(
    "--mtf-candles",
    type=int,
    default=cfg.DEFAULT_MTF_CANDLES,
    show_default=True,
    help="Number of CLOSED MTF-interval candles in the MTF raw table (>= 10).",
)
@click.option(
    "--ltf-candles",
    type=int,
    default=cfg.DEFAULT_LTF_CANDLES,
    show_default=True,
    help="Number of CLOSED LTF-interval candles in the LTF raw table (>= 10).",
)
@click.option(
    "--full-candles",
    is_flag=True,
    default=False,
    help="Render the full analysis window of closed candles in the raw candle tables.",
)
@click.option(
    "--preset",
    "--style",
    "preset",
    type=click.Choice(list(cfg.TIMEFRAME_PRESETS.keys()), case_sensitive=False),
    default=None,
    help=(
        "Preset gaya trading multi-timeframe: intraday (1d/1h/15m, default), "
        "sniper (4h/1h/5m), balanced (4h/1h/15m), swing (1d/4h/1h), scalp (1h/15m/5m). "
        "Lihat jadwal jam saran QT tiap preset lewat --qt-schedule."
    ),
)
@click.option(
    "--htf-interval",
    type=str,
    default=cfg.HTF_INTERVAL,
    show_default=True,
    help=(
        "Candle interval for the HTF series (e.g. 1d, 4h). Mapped per provider "
        "via --provider. Allowed: " + ", ".join(cfg.BINANCE_INTERVALS) + "."
    ),
)
@click.option(
    "--mtf-interval",
    type=str,
    default=cfg.MTF_INTERVAL,
    show_default=True,
    help=(
        "Candle interval for the MTF series (e.g. 4h, 2h). Mapped per provider "
        "via --provider. Allowed: " + ", ".join(cfg.BINANCE_INTERVALS) + "."
    ),
)
@click.option(
    "--ltf-interval",
    type=str,
    default=cfg.LTF_INTERVAL,
    show_default=True,
    help=(
        "Candle interval for the LTF series (e.g. 1h, 15m). Mapped per provider "
        "via --provider. Allowed: " + ", ".join(cfg.BINANCE_INTERVALS) + "."
    ),
)
@click.option(
    "--swing-lookback",
    type=int,
    default=cfg.DEFAULT_SWING_LOOKBACK,
    show_default=True,
    help="Fractal window size N (odd, >= 3).",
)
@click.option(
    "--distance-reference",
    type=click.Choice(list(cfg.DISTANCE_REFERENCES)),
    default=cfg.DISTANCE_REFERENCE_NEAREST,
    show_default=True,
    help="Reference swing for distance: nearest-by-price or most-recent-by-time.",
)
@click.option(
    "--no-atr",
    "no_atr",
    is_flag=True,
    default=False,
    help="Omit the ATR(14) fields from the prompt.",
)
@click.option(
    "--base-url",
    "base_url",
    default=None,
    help=(
        "Override the Binance REST host (Binance provider only). Falls back to "
        + ", ".join(cfg.DEFAULT_BASE_URLS)
        + " on connection errors / HTTP 451 / 403."
    ),
)
@click.option(
    "--output-dir",
    type=click.Path(file_okay=False),
    default=cfg.DEFAULT_OUTPUT_DIR,
    show_default=True,
    help="Directory for the generated .md prompt file.",
)
@click.option(
    "--stdout",
    "print_stdout",
    is_flag=True,
    default=False,
    help="Also print the prompt to stdout (off by default).",
)
@click.option(
    "--input-csv",
    "input_csv",
    type=click.Path(dir_okay=False),
    default=None,
    help=(
        "Run fully OFFLINE from a local OHLCV CSV (columns: "
        "open_time,open,high,low,close,volume). Feeds ALL THREE timeframes "
        "unless overridden by --htf-file/--mtf-file/--ltf-file. Network is the "
        "default."
    ),
)
@click.option(
    "--htf-file",
    "htf_file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Offline HTF candle CSV; requires --input-csv.",
)
@click.option(
    "--mtf-file",
    "mtf_file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Offline MTF candle CSV; requires --input-csv.",
)
@click.option(
    "--ltf-file",
    "ltf_file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Offline LTF candle CSV; requires --input-csv.",
)
@click.option(
    "--max-prompt-bytes",
    "max_prompt_bytes",
    type=int,
    default=None,
    help=(
        "Hard post-render size limit in bytes; exceeding it aborts with "
        "ConfigError (exit 2). Off by default."
    ),
)
@click.option(
    "--dry-run",
    "dry_run",
    is_flag=True,
    default=False,
    help=(
        "Validate config + symbol and print the resolved settings, then exit "
        "WITHOUT fetching klines or writing a file (CI/pre-flight)."
    ),
)
@click.option(
    "--candles-only",
    "--review",
    "candles_only",
    is_flag=True,
    default=False,
    help=(
        "Export raw closed candles and session price metrics to .md without "
        "the SMC/ICT prompt template (for post-trade review / journaling)."
    ),
)
@click.option(
    "--review-interval",
    "review_interval",
    type=str,
    default=cfg.DEFAULT_REVIEW_INTERVAL,
    show_default=True,
    help="Candle interval for --candles-only review mode (e.g. 1h, 15m, 4h).",
)
@click.option(
    "--review-candles",
    "review_candles",
    type=int,
    default=cfg.DEFAULT_REVIEW_CANDLES,
    show_default=True,
    help="Number of closed candles to export in --candles-only review mode (>= 5).",
)
@click.option(
    "--validate-setup",
    "--check-setup",
    "validate_setup",
    is_flag=True,
    default=False,
    help=(
        "Generate a validation prompt to check if a setup is front-runned, "
        "invalidated, triggered, or still fresh before entry."
    ),
)
@click.option(
    "--entry",
    "--entry1",
    "entry",
    type=float,
    default=None,
    help="Planned entry (Entry 1 / Aggressive) price level for --validate-setup or --review.",
)
@click.option(
    "--entry2",
    "entry2",
    type=float,
    default=None,
    help="Planned Entry 2 (Moderate / 50% CE/MT) price level for --validate-setup or --review.",
)
@click.option(
    "--tp",
    "--tp1",
    "tp",
    type=float,
    default=None,
    help="Planned take profit (TP1 / Nearest DOL) target price level for --validate-setup or --review.",
)
@click.option(
    "--tp2",
    "tp2",
    type=float,
    default=None,
    help="Planned Take Profit 2 (TP2 / Main DOL) target price level for --validate-setup or --review.",
)
@click.option(
    "--sl",
    type=float,
    default=None,
    help="Planned stop loss price level for --validate-setup or --review (optional).",
)
@click.option(
    "--direction",
    type=click.Choice(["long", "short"], case_sensitive=False),
    default=None,
    help=(
        "Planned trade direction (long or short). If omitted, automatically "
        "inferred from entry and tp."
    ),
)
@click.option(
    "--outcome",
    "--trade-result",
    "outcome",
    type=click.Choice(["Hit TP", "Hit SL", "BE", "Cut Manual"], case_sensitive=False),
    default=None,
    help="Trade outcome for post-trade review journal: 'Hit TP', 'Hit SL', 'BE', 'Cut Manual'.",
)
@click.option(
    "--notes",
    "--review-notes",
    "notes",
    type=str,
    default=None,
    help="Evaluation / journal notes for post-trade review.",
)
@click.option(
    "--exit-price",
    "--exit",
    "--hit-price",
    "exit_price",
    type=float,
    default=None,
    help=(
        "Actual exit / hit price level for post-trade review journal. "
        "Used to calculate Realized PnL points and R-Multiple. "
        "Defaults are suggested by wizard based on trade outcome (Hit TP/SL/BE)."
    ),
)
@click.option(
    "--order-status",
    "--status",
    "order_status",
    type=click.Choice(["unfilled", "filled", "partial", "pending", "triggered"], case_sensitive=False),
    default=None,
    help=(
        "Execution status of your order at the exchange: 'unfilled' (limit order pending), "
        "'partial' (E1 filled, E2 pending), or 'filled' (position active). Required for --validate-setup."
    ),
)
@click.option(
    "--unfilled",
    "unfilled",
    is_flag=True,
    default=False,
    help="Shortcut for --order-status unfilled (limit order pending, belum terjemput).",
)
@click.option(
    "--partial",
    "partial",
    is_flag=True,
    default=False,
    help="Shortcut for --order-status partial (E1 terisi, E2 masih pending).",
)
@click.option(
    "--filled",
    "filled",
    is_flag=True,
    default=False,
    help="Shortcut for --order-status filled (position active, sudah terjemput).",
)
@click.option(
    "--no-structure",
    "no_structure",
    is_flag=True,
    default=False,
    help="Nonaktifkan penyertaan ringkasan struktur Layer-A pada mode review dan validasi setup.",
)
@click.option(
    "--validate-interval",
    type=str,
    default=cfg.DEFAULT_VALIDATE_INTERVAL,
    show_default=True,
    help="Candle interval for --validate-setup (e.g. 15m, 1h, 5m).",
)
@click.option(
    "--validate-candles",
    type=int,
    default=cfg.DEFAULT_VALIDATE_CANDLES,
    show_default=True,
    help="Number of closed candles to analyze for --validate-setup (5..500).",
)
@click.option(
    "--env-file",
    "env_file",
    type=click.Path(dir_okay=False),
    default=None,
    help=(
        "Path to a .env file holding provider credentials. Defaults to '.env' "
        "in the working directory. Never overrides variables already set in "
        "the shell (precedence: flag > environment > .env)."
    ),
)
@click.option(
    "--no-dotenv",
    "no_dotenv",
    is_flag=True,
    default=False,
    help=(
        "Skip loading .env entirely. Useful for CI and for debugging so a "
        "stray local file cannot change the run."
    ),
)
@click.option(
    "--no-fallback",
    "no_fallback",
    is_flag=True,
    default=False,
    help="Nonaktifkan pengalihan otomatis antar-exchange (Strict Provider Mode).",
)
@click.option(
    "--tz",
    "local_tz",
    type=str,
    default=None,
    help=(
        "Zona waktu lokal (IANA, mis. Asia/Jakarta, Asia/Makassar, UTC) untuk "
        "panduan & warning Quarterly Theory. Default membaca env SMC_LOCAL_TZ atau Asia/Jakarta (WIB)."
    ),
)
@click.option(
    "--smt-pair",
    "smt_pair",
    type=str,
    default=None,
    help=(
        "Simbol pasangan korelasi untuk deteksi Sequential SMT (mis. XAGUSD, GBPUSD, ETHUSDT, DXY). "
        "Otomatis untuk Crypto/MT5/OANDA; opt-in untuk Twelve Data."
    ),
)
@click.option(
    "--smt-inverse",
    "smt_inverse",
    is_flag=True,
    default=False,
    help="Aktifkan mode korelasi invers untuk pasangan SSMT (otomatis aktif untuk DXY/USDX).",
)
@click.option(
    "--smt-triad",
    "smt_triad",
    is_flag=True,
    default=False,
    help="Evaluasi Triad 3-Aset penuh (mis. EURUSD vs GBPUSD + DXY, US100 vs US500 + US30, BTC vs ETH + SOL).",
)
@click.option(
    "--smt-csv",
    "smt_csv",
    type=str,
    default=None,
    help="File CSV lokal pasangan pembanding untuk perhitungan Sequential SMT secara offline (butuh --input-csv).",
)
@click.option(
    "--no-smt",
    "no_smt",
    is_flag=True,
    default=False,
    help="Nonaktifkan penarikan simbol pasangan kedua untuk kalkulasi Sequential SMT (SSMT).",
)
@click.option(
    "--qt-json",
    "qt_json",
    type=str,
    default=None,
    help="File JSON state Quarterly Theory (skema smc_qt_state.v1) dari QuarterlyTheory.pine untuk backfill & audit silang.",
)
@click.option(
    "--export-qt-json",
    "export_qt_json",
    type=str,
    default=None,
    help="Ekspor state Quarterly Theory hasil kalkulasi CLI ke file JSON berskema smc_qt_state.v1.",
)
@click.option(
    "--qt-schedule",
    "qt_schedule",
    is_flag=True,
    default=False,
    help="Tampilkan jadwal jam saran Quarterly Theory per preset gaya trading (tanpa fetch data) lalu keluar.",
)
@click.option("--debug", is_flag=True, default=False, help="Print stack traces.")
@click.version_option(version=__version__, prog_name=PROG)
def main(
    symbol: str | None,
    interactive: bool,
    preset: str | None,
    htf_candles: int,
    mtf_candles: int,
    ltf_candles: int,
    full_candles: bool,
    htf_interval: str,
    mtf_interval: str,
    ltf_interval: str,
    swing_lookback: int,
    distance_reference: str,
    no_atr: bool,
    base_url: str | None,
    output_dir: str,
    print_stdout: bool,
    input_csv: str | None,
    htf_file: str | None,
    mtf_file: str | None,
    ltf_file: str | None,
    max_prompt_bytes: int | None,
    dry_run: bool,
    provider: str,
    twelvedata_key: str | None,
    oanda_token: str | None,
    oanda_account_id: str | None,
    oanda_env: str,
    mt5_files_dir: str | None,
    mt5_symbol_suffix: str | None,
    mt5_timeout_seconds: float | None,
    candles_only: bool,
    review_interval: str,
    review_candles: int,
    validate_setup: bool,
    entry: float | None,
    tp: float | None,
    sl: float | None,
    direction: str | None,
    outcome: str | None,
    notes: str | None,
    exit_price: float | None,
    order_status: str | None,
    unfilled: bool,
    filled: bool,
    validate_interval: str,
    validate_candles: int,
    env_file: str | None,
    no_dotenv: bool,
    no_fallback: bool,
    debug: bool,
    entry2: float | None = None,
    tp2: float | None = None,
    partial: bool = False,
    no_structure: bool = False,
    local_tz: str | None = None,
    smt_pair: str | None = None,
    smt_inverse: bool = False,
    smt_triad: bool = False,
    smt_csv: str | None = None,
    no_smt: bool = False,
    qt_json: str | None = None,
    export_qt_json: str | None = None,
    qt_schedule: bool = False,
) -> None:
    """CLI entrypoint. Parses args, then delegates to :func:`run` or :func:`run_interactive_wizard`."""

    _ensure_utf8_streams()

    # .env adalah convenience layer di bawah environment shell (lihat
    # CREDENTIAL_PRECEDENCE): pemuatan dilakukan di sini sebelum run() dan wizard,
    # agar kredensial selalu siap digunakan pada seluruh jalur eksekusi CLI.
    _load_dotenv_or_warn(env_file, no_dotenv=no_dotenv)

    if qt_schedule:
        try:
            report, tz_warn = format_qt_schedule_report(
                datetime.now(timezone.utc),
                preset=preset,
                provider=provider,
                local_tz=local_tz,
            )
            if tz_warn:
                _warn(tz_warn)
            click.echo(report)
        except SmcPromptError as exc:
            _error(str(exc))
            if debug:
                traceback.print_exc()
            sys.exit(exit_code_for(exc))
        return

    # If --interactive is requested or no symbol is provided (and not in dry-run mode),
    # launch the interactive wizard.
    if interactive or (symbol is None and not dry_run):
        from .interactive import run_interactive_wizard
        try:
            run_interactive_wizard(local_tz=local_tz, runner=execute_request)
        except SmcPromptError as exc:
            _error(str(exc))
            if debug:
                traceback.print_exc()
            sys.exit(exit_code_for(exc))
        return

    resolved_symbol = "" if symbol is None else symbol

    ctx = click.get_current_context(silent=True)
    htf_arg: str | object = htf_interval
    mtf_arg: str | object = mtf_interval
    ltf_arg: str | object = ltf_interval
    if preset and ctx:
        if ctx.get_parameter_source("htf_interval") != click.core.ParameterSource.COMMANDLINE:
            htf_arg = cfg.UNSET
        if ctx.get_parameter_source("mtf_interval") != click.core.ParameterSource.COMMANDLINE:
            mtf_arg = cfg.UNSET
        if ctx.get_parameter_source("ltf_interval") != click.core.ParameterSource.COMMANDLINE:
            ltf_arg = cfg.UNSET

    base_urls = cfg.DEFAULT_BASE_URLS
    if base_url:
        remainder = tuple(
            host for host in cfg.DEFAULT_BASE_URLS if host.rstrip("/") != base_url.rstrip("/")
        )
        base_urls = (base_url,) + remainder

    try:
        execute_request(
            RunRequest(
                symbol=resolved_symbol,
                preset=preset,
                htf_candles=htf_candles,
                mtf_candles=mtf_candles,
                ltf_candles=ltf_candles,
                full_candles=full_candles,
                htf_interval=htf_arg,
                mtf_interval=mtf_arg,
                ltf_interval=ltf_arg,
                swing_lookback=swing_lookback,
                distance_reference=distance_reference,
                include_atr=not no_atr,
                output_dir=output_dir,
                print_stdout=print_stdout,
                base_urls=base_urls,
                input_csv=input_csv,
                htf_file=htf_file,
                mtf_file=mtf_file,
                ltf_file=ltf_file,
                max_prompt_bytes=max_prompt_bytes,
                dry_run=dry_run,
                provider=provider,
                credentials=ProviderCredentials(
                    twelvedata_key=twelvedata_key,
                    oanda_token=oanda_token,
                    oanda_account_id=oanda_account_id,
                    oanda_env=oanda_env,
                    mt5_files_dir=mt5_files_dir,
                    mt5_symbol_suffix=mt5_symbol_suffix,
                    mt5_timeout_seconds=mt5_timeout_seconds,
                ),
                candles_only=candles_only,
                review_interval=review_interval,
                review_candles=review_candles,
                validate_setup=validate_setup,
                entry=entry,
                tp=tp,
                sl=sl,
                direction=direction,
                outcome=outcome,
                notes=notes,
                exit_price=exit_price,
                order_status=order_status,
                unfilled=unfilled,
                filled=filled,
                validate_interval=validate_interval,
                validate_candles=validate_candles,
                no_fallback=no_fallback,
                entry2=entry2,
                tp2=tp2,
                partial=partial,
                no_structure=no_structure,
                local_tz=local_tz,
                smt_pair=smt_pair,
                smt_inverse=smt_inverse,
                smt_triad=smt_triad,
                smt_csv=smt_csv,
                no_smt=no_smt,
                qt_json=qt_json,
                export_qt_json=export_qt_json,
            )
        )
    except SmcPromptError as exc:
        _error(str(exc))
        if debug:
            traceback.print_exc()
        sys.exit(exit_code_for(exc))
    except Exception as exc:  # pragma: no cover - defensive
        _error(f"Unexpected failure: {exc}.")
        if debug:
            traceback.print_exc()
        sys.exit(exit_code_for(exc))
