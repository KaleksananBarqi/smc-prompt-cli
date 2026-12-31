"""Click entrypoint dan shell terminal tipis untuk orkestrasi ``pipeline``.

``cli.py`` menangani parsing flag Click, pemuatan ``.env``, cetak ke stdout/stderr,
penulisan output ke file/clipboard, dan pemetaan exception ke exit code.
"""

from __future__ import annotations

import sys
import traceback
from datetime import datetime, timezone
from typing import Any, Sequence

import click

from . import __version__, config as cfg
from .env_loader import load_env_file
from .errors import (
    SmcPromptError,
    exit_code_for,
)
from .market_acquisition import (
    acquire_market_snapshot,
    extract_tick_size as _extract_tick_size_impl,
)
from .output import deliver
from .outlook_state import inspect_outlook_state_status
from .pipeline import (
    MT5_FILES_DIR_ENV,
    MT5_SYMBOL_SUFFIX_ENV,
    MT5_TIMEOUT_ENV,
    OANDA_ACCOUNT_ENV,
    OANDA_TOKEN_ENV,
    TWELVEDATA_KEY_ENV,
    ExecutionPlan,
    env_value as _env_value,
    evaluate_qt_status as _evaluate_cli_qt,
    execute_plan,
    prepare_plan,
    prompt_size_notes as _prompt_size_notes,
    resolve_credentials as _resolve_credentials,
    resolve_effective_qt_preset as _resolve_effective_qt_preset,
    resolve_input_files as _resolve_input_files,
    resolve_mt5_options as _resolve_mt5_options,
)
from .provider_factory import ProviderCredentials, build_provider_fetcher
from .qt_clock import (
    format_alternative_presets_label,
    format_qt_cli_custom_info,
    format_qt_schedule_report,
)
from .request import AcquisitionMode, RunRequest, RunResult
from .skill_exporter import (
    export_skill_file,
    render_analyst_skill,
    render_outlook_skill,
)

PROG = "smc-prompt"

#: Urutan prioritas kredensial (terkuat lebih dulu) antara flag CLI, env, dan ``.env``.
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


def _status(message: str) -> None:
    """Tampilkan pesan progres interaktif ke stderr tanpa mengotori stdout."""
    click.secho(message, fg="cyan", err=True)


def _error(message: str) -> None:
    click.echo(f"[{PROG}] ERROR: {message}", err=True)


def _load_dotenv_or_warn(env_file: str | None, *, no_dotenv: bool) -> None:
    """Isi ``os.environ`` dari ``.env`` di batas CLI dengan peringatan non-fatal."""

    result = load_env_file(env_file, enabled=not no_dotenv)
    if result.is_warning:
        _warn(result.warning_message())


def _extract_tick_size(entry: dict) -> str | None:
    """Ekstrak ``PRICE_FILTER.tickSize`` dari entri simbol provider."""

    return _extract_tick_size_impl(entry)


def _print_resolved_settings(plan: ExecutionPlan) -> None:
    """Cetak ringkasan konfigurasi teresolusi untuk mode ``--dry-run``."""

    config = plan.config
    request = plan.request
    offline_mode = plan.offline_mode
    htf_file = plan.offline_htf
    mtf_file = plan.offline_mtf
    ltf_file = plan.offline_ltf
    inferred_direction = plan.inferred_direction
    resolved_order_status = plan.resolved_order_status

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

    if request.outlook and plan.outlook_target is not None:
        target = plan.outlook_target
        horizon_val = plan.outlook_horizon or cfg.OUTLOOK_HORIZON_DAILY
        lines = [
            f"[{PROG}] DRY RUN — market outlook mode, no file written, no klines fetched.",
            f"[{PROG}] mode=outlook",
            f"[{PROG}] target_label={target.label}",
            f"[{PROG}] symbols={', '.join(target.symbols)}",
            f"[{PROG}] asset_class={target.asset_class}",
            f"[{PROG}] flowstate_mcp={target.flowstate_mcp_hint}",
            f"[{PROG}] horizon={horizon_val}",
            f"[{PROG}] provider={config.provider}",
            f"[{PROG}] htf_interval={config.htf_interval} ({config.htf_interval_label}) "
            f"mtf_interval={config.mtf_interval} ({config.mtf_interval_label})",
            f"[{PROG}] htf_candles={config.htf_candles} mtf_candles={config.mtf_candles}",
            f"[{PROG}] prompt_mode={config.prompt_mode} "
            f"render_candles={config.htf_render_candles}/{config.mtf_render_candles}",
            f"[{PROG}] output_dir={config.output_dir} stdout={request.print_stdout}",
        ]
        if request.outlook_state:
            state_status, state_warns = inspect_outlook_state_status(
                request.outlook_state,
                now_utc=datetime.now(timezone.utc),
                expected_horizon=horizon_val,
            )
            lines.append(f"[{PROG}] outlook_state={request.outlook_state} ({state_status})")
            for st_warn in state_warns:
                lines.append(f"[{PROG}] WARN: {st_warn}")
        for line in lines:
            click.echo(line, err=True)
        return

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
            f"[{PROG}] prompt_mode={config.prompt_mode}",
            f"[{PROG}] output_dir={config.output_dir} stdout={request.print_stdout}",
        ]
        if request.outlook_state:
            state_status, state_warns = inspect_outlook_state_status(
                request.outlook_state,
                now_utc=datetime.now(timezone.utc),
                expected_horizon=horizon_val,
            )
            lines.append(f"[{PROG}] outlook_state={request.outlook_state} ({state_status})")
            for st_warn in state_warns:
                lines.append(f"[{PROG}] WARN: {st_warn}")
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
        f"[{PROG}] prompt_mode={config.prompt_mode} "
        f"render_candles={config.htf_render_candles}/{config.mtf_render_candles}/{config.ltf_render_candles}",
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


