"""Terminal Interactive Wizard for smc-prompt-cli.

Provides a guided, step-by-step interactive CLI interface for users
who prefer a conversational prompt instead of remembering one-liner flags.
Includes smart defaults so common configurations (like timeframes) can
be selected with a single ENTER keystroke.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from typing import Callable

import click

from . import config as cfg
from .errors import ConfigError, SmcPromptError, exit_code_for
from .mt5_source import check_mt5_heartbeat
from .provider_factory import ProviderCredentials
from .quarterly_theory import (
    QuarterlyAssessment,
    QuarterlySnapshot,
    describe_qt_moment,
    evaluate_qt_timing,
    format_alternative_presets_label,
    format_preset_schedule_local,
    format_qt_status_line,
    infer_preset_from_intervals,
)
from .request import RunRequest, RunResult


def _banner() -> None:
    """Print the interactive wizard header banner."""
    click.echo("")
    click.secho("=" * 70, fg="cyan", bold=True)
    click.secho("  SMC-PROMPT CLI - INTERACTIVE WIZARD", fg="bright_white", bold=True)
    click.secho("  Generator Payload Fakta SMC/ICT & Analisis Multi-Timeframe", fg="cyan")
    click.secho("=" * 70, fg="cyan", bold=True)
    click.echo("")


def _read_choice_index(
    options: list[tuple[str, str]],
    default_index: int,
) -> str:
    """Baca input angka pilihan ``1..len(options)`` dan kembalikan label opsi terpilih."""

    while True:
        default_val = str(default_index + 1)
        raw = click.prompt(
            click.style(f"Pilihan Anda [1-{len(options)}]", fg="bright_white"),
            default=default_val,
            show_default=True,
        ).strip()

        try:
            choice_num = int(raw)
            if 1 <= choice_num <= len(options):
                return options[choice_num - 1][0]
        except ValueError:
            pass
        click.secho(f"Input tidak valid. Masukkan angka antara 1 dan {len(options)}.", fg="red")


def _prompt_choice(
    title: str,
    options: list[tuple[str, str]],
    default_index: int = 0,
) -> str:
    """Prompt user to select one option from a numbered list."""
    click.secho(title, fg="yellow", bold=True)
    for idx, (label, desc) in enumerate(options, 1):
        suffix = click.style(" [Default]", fg="green", bold=True) if idx - 1 == default_index else ""
        click.echo(f"  {click.style(str(idx), fg='cyan', bold=True)}. {label} - {desc}{suffix}")

    return _read_choice_index(options, default_index)


def _parse_dual_float_input(raw: str) -> tuple[float | None, float | None]:
    """Parse string input harga yang bisa berupa nilai tunggal ('65000') atau pasangan ('65000, 64800')."""
    cleaned = raw.strip()
    if not cleaned:
        return None, None
    parts = [p.strip() for p in cleaned.replace("/", ",").split(",") if p.strip()]
    if not parts:
        return None, None
    try:
        val1 = float(parts[0])
    except ValueError:
        return None, None
    val2: float | None = None
    if len(parts) > 1:
        try:
            val2 = float(parts[1])
        except ValueError:
            val2 = None
    return val1, val2


def format_cli_command(
    request_or_symbol: RunRequest | str,
    *,
    provider: str = cfg.PROVIDER_BINANCE,
    input_csv: str | None = None,
    twelvedata_key: str | None = None,
    oanda_token: str | None = None,
    mt5_files_dir: str | None = None,
    mt5_symbol_suffix: str | None = None,
    action: str = "prompt",
    preset: str | None = None,
    htf_interval: str = cfg.HTF_INTERVAL,
    mtf_interval: str = cfg.MTF_INTERVAL,
    ltf_interval: str = cfg.LTF_INTERVAL,
    swing_lookback: int = cfg.DEFAULT_SWING_LOOKBACK,
    candles_only: bool = False,
    review_interval: str = cfg.DEFAULT_REVIEW_INTERVAL,
    review_candles: int = cfg.DEFAULT_REVIEW_CANDLES,
    review_direction: str | None = None,
    review_entry: float | None = None,
    review_entry2: float | None = None,
    review_sl: float | None = None,
    review_tp: float | None = None,
    review_tp2: float | None = None,
    review_outcome: str | None = None,
    review_exit: float | None = None,
    review_notes: str | None = None,
    validate_setup: bool = False,
    entry_price: float | None = None,
    entry2_price: float | None = None,
    tp_price: float | None = None,
    tp2_price: float | None = None,
    sl_price: float | None = None,
    order_status: str | None = None,
    validate_interval: str = cfg.DEFAULT_VALIDATE_INTERVAL,
    validate_candles: int = cfg.DEFAULT_VALIDATE_CANDLES,
    print_stdout: bool = False,
    local_tz: str | None = None,
) -> str:
    """Rakit perintah CLI satu baris (one-liner) ``smc-prompt`` dari :class:`RunRequest`."""

    if isinstance(request_or_symbol, RunRequest):
        req = request_or_symbol
    else:
        is_rev = action == "review" or candles_only
        is_val = action == "validate" or validate_setup
        actual_provider = cfg.PROVIDER_BINANCE if provider == "csv" else provider
        req = RunRequest(
            symbol=request_or_symbol,
            preset=preset,
            htf_interval=htf_interval,
            mtf_interval=mtf_interval,
            ltf_interval=ltf_interval,
            swing_lookback=swing_lookback,
            print_stdout=print_stdout,
            input_csv=input_csv,
            provider=actual_provider,
            credentials=ProviderCredentials(
                twelvedata_key=twelvedata_key,
                oanda_token=oanda_token,
                mt5_files_dir=mt5_files_dir,
                mt5_symbol_suffix=mt5_symbol_suffix,
            ),
            candles_only=is_rev,
            review_interval=review_interval,
            review_candles=review_candles,
            validate_setup=is_val,
            entry=review_entry if is_rev else entry_price,
            entry2=review_entry2 if is_rev else entry2_price,
            tp=review_tp if is_rev else tp_price,
            tp2=review_tp2 if is_rev else tp2_price,
            sl=review_sl if is_rev else sl_price,
            direction=review_direction if is_rev else None,
            order_status=order_status,
            outcome=review_outcome,
            notes=review_notes,
            exit_price=review_exit,
            validate_interval=validate_interval,
            validate_candles=validate_candles,
            local_tz=local_tz,
        )

    formatted_symbol = (
        req.symbol.strip() if req.provider == cfg.PROVIDER_MT5 else req.symbol.upper()
    )
    cli_parts = [f"smc-prompt {formatted_symbol}"]
    if req.input_csv:
        cli_parts.append(f"--input-csv {req.input_csv}")
    elif req.provider != cfg.PROVIDER_BINANCE:
        cli_parts.append(f"--provider {req.provider}")
    if req.credentials.twelvedata_key:
        cli_parts.append(f"--twelvedata-key {req.credentials.twelvedata_key}")
    if req.credentials.oanda_token:
        cli_parts.append(f"--oanda-token {req.credentials.oanda_token}")
    if req.credentials.mt5_files_dir:
        cli_parts.append(f'--mt5-files-dir "{req.credentials.mt5_files_dir}"')
    if req.credentials.mt5_symbol_suffix:
        cli_parts.append(f"--mt5-symbol-suffix {req.credentials.mt5_symbol_suffix}")

    if req.candles_only:
        cli_parts.append("--candles-only")
        if req.review_interval != cfg.DEFAULT_REVIEW_INTERVAL:
            cli_parts.append(f"--review-interval {req.review_interval}")
        if req.review_candles != cfg.DEFAULT_REVIEW_CANDLES:
            cli_parts.append(f"--review-candles {req.review_candles}")
        if req.direction:
            cli_parts.append(f"--direction {req.direction}")
        if req.resolved_entry1 is not None:
            cli_parts.append(f"--entry {req.resolved_entry1}")
        if req.entry2 is not None:
            cli_parts.append(f"--entry2 {req.entry2}")
        if req.sl is not None:
            cli_parts.append(f"--sl {req.sl}")
        if req.resolved_tp1 is not None:
            cli_parts.append(f"--tp {req.resolved_tp1}")
        if req.tp2 is not None:
            cli_parts.append(f"--tp2 {req.tp2}")
        if req.outcome:
            cli_parts.append(f'--outcome "{req.outcome}"')
        if req.exit_price is not None:
            cli_parts.append(f"--exit {req.exit_price}")
        if req.notes:
            clean_notes = req.notes.replace('"', '\\"')
            cli_parts.append(f'--notes "{clean_notes}"')
    elif req.validate_setup:
        cli_parts.append("--validate-setup")
        if req.resolved_entry1 is not None:
            cli_parts.append(f"--entry {req.resolved_entry1}")
        if req.entry2 is not None:
            cli_parts.append(f"--entry2 {req.entry2}")
        if req.resolved_tp1 is not None:
            cli_parts.append(f"--tp {req.resolved_tp1}")
        if req.tp2 is not None:
            cli_parts.append(f"--tp2 {req.tp2}")
        if req.sl is not None:
            cli_parts.append(f"--sl {req.sl}")
        if req.order_status == "unfilled":
            cli_parts.append("--unfilled")
        elif req.order_status == "partial":
            cli_parts.append("--partial")
        elif req.order_status == "filled":
            cli_parts.append("--filled")
        elif req.order_status:
            cli_parts.append(f"--order-status {req.order_status}")
        if req.validate_interval != cfg.DEFAULT_VALIDATE_INTERVAL:
            cli_parts.append(f"--validate-interval {req.validate_interval}")
        if req.validate_candles != cfg.DEFAULT_VALIDATE_CANDLES:
            cli_parts.append(f"--validate-candles {req.validate_candles}")
    else:
        htf_iv = cfg.HTF_INTERVAL if req.htf_interval is cfg.UNSET else str(req.htf_interval)
        mtf_iv = cfg.MTF_INTERVAL if req.mtf_interval is cfg.UNSET else str(req.mtf_interval)
        ltf_iv = cfg.LTF_INTERVAL if req.ltf_interval is cfg.UNSET else str(req.ltf_interval)
        if req.preset and req.preset != cfg.DEFAULT_PRESET:
            cli_parts.append(f"--preset {req.preset}")
            p_htf, p_mtf, p_ltf = cfg.TIMEFRAME_PRESETS[req.preset]
            if htf_iv != p_htf:
                cli_parts.append(f"--htf-interval {htf_iv}")
            if mtf_iv != p_mtf:
                cli_parts.append(f"--mtf-interval {mtf_iv}")
            if ltf_iv != p_ltf:
                cli_parts.append(f"--ltf-interval {ltf_iv}")
        else:
            if htf_iv != cfg.HTF_INTERVAL:
                cli_parts.append(f"--htf-interval {htf_iv}")
            if mtf_iv != cfg.MTF_INTERVAL:
                cli_parts.append(f"--mtf-interval {mtf_iv}")
            if ltf_iv != cfg.LTF_INTERVAL:
                cli_parts.append(f"--ltf-interval {ltf_iv}")
        if req.swing_lookback != cfg.DEFAULT_SWING_LOOKBACK:
            cli_parts.append(f"--swing-lookback {req.swing_lookback}")

    if req.print_stdout:
        cli_parts.append("--stdout")
    if req.local_tz:
        cli_parts.append(f"--tz {req.local_tz}")

    return " ".join(cli_parts)


_QT_LEVEL_STYLES: dict[str, tuple[str, str]] = {
    "IDEAL": ("IDEAL", "bright_green"),
    "INFO": ("INFO", "bright_cyan"),
    "WARN": ("SOFT WARNING", "bright_yellow"),
}

_QT_MENU_BADGES: dict[str, tuple[str, str]] = {
    "IDEAL": ("IDEAL", "bright_green"),
    "INFO": ("INFO", "bright_cyan"),
    "WARN": ("WARN", "bright_yellow"),
}


def _prompt_preset_choice(
    title: str,
    options: list[tuple[str, str]],
    *,
    default_index: int = 0,
    snap: QuarterlySnapshot,
    provider: str,
    assessments: dict[str, QuarterlyAssessment],
) -> str:
    """Tampilkan pilihan preset gaya trading beserta badge status QT & jam saran lokal."""

    click.secho(title, fg="yellow", bold=True)
    show_live_badge = provider != "csv"
    for idx, (label, desc) in enumerate(options, 1):
        default_suffix = (
            click.style(" [Default]", fg="green", bold=True)
            if idx - 1 == default_index
            else ""
        )
        badge_suffix = ""
        if label != "custom" and show_live_badge and label in assessments:
            level = assessments[label].level
            badge_text, badge_color = _QT_MENU_BADGES.get(level, (level, "cyan"))
            badge_suffix = " " + click.style(f"[{badge_text}]", fg=badge_color, bold=True)

        click.echo(
            f"  {click.style(str(idx), fg='cyan', bold=True)}. "
            f"{label} - {desc}{default_suffix}{badge_suffix}"
        )
        if label != "custom":
            rec_hours = format_preset_schedule_local(label, snap)
            if rec_hours:
                click.echo(
                    f"     {click.style(f'Jam pas ({snap.local_tz_abbr}):', fg='bright_black')} "
                    f"{click.style(rec_hours, fg='white')}"
                )

    return _read_choice_index(options, default_index)


def _print_qt_assessment_box(assessment: QuarterlyAssessment) -> None:
    """Cetak evaluasi timing Quarterly Theory non-blocking di Wizard."""

    badge, color = _QT_LEVEL_STYLES.get(assessment.level, ("INFO", "cyan"))
    click.secho(f"  [{badge} QT] {assessment.headline}", fg=color, bold=True)
    click.echo(f"    {assessment.detail}")
    if assessment.recommended_hours_local:
        slot_part = f" · Terdekat: {assessment.next_slot_hint}" if assessment.next_slot_hint else ""
        click.echo(
            f"    Jam pas {assessment.preset.upper()} ({assessment.snapshot.local_tz_abbr}): "
            f"{assessment.recommended_hours_local}{slot_part}"
        )
    click.secho(f"    -> {assessment.next_ideal_hint}", fg="cyan")
    if assessment.alternative_presets:
        label_text = format_alternative_presets_label(assessment.alternative_level)
        if assessment.alternative_level == "IDEAL":
            alt_label = f"Alternatif saat ini [{label_text}]"
            alt_color = "bright_green"
        else:
            alt_label = f"Alternatif saat ini ({label_text})"
            alt_color = "cyan"
        click.secho(
            f"    -> {alt_label}: {', '.join(assessment.alternative_presets)}",
            fg=alt_color,
        )
    for note in assessment.extra_notes:
        click.secho(f"    * {note}", fg="yellow")


def run_interactive_wizard(
    *,
    local_tz: str | None = None,
    runner: Callable[[RunRequest], RunResult] | None = None,
) -> None:
    """Jalankan wizard terminal interaktif lalu eksekusi :class:`RunRequest` melalui ``runner``."""
    if runner is None:
        raise ConfigError("Runner eksekusi wizard tidak tersedia.")
    try:
        _banner()
        wizard_now = datetime.now(timezone.utc)
        qt_snap, qt_tz_warn = describe_qt_moment(wizard_now, local_tz=local_tz)
        if qt_tz_warn:
            click.secho(f"  [!] {qt_tz_warn}", fg="yellow")
        click.secho(f"  [Waktu & QT] {format_qt_status_line(qt_snap)}", fg="bright_cyan")
        click.echo("")

        # Step 1: Pilih Sumber Data (Data Provider)
        provider_options = [
            (cfg.PROVIDER_BINANCE, "Binance Futures (Crypto USDT-M, otomatis fallback jika terblokir)"),
            (cfg.PROVIDER_BITUNIX, "Bitunix Futures (Crypto USDT-M, tanpa API key)"),
            (cfg.PROVIDER_MEXC, "MEXC Futures (Crypto USDT-M, tanpa API key)"),
            (cfg.PROVIDER_GATE, "Gate.io Futures (Crypto USDT-M, tanpa API key)"),
            (cfg.PROVIDER_TWELVEDATA, "Twelve Data (Spot Forex & Logam Mulia seperti XAUUSD)"),
            (cfg.PROVIDER_OANDA, "OANDA (Spot Forex & Logam Mulia seperti XAUUSD)"),
            (cfg.PROVIDER_MT5, "MetaTrader 5 Lokal (Forex/Gold/Indeks langsung dari broker MT5 kamu)"),
            ("csv", "Offline CSV (Membaca file data lokal di komputer)"),
        ]
        provider = _prompt_choice(
            "[Langkah 1/5] Pilih Sumber Data (Data Provider):",
            provider_options,
            default_index=0,
        )
        click.echo("")

        # Step 2: Simbol / Ticker
        default_symbol = "BTCUSDT"
        symbol_hint = "Contoh: BTCUSDT, ETHUSDT, SOLUSDT"
        if provider in (cfg.PROVIDER_TWELVEDATA, cfg.PROVIDER_OANDA, cfg.PROVIDER_MT5):
            default_symbol = "XAUUSD"
            symbol_hint = "Contoh: XAUUSD, EURUSD, GBPUSD"

        input_csv: str | None = None
        if provider == "csv":
            click.secho("[Langkah 2/5] Tentukan Berkas CSV Lokal:", fg="yellow", bold=True)
            input_csv = click.prompt(
                click.style("Path file CSV (kolom: open_time,open,high,low,close,volume)", fg="bright_white"),
                type=click.Path(exists=True, dir_okay=False),
            ).strip()
            symbol = click.prompt(
                click.style("Label Simbol Aset", fg="bright_white"),
                default="BTCUSDT",
            ).strip().upper()
        else:
            click.secho(f"[Langkah 2/5] Masukkan Ticker / Simbol ({symbol_hint}):", fg="yellow", bold=True)
            entered_symbol = click.prompt(
                click.style("Ticker Simbol", fg="bright_white"),
                default=default_symbol,
            ).strip()
            # Pertahankan kapitalisasi asli untuk MT5 karena suffix broker bisa case-sensitive (mis. EURUSDm).
            symbol = entered_symbol if provider == cfg.PROVIDER_MT5 else entered_symbol.upper()
        click.echo("")

        # Validasi kredensial provider jika diperlukan (Twelve Data / OANDA)
        twelvedata_key: str | None = None
        oanda_token: str | None = None
        oanda_account_id: str | None = None
        oanda_env: str = cfg.OANDA_ENV_PRACTICE
        mt5_files_dir: str | None = None
        mt5_symbol_suffix: str | None = None

        if provider == cfg.PROVIDER_TWELVEDATA:
            existing_key = os.environ.get("TWELVEDATA_API_KEY", "").strip()
            if not existing_key:
                click.secho(
                    "  [!] TWELVEDATA_API_KEY tidak terdeteksi di .env maupun shell environment.",
                    fg="yellow",
                    bold=True,
                )
                twelvedata_key = click.prompt(
                    click.style("  Masukkan Twelve Data API Key", fg="bright_white"),
                    type=str,
                ).strip()

        elif provider == cfg.PROVIDER_OANDA:
            existing_token = os.environ.get("OANDA_API_TOKEN", "").strip()
            if not existing_token:
                click.secho(
                    "  [!] OANDA_API_TOKEN tidak terdeteksi di .env maupun shell environment.",
                    fg="yellow",
                    bold=True,
                )
                oanda_token = click.prompt(
                    click.style("  Masukkan OANDA API Token", fg="bright_white"),
                    type=str,
                ).strip()
            oanda_account_id = os.environ.get("OANDA_ACCOUNT_ID", "").strip() or None

        elif provider == cfg.PROVIDER_MT5:
            env_mt5_dir = os.environ.get("MT5_FILES_DIR", "").strip()
            candidate_dir = env_mt5_dir or cfg.default_mt5_files_dir()
            if not os.path.isdir(candidate_dir):
                click.secho(
                    f"  [!] Direktori MQL5/Files MT5 tidak ditemukan di '{candidate_dir}'.",
                    fg="yellow",
                    bold=True,
                )
                mt5_files_dir = click.prompt(
                    click.style("  Masukkan path direktori MQL5/Files MT5", fg="bright_white"),
                    type=click.Path(exists=True, file_okay=False),
                ).strip()
            else:
                mt5_files_dir = env_mt5_dir or None

            active_dir = mt5_files_dir or candidate_dir
            hb_active, hb_path, hb_age = check_mt5_heartbeat(active_dir)
            if hb_active:
                click.secho(f"  [+] Bridge MT5 terdeteksi aktif di: {active_dir}", fg="green")
            elif hb_age is not None:
                click.secho(
                    f"  [!] Heartbeat Service SmcPromptBridge sudah kedaluwarsa ({hb_age:.0f}s lalu).\n"
                    f"      Pastikan MT5 aktif dan Service SmcPromptBridge berjalan.",
                    fg="yellow",
                )
            else:
                click.secho(
                    f"  [!] Heartbeat Service SmcPromptBridge belum ditemukan di '{hb_path}'.\n"
                    f"      Pastikan MT5 aktif dan Service SmcPromptBridge berjalan.",
                    fg="yellow",
                )

            env_suffix = os.environ.get("MT5_SYMBOL_SUFFIX", "").strip()
            entered_suffix = click.prompt(
                click.style("  Suffix simbol broker MT5 (mis. 'm' untuk EURUSDm, Enter jika tidak ada)", fg="bright_white"),
                default=env_suffix,
                show_default=bool(env_suffix),
            ).strip()
            mt5_symbol_suffix = entered_suffix or None

        # Step 3: Mode Tindakan / Mau Ngapain
        action_options = [
            ("prompt", "Generate Prompt SMC/ICT (Trend, FVG, Liquidity Swings untuk LLM)"),
            ("review", "Review Pasca-Trade / Ekspor Candlestick Mentah (--candles-only)"),
            ("validate", "Validasi Setup / Checklist Sebelum Entry (--validate-setup)"),
        ]
        action = _prompt_choice(
            "[Langkah 3/5] Mau ngapain? (Pilih Mode Tindakan):",
            action_options,
            default_index=0,
        )
        click.echo("")

        # Step 4: Timeframe & Parameter (Smart Defaults)
        htf_interval = cfg.HTF_INTERVAL
        mtf_interval = cfg.MTF_INTERVAL
        ltf_interval = cfg.LTF_INTERVAL
        htf_candles = cfg.DEFAULT_HTF_CANDLES
        mtf_candles = cfg.DEFAULT_MTF_CANDLES
        ltf_candles = cfg.DEFAULT_LTF_CANDLES
        swing_lookback = cfg.DEFAULT_SWING_LOOKBACK

        candles_only = False
        review_interval = cfg.DEFAULT_REVIEW_INTERVAL
        review_candles = cfg.DEFAULT_REVIEW_CANDLES
        review_direction: str | None = None
        review_entry: float | None = None
        review_entry2: float | None = None
        review_sl: float | None = None
        review_tp: float | None = None
        review_tp2: float | None = None
        review_outcome: str | None = None
        review_notes: str | None = None
        review_exit: float | None = None     # Level Exit / Harga Hit riil

        validate_setup = False
        entry_price: float | None = None
        entry2_price: float | None = None
        tp_price: float | None = None
        tp2_price: float | None = None
        sl_price: float | None = None
        order_status: str | None = None
        validate_interval = cfg.DEFAULT_VALIDATE_INTERVAL
        validate_candles = cfg.DEFAULT_VALIDATE_CANDLES

        selected_preset: str | None = cfg.DEFAULT_PRESET
        qt_assessment = None

        if action == "prompt":
            click.secho("[Langkah 4/5] Pengaturan Timeframe & Template Gaya Trading:", fg="yellow", bold=True)
            step_now = datetime.now(timezone.utc)
            step_snap, _ = describe_qt_moment(step_now, local_tz=local_tz)
            click.secho(f"  Konteks QT saat ini: {format_qt_status_line(step_snap)}", fg="cyan")
            preset_options = [
                ("intraday", "Intraday Konservatif (1d / 1h / 15m) - Target PDH/PDL, filter noise"),
                ("sniper", "Intraday Sniper / Killzone (4h / 1h / 5m) - Cepat tanggap 4H, entry presisi 5m tight SL"),
                ("balanced", "Intraday Seimbang (4h / 1h / 15m) - Rasio harmonis 4x fraktal"),
                ("swing", "Swing Trading (1d / 4h / 1h) - Trend makro beberapa hari s.d. minggu"),
                ("scalp", "Scalping Cepat (1h / 15m / 5m) - Eksekusi menit, session extremes"),
                ("custom", "Kustom Timeframe - Tentukan HTF, MTF, dan LTF sendiri"),
            ]
            preset_assessments: dict[str, QuarterlyAssessment] = {}
            if provider != "csv":
                for p_key in cfg.TIMEFRAME_PRESETS:
                    p_ass, _ = evaluate_qt_timing(
                        step_now,
                        preset=p_key,
                        provider=provider,
                        local_tz=local_tz,
                    )
                    preset_assessments[p_key] = p_ass

            chosen_style = _prompt_preset_choice(
                "Pilih Template Gaya Trading:",
                preset_options,
                default_index=0,
                snap=step_snap,
                provider=provider,
                assessments=preset_assessments,
            )
            if chosen_style != "custom":
                selected_preset = chosen_style
                htf_interval, mtf_interval, ltf_interval = cfg.TIMEFRAME_PRESETS[chosen_style]
                click.echo(f"  * Template aktif: {click.style(chosen_style.upper(), fg='cyan', bold=True)} ({htf_interval} / {mtf_interval} / {ltf_interval})")
                if provider != "csv":
                    qt_assessment = preset_assessments.get(chosen_style)
                    if qt_assessment is None:
                        qt_assessment, _ = evaluate_qt_timing(
                            step_now,
                            preset=selected_preset,
                            provider=provider,
                            local_tz=local_tz,
                        )
                    _print_qt_assessment_box(qt_assessment)
            else:
                selected_preset = None
                htf_interval = click.prompt("HTF interval (e.g. 1d, 4h)", default=htf_interval)
                mtf_interval = click.prompt("MTF interval (e.g. 4h, 2h)", default=mtf_interval)
                ltf_interval = click.prompt("LTF interval (e.g. 1h, 15m)", default=ltf_interval)
                swing_lookback = int(click.prompt("Swing lookback N (ganjil >= 3)", type=int, default=swing_lookback))
                if provider != "csv":
                    inferred = infer_preset_from_intervals(
                        htf_interval, mtf_interval, ltf_interval
                    )
                    if inferred is not None:
                        qt_assessment, _ = evaluate_qt_timing(
                            step_now,
                            preset=inferred,
                            provider=provider,
                            local_tz=local_tz,
                        )
                        _print_qt_assessment_box(qt_assessment)

        elif action == "review":
            candles_only = True
            click.secho("[Langkah 4/5] Pengaturan Review Pasca-Trade:", fg="yellow", bold=True)
            click.echo(f"  Setelan default: Interval {click.style(review_interval, fg='cyan')}, Jumlah {click.style(str(review_candles), fg='cyan')} candle")
            use_default_review = click.confirm(
                click.style("Gunakan setelan default di atas?", fg="bright_white"),
                default=True,
            )
            if not use_default_review:
                review_interval = click.prompt("Interval candle (e.g. 1h, 15m, 4h)", default=review_interval)
                review_candles = click.prompt("Jumlah closed candle yang diekspor", type=int, default=review_candles)

            click.echo("")
            fill_journal = click.confirm(
                click.style("Ingin melengkapi jurnal & evaluasi trade sekarang? (Tekan Enter jika Ya)", fg="bright_white", bold=True),
                default=True,
            )
            if fill_journal:
                click.secho("  --- Input Data Jurnal & Evaluasi Trade ---", fg="cyan")
                dir_opts = [
                    ("long", "Long (Beli / Naik)"),
                    ("short", "Short (Jual / Turun)"),
                ]
                review_direction = _prompt_choice("Arah Posisi:", dir_opts, default_index=0)

                entry_input = click.prompt(
                    "Level Entry (harga masuk, kosongkan jika belum ada)",
                    default="",
                    show_default=False,
                ).strip()
                review_entry, review_entry2 = _parse_dual_float_input(entry_input)

                sl_input = click.prompt(
                    "Stop Loss (SL) (opsional, kosongkan jika belum ada)",
                    default="",
                    show_default=False,
                ).strip()
                review_sl, _ = _parse_dual_float_input(sl_input)

                tp_input = click.prompt(
                    "Take Profit (TP) (opsional, kosongkan jika belum ada)",
                    default="",
                    show_default=False,
                ).strip()
                review_tp, review_tp2 = _parse_dual_float_input(tp_input)

                # Verifikasi konsistensi trade plan secara proaktif jika data esensial diisi
                if review_entry is not None and (review_sl is not None or review_tp is not None):
                    try:
                        from .trade_plan import build_trade_plan
                        build_trade_plan(
                            entry1=review_entry,
                            entry2=review_entry2,
                            tp1=review_tp,
                            tp2=review_tp2,
                            sl=review_sl,
                            direction=review_direction,
                        )
                    except SmcPromptError as err:
                        click.secho(f"  [!] Perhatian susunan setup: {err}", fg="yellow")

                outcome_opts = [
                    ("Hit TP", "Hit TP (Target Profit Tercapai)"),
                    ("Hit SL", "Hit SL (Stop Loss Kena)"),
                    ("BE", "BE (Break-Even / Impas)"),
                    ("Cut Manual", "Cut Manual (Ditutup Manual Sebelum TP/SL)"),
                ]
                review_outcome = _prompt_choice("Hasil Akhir Trade:", outcome_opts, default_index=0)

                # Prompt Level Exit / Harga Hit dengan smart default berbasis outcome
                exit_default = ""
                exit_default_hint = "kosongkan jika belum ada"
                if review_outcome == "Hit TP" and review_tp is not None:
                    exit_default = str(review_tp)
                    exit_default_hint = f"default TP = {review_tp}"
                elif review_outcome == "Hit SL" and review_sl is not None:
                    exit_default = str(review_sl)
                    exit_default_hint = f"default SL = {review_sl}"
                elif review_outcome == "BE" and review_entry is not None:
                    exit_default = str(review_entry)
                    exit_default_hint = f"default Entry = {review_entry}"

                exit_prompt_label = f"Level Exit / Harga Hit ({exit_default_hint})"
                exit_input = click.prompt(
                    exit_prompt_label,
                    default=exit_default,
                    show_default=bool(exit_default),
                ).strip()
                if exit_input:
                    try:
                        review_exit = float(exit_input)
                    except ValueError:
                        review_exit = None

                notes_input = click.prompt(
                    "Evaluasi / Catatan (misal: reaksi harga di FVG, liquidity sweep, dll.)",
                    default="",
                    show_default=False,
                ).strip()
                if notes_input:
                    review_notes = notes_input

        elif action == "validate":
            validate_setup = True
            click.secho("[Langkah 4/5] Parameter Setup Validasi (SMC v2):", fg="yellow", bold=True)
            while True:
                entry_price = click.prompt("Harga Rencana Entry 1 (Aggressive / Proximal Edge)", type=float)

                e2_input = click.prompt(
                    "Harga Rencana Entry 2 (Moderate / 50% CE/MT, opsional - Enter jika single entry)",
                    default="",
                    show_default=False,
                ).strip()
                if e2_input:
                    try:
                        entry2_price = float(e2_input)
                    except ValueError:
                        entry2_price = None
                else:
                    entry2_price = None

                tp_price = click.prompt("Harga Target TP1 (Nearest DOL)", type=float)

                tp2_input = click.prompt(
                    "Harga Target TP2 (Main DOL, opsional - Enter jika tidak ada)",
                    default="",
                    show_default=False,
                ).strip()
                if tp2_input:
                    try:
                        tp2_price = float(tp2_input)
                    except ValueError:
                        tp2_price = None
                else:
                    tp2_price = None

                sl_input = click.prompt("Harga Stop Loss (opsional, kosongkan jika belum ada)", default="", show_default=False).strip()
                if sl_input:
                    try:
                        sl_price = float(sl_input)
                    except ValueError:
                        sl_price = None
                else:
                    sl_price = None

                # Verifikasi konsistensi hierarki harga secara proaktif
                try:
                    from .trade_plan import build_trade_plan
                    build_trade_plan(
                        entry1=entry_price,
                        entry2=entry2_price,
                        tp1=tp_price,
                        tp2=tp2_price,
                        sl=sl_price,
                    )
                    break
                except SmcPromptError as err:
                    click.echo("")
                    click.secho(f"[!] Parameter setup tidak valid: {err}", fg="bright_red", bold=True)
                    click.secho("    Tips: Pastikan jumlah digit/desimal konsisten dan posisi SL/TP logis terhadap Entry.", fg="yellow")
                    retry = click.confirm(
                        click.style("    Masukkan ulang parameter setup?", fg="bright_white", bold=True),
                        default=True,
                    )
                    if not retry:
                        click.secho("Proses dibatalkan oleh pengguna.", fg="yellow")
                        return
                    click.echo("")

            status_opts = [
                ("unfilled", "Belum Terjemput (Limit order pending di bursa)"),
                ("partial", "Terisi Sebagian (Entry 1 aktif 40%, Entry 2 pending 60%)"),
                ("filled", "Sudah Terjemput (Posisi sedang aktif / running)"),
            ]
            order_status = _prompt_choice("Status Order Anda:", status_opts, default_index=0)

            use_default_val = click.confirm(
                f"Gunakan interval default ({validate_interval}, {validate_candles} candle)?",
                default=True,
            )
            if not use_default_val:
                validate_interval = click.prompt("Interval validasi (e.g. 15m, 5m, 1h)", default=validate_interval)
                validate_candles = click.prompt("Jumlah candle validasi", type=int, default=validate_candles)

        click.echo("")

        # Step 5: Output Preference
        click.secho("[Langkah 5/5] Opsi Tampilan Terminal:", fg="yellow", bold=True)
        print_stdout = click.confirm(
            click.style("Tampilkan seluruh isi teks prompt ke layar terminal (stdout)?", fg="bright_white"),
            default=False,
        )
        click.echo("")

        actual_provider = cfg.PROVIDER_BINANCE if provider == "csv" else provider
        resolved_entry = review_entry if action == "review" else entry_price
        resolved_entry2 = review_entry2 if action == "review" else entry2_price
        resolved_tp = review_tp if action == "review" else tp_price
        resolved_tp2 = review_tp2 if action == "review" else tp2_price
        resolved_sl = review_sl if action == "review" else sl_price
        resolved_direction = review_direction if action == "review" else None

        request = RunRequest(
            symbol=symbol,
            preset=selected_preset,
            htf_candles=htf_candles,
            mtf_candles=mtf_candles,
            ltf_candles=ltf_candles,
            htf_interval=htf_interval,
            mtf_interval=mtf_interval,
            ltf_interval=ltf_interval,
            swing_lookback=swing_lookback,
            distance_reference=cfg.DISTANCE_REFERENCE_NEAREST,
            include_atr=True,
            output_dir=cfg.DEFAULT_OUTPUT_DIR,
            print_stdout=print_stdout,
            base_urls=cfg.DEFAULT_BASE_URLS,
            input_csv=input_csv,
            provider=actual_provider,
            credentials=ProviderCredentials(
                twelvedata_key=twelvedata_key,
                oanda_token=oanda_token,
                oanda_account_id=oanda_account_id,
                oanda_env=oanda_env,
                mt5_files_dir=mt5_files_dir,
                mt5_symbol_suffix=mt5_symbol_suffix,
            ),
            candles_only=candles_only,
            review_interval=review_interval,
            review_candles=review_candles,
            validate_setup=validate_setup,
            entry=resolved_entry,
            entry2=resolved_entry2,
            tp=resolved_tp,
            tp2=resolved_tp2,
            sl=resolved_sl,
            direction=resolved_direction,
            outcome=review_outcome,
            notes=review_notes,
            exit_price=review_exit,
            order_status=order_status,
            validate_interval=validate_interval,
            validate_candles=validate_candles,
            local_tz=local_tz,
            emit_qt_warning=False,
        )

        # Rakit perintah CLI satu baris langsung dari RunRequest
        one_liner = format_cli_command(request)

        # Summary box
        click.secho("=" * 70, fg="cyan", bold=True)
        click.secho("  RINGKASAN PENGATURAN", fg="bright_white", bold=True)
        click.secho("=" * 70, fg="cyan", bold=True)
        click.echo(f"  * Sumber Data    : {click.style(cfg.provider_label(provider) if provider != 'csv' else 'Offline CSV', fg='bright_yellow', bold=True)}")
        if provider == cfg.PROVIDER_TWELVEDATA:
            key_status = "Tersedia (via .env/environment)" if not twelvedata_key else "Diberikan secara manual"
            click.echo(f"  * Twelve Data Key: {click.style(key_status, fg='cyan')}")
        elif provider == cfg.PROVIDER_OANDA:
            token_status = "Tersedia (via .env/environment)" if not oanda_token else "Diberikan secara manual"
            click.echo(f"  * Token OANDA    : {click.style(token_status, fg='cyan')}")
        elif provider == cfg.PROVIDER_MT5:
            shown_dir = mt5_files_dir or os.environ.get("MT5_FILES_DIR", "").strip() or cfg.default_mt5_files_dir()
            click.echo(f"  * MT5 Files Dir  : {click.style(shown_dir, fg='cyan')}")
            if mt5_symbol_suffix:
                click.echo(f"  * MT5 Suffix     : {click.style(mt5_symbol_suffix, fg='cyan')}")
        click.echo(f"  * Simbol Aset    : {click.style(symbol, fg='bright_green', bold=True)}")
        action_label = "SMC/ICT Prompt Generator" if action == "prompt" else ("Review Pasca-Trade" if action == "review" else "Validasi Setup")
        click.echo(f"  * Mode Tindakan  : {click.style(action_label, fg='bright_white')}")
        if action == "prompt":
            preset_badge = f" [{selected_preset.upper()}]" if selected_preset else " [CUSTOM]"
            click.echo(f"  * Timeframes     : HTF={htf_interval} ({htf_candles}c) | MTF={mtf_interval} ({mtf_candles}c) | LTF={ltf_interval} ({ltf_candles}c){preset_badge}")
            if qt_assessment is not None:
                _, qt_color = _QT_LEVEL_STYLES.get(qt_assessment.level, ("INFO", "bright_cyan"))
                click.echo(f"  * Timing QT      : {click.style(f'[{qt_assessment.level}] {qt_assessment.headline}', fg=qt_color, bold=True)}")
        elif action == "review":
            click.echo(f"  * Interval/Count : {review_interval} ({review_candles} candles)")
            if review_direction or review_entry is not None or review_outcome or review_exit is not None:
                parts = []
                if review_direction:
                    parts.append(f"Arah={review_direction.capitalize()}")
                if review_entry is not None:
                    e_str = f"{review_entry}" if review_entry2 is None else f"{review_entry}/{review_entry2}"
                    parts.append(f"Entry={e_str}")
                if review_sl is not None:
                    parts.append(f"SL={review_sl}")
                if review_tp is not None:
                    tp_str = f"{review_tp}" if review_tp2 is None else f"{review_tp}/{review_tp2}"
                    parts.append(f"TP={tp_str}")
                if review_exit is not None:
                    parts.append(f"Exit={review_exit}")
                if review_outcome:
                    parts.append(f"Hasil={review_outcome}")
                click.echo(f"  * Jurnal Trade   : {' | '.join(parts)}")
            if review_notes:
                preview = review_notes if len(review_notes) <= 50 else review_notes[:47] + "..."
                click.echo(f"  * Catatan        : {preview}")
        elif action == "validate":
            e2_desc = f", Entry2={entry2_price}" if entry2_price is not None else ""
            tp2_desc = f", TP2={tp2_price}" if tp2_price is not None else ""
            click.echo(f"  * Setup Params   : Entry1={entry_price}{e2_desc}, TP1={tp_price}{tp2_desc}, SL={sl_price or '-'}, Status={order_status}")
        click.echo(f"  * Output         : File di folder output/ & Otomatis Copy ke Clipboard")
        click.secho("-" * 70, fg="cyan")
        click.echo("  Tips: Perintah one-liner yang ekuivalen:")
        click.secho(f"    {one_liner}", fg="bright_cyan", bold=True)
        click.secho("=" * 70, fg="cyan", bold=True)
        click.echo("")

        execute = click.confirm(
            click.style("Jalankan analisis sekarang?", fg="bright_white", bold=True),
            default=True,
        )
        if not execute:
            click.secho("Proses dibatalkan oleh pengguna.", fg="yellow")
            return

        click.echo("")
        click.secho(f"[*] Menjalankan analisis untuk {symbol} via {cfg.provider_label(provider) if provider != 'csv' else 'Offline CSV'}...", fg="green", bold=True)

        runner(request)
        click.secho("\n[+] Selesai! Prompt siap dipaste (Ctrl+V) ke AI kesayangan Anda.", fg="bright_green", bold=True)

    except (click.Abort, KeyboardInterrupt):
        click.echo("")
        click.secho("Operasi dibatalkan (Ctrl+C).", fg="yellow")
        sys.exit(0)
    except SmcPromptError as exc:
        click.echo("")
        click.secho(f"[!] Error: {exc}", fg="bright_red", bold=True)
        sys.exit(exit_code_for(exc))
    except Exception as exc:  # pragma: no cover - defensive
        click.echo("")
        click.secho(f"[!] Kesalahan tak terduga: {exc}", fg="bright_red", bold=True)
        sys.exit(1)