def _deliver_mode_output(
    text: str,
    *,
    config: cfg.Config,
    generated_at: datetime,
    print_stdout: bool,
    warnings: Sequence[str],
    mode: AcquisitionMode,
    outlook_horizon: str | None = None,
) -> RunResult:
    """Tulis hasil ke stdout/file/clipboard dan kembalikan :class:`RunResult`."""

    if print_stdout:
        click.echo(text, nl=False)

    is_review = mode == "candles_only"
    is_validation = mode == "validate_setup"
    is_outlook = mode == "outlook"
    result = deliver(
        text,
        symbol=config.symbol,
        output_dir=config.output_dir,
        moment=generated_at,
        is_review=is_review,
        is_validation=is_validation,
        is_outlook=is_outlook,
        outlook_horizon=outlook_horizon,
    )
    output_path = str(result.output_path)
    if is_outlook:
        label = "Market outlook prompt"
    elif is_review:
        label = "Candle review"
    elif is_validation:
        label = "Setup validation prompt"
    else:
        label = "Prompt"
    click.echo(f"[{PROG}] {label} written to {output_path}.", err=True)
    if not is_review:
        size_bytes, approx_tokens = cfg.estimate_prompt_size(text)
        click.echo(
            f"[{PROG}] Size: {size_bytes:,} bytes (~{approx_tokens:,} tokens, mode={config.prompt_mode}).",
            err=True,
        )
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


def execute_request(
    request: RunRequest,
    *,
    source_factory: Any = None,
) -> RunResult:
    """Jalankan ``RunRequest`` melalui deep module ``pipeline`` dan serahkan output ke shell."""

    plan = prepare_plan(request)

    if plan.request.dry_run:
        _print_resolved_settings(plan)
        return RunResult("", "", False, False, (), dry_run=True)

    output = execute_plan(
        plan,
        source_factory=source_factory or build_provider_fetcher,
        snapshot_acquirer=acquire_market_snapshot,
        status_callback=_status,
        warn_callback=_warn,
        info_callback=_info,
    )

    return _deliver_mode_output(
        output.text,
        config=output.config,
        generated_at=output.generated_at,
        print_stdout=plan.request.print_stdout,
        warnings=output.warnings,
        mode=output.mode,
        outlook_horizon=plan.outlook_horizon,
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
    validate_candles: int | object = cfg.UNSET,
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
    prompt_mode: str | None = None,
    outlook: bool = False,
    horizon: str = cfg.OUTLOOK_HORIZON_DAILY,
    outlook_state: str | None = None,
    provider_explicit: bool = False,
) -> RunResult:
    """Wrapper kompatibilitas untuk :func:`execute_request` berbasis :class:`RunRequest`."""

    validate_candles_explicit = validate_candles is not cfg.UNSET
    resolved_validate_candles = (
        cfg.DEFAULT_VALIDATE_CANDLES
        if validate_candles is cfg.UNSET
        else int(validate_candles)
    )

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
        validate_candles=resolved_validate_candles,
        validate_candles_explicit=validate_candles_explicit,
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
        prompt_mode=prompt_mode,
        outlook=outlook,
        horizon=horizon,
        outlook_state=outlook_state,
        provider_explicit=provider_explicit,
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
        "Gunakan prefiks '!' untuk invers per-pair (mis. GBPUSD,!USDCHF). "
        "Otomatis untuk Crypto/MT5/OANDA/Bitunix CFD; opt-in untuk Twelve Data."
    ),
)
@click.option(
    "--smt-inverse",
    "smt_inverse",
    is_flag=True,
    default=False,
    help=(
        "Aktifkan mode korelasi invers untuk semua pasangan SSMT "
        "(diabaikan bila ada prefiks '!' per-pair pada --smt-pair; otomatis aktif untuk DXY/USDX)."
    ),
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
@click.option(
    "--prompt-mode",
    "prompt_mode",
    type=click.Choice(list(cfg.PROMPT_MODES), case_sensitive=False),
    default=None,
    help=(
        "Mode ukuran prompt: 'full' (default lengkap, kompatibel penuh), "
        "'compact' (hemat ~55-60% token, mandiri), atau 'payload-only' "
        "(hemat ~78-82% token, pasangkan dengan SKILL.md). Fallback ke env SMC_PROMPT_MODE."
    ),
)
@click.option(
    "--outlook",
    "--otl",
    "outlook",
    is_flag=True,
    default=False,
    help=(
        "Mode Market Outlook 2-tier (HTF+MTF tanpa LTF dan tanpa tabel setup). "
        "Target mendukung basket (crypto, fx, metals, indices), simbol tunggal, "
        "atau daftar kustom dipisah koma (maks 5 simbol). "
        "Bila digabung --export-skill, mengekspor skill smc-outlook."
    ),
)
@click.option(
    "--horizon",
    "horizon",
    type=click.Choice(list(cfg.OUTLOOK_HORIZONS), case_sensitive=False),
    default=cfg.OUTLOOK_HORIZON_DAILY,
    show_default=True,
    help="Horizon mode Market Outlook: 'daily' (1d+1h) atau 'weekly' (1w+1d).",
)
@click.option(
    "--outlook-state",
    "outlook_state",
    type=str,
    default=None,
    help=(
        "File JSON state kejadian level Outlook sebelumnya "
        "(skema smc_outlook_state.v1) untuk konteks lintas-hari."
    ),
)
@click.option(
    "--export-skill",
    "export_skill",
    type=str,
    is_flag=False,
    flag_value="-",
    default=None,
    metavar="[PATH]",
    help=(
        "Ekspor template SKILL.md kanonis ke PATH (atau '-' / tanpa nilai untuk stdout) "
        "tanpa fetch data pasar."
    ),
)
@click.option(
    "--no-frontmatter",
    "no_frontmatter",
    is_flag=True,
    default=False,
    help="Tanggalkan YAML frontmatter saat memakai --export-skill (cocok untuk Custom Gem / Claude Project).",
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
    prompt_mode: str | None = None,
    export_skill: str | None = None,
    no_frontmatter: bool = False,
    outlook: bool = False,
    horizon: str = cfg.OUTLOOK_HORIZON_DAILY,
    outlook_state: str | None = None,
) -> None:
    """CLI entrypoint. Parses args, then delegates to :func:`run` or :func:`run_interactive_wizard`."""

    _ensure_utf8_streams()

    # .env adalah convenience layer di bawah environment shell (lihat
    # CREDENTIAL_PRECEDENCE): pemuatan dilakukan di sini sebelum run() dan wizard,
    # agar kredensial selalu siap digunakan pada seluruh jalur eksekusi CLI.
    _load_dotenv_or_warn(env_file, no_dotenv=no_dotenv)

    if export_skill is not None:
        try:
            skill_kind = "outlook" if outlook else "analyst"
            skill_label = "Outlook skill" if outlook else "Analyst skill"
            skill_text = (
                render_outlook_skill(include_frontmatter=not no_frontmatter)
                if outlook
                else render_analyst_skill(include_frontmatter=not no_frontmatter)
            )
            if export_skill == "-":
                click.echo(skill_text, nl=False)
                return
            written_path = export_skill_file(
                export_skill,
                include_frontmatter=not no_frontmatter,
                skill_kind=skill_kind,
            )
            _info(f"{skill_label} written to {written_path}.")
            if print_stdout:
                click.echo(skill_text, nl=False)
        except (SmcPromptError, OSError) as exc:
            _error(str(exc))
            if debug:
                traceback.print_exc()
            sys.exit(exit_code_for(exc))
        return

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
            run_interactive_wizard(
                local_tz=local_tz,
                output_dir=output_dir,
                runner=execute_request,
            )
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
    validate_candles_explicit = bool(
        ctx
        and ctx.get_parameter_source("validate_candles")
        == click.core.ParameterSource.COMMANDLINE
    )
    provider_explicit = bool(
        ctx
        and ctx.get_parameter_source("provider")
        == click.core.ParameterSource.COMMANDLINE
    )
    if (preset or outlook) and ctx:
        if ctx.get_parameter_source("htf_interval") != click.core.ParameterSource.COMMANDLINE:
            htf_arg = cfg.UNSET
        if ctx.get_parameter_source("mtf_interval") != click.core.ParameterSource.COMMANDLINE:
            mtf_arg = cfg.UNSET
        if preset and ctx.get_parameter_source("ltf_interval") != click.core.ParameterSource.COMMANDLINE:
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
                validate_candles_explicit=validate_candles_explicit,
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
                prompt_mode=prompt_mode,
                outlook=outlook,
                horizon=horizon,
                outlook_state=outlook_state,
                provider_explicit=provider_explicit,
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
