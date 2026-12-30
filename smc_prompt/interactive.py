"""Terminal Interactive Wizard untuk ``smc-prompt-cli``.

Menyediakan antarmuka panduan bertahap di balik *seam* :class:`WizardIO`
(dengan adapter produksi :class:`ClickWizardIO` dan adapter test in-memory).
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Protocol

import click

from . import config as cfg
from .errors import ConfigError, SmcPromptError, exit_code_for
from .mt5_source import check_mt5_heartbeat
from .provider_factory import ProviderCredentials
from .qt_clock import (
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


class WizardIO(Protocol):
    """Protokol seam I/O terminal untuk memisahkan alur wizard dari Click."""

    def prompt(self, text: Any, **kwargs: Any) -> Any: ...

    def confirm(self, text: Any, **kwargs: Any) -> bool: ...

    def echo(self, message: Any = "", **kwargs: Any) -> None: ...

    def secho(self, message: Any = "", **kwargs: Any) -> None: ...

    def style(self, text: str, **kwargs: Any) -> str: ...


class ClickWizardIO:
    """Adapter I/O terminal produksi berbasis ``click``."""

    def prompt(self, text: Any, **kwargs: Any) -> Any:
        return click.prompt(text, **kwargs)

    def confirm(self, text: Any, **kwargs: Any) -> bool:
        return bool(click.confirm(text, **kwargs))

    def echo(self, message: Any = "", **kwargs: Any) -> None:
        click.echo(message, **kwargs)

    def secho(self, message: Any = "", **kwargs: Any) -> None:
        click.secho(message, **kwargs)

    def style(self, text: str, **kwargs: Any) -> str:
        return click.style(text, **kwargs)


_DEFAULT_IO = ClickWizardIO()


@dataclass(frozen=True)
class _ProviderSymbolChoice:
    provider: str
    symbol: str
    input_csv: str | None


@dataclass(frozen=True)
class _CredentialsChoice:
    credentials: ProviderCredentials


@dataclass(frozen=True)
class SmtOptions:
    """Bundel pilihan mode korelasi SMT/SSMT pada alur prompt live."""

    smt_triad: bool = False
    smt_pair: str | None = None
    smt_inverse: bool = False
    no_smt: bool = False


@dataclass(frozen=True)
class _ModeOptionsChoice:
    action: str
    selected_preset: str | None = cfg.DEFAULT_PRESET
    prompt_mode: str = cfg.PROMPT_MODE_FULL
    htf_interval: str = cfg.HTF_INTERVAL
    mtf_interval: str = cfg.MTF_INTERVAL
    ltf_interval: str = cfg.LTF_INTERVAL
    htf_candles: int = cfg.DEFAULT_HTF_CANDLES
    mtf_candles: int = cfg.DEFAULT_MTF_CANDLES
    ltf_candles: int = cfg.DEFAULT_LTF_CANDLES
    swing_lookback: int = cfg.DEFAULT_SWING_LOOKBACK
    qt_assessment: QuarterlyAssessment | None = None
    candles_only: bool = False
    review_interval: str = cfg.DEFAULT_REVIEW_INTERVAL
    review_candles: int = cfg.DEFAULT_REVIEW_CANDLES
    review_direction: str | None = None
    review_entry: float | None = None
    review_entry2: float | None = None
    review_sl: float | None = None
    review_tp: float | None = None
    review_tp2: float | None = None
    review_outcome: str | None = None
    review_notes: str | None = None
    review_exit: float | None = None
    validate_setup: bool = False
    entry_price: float | None = None
    entry2_price: float | None = None
    tp_price: float | None = None
    tp2_price: float | None = None
    sl_price: float | None = None
    order_status: str | None = None
    validate_interval: str = cfg.DEFAULT_VALIDATE_INTERVAL
    validate_candles: int = cfg.DEFAULT_VALIDATE_CANDLES
    smt_triad: bool = False
    smt_pair: str | None = None
    smt_inverse: bool = False
    no_smt: bool = False
    outlook: bool = False
    outlook_target: str | None = None
    horizon: str = cfg.OUTLOOK_HORIZON_DAILY
    provider_explicit: bool = False


def _banner(io: WizardIO) -> None:
    """Cetak header banner wizard interaktif."""

    io.echo("")
    io.secho("=" * 70, fg="cyan", bold=True)
    io.secho("  SMC-PROMPT CLI - INTERACTIVE WIZARD", fg="bright_white", bold=True)
    io.secho("  Generator Payload Fakta SMC/ICT & Analisis Multi-Timeframe", fg="cyan")
    io.secho("=" * 70, fg="cyan", bold=True)
    io.echo("")


def _read_choice_index(
    io: WizardIO,
    options: list[tuple[str, str]],
    default_index: int,
) -> str:
    """Baca input angka pilihan ``1..len(options)`` dan kembalikan label opsi terpilih."""

    while True:
        default_val = str(default_index + 1)
        raw = str(
            io.prompt(
                io.style(f"Pilihan Anda [1-{len(options)}]", fg="bright_white"),
                default=default_val,
                show_default=True,
            )
        ).strip()

        try:
            choice_num = int(raw)
            if 1 <= choice_num <= len(options):
                return options[choice_num - 1][0]
        except ValueError:
            pass
        io.secho(f"Input tidak valid. Masukkan angka antara 1 dan {len(options)}.", fg="red")


def _prompt_choice(
    io: WizardIO,
    title: str,
    options: list[tuple[str, str]],
    default_index: int = 0,
) -> str:
    """Tampilkan daftar bernomor dan minta pengguna memilih satu opsi."""

    io.secho(title, fg="yellow", bold=True)
    for idx, (label, desc) in enumerate(options, 1):
        suffix = io.style(" [Default]", fg="green", bold=True) if idx - 1 == default_index else ""
        io.echo(f"  {io.style(str(idx), fg='cyan', bold=True)}. {label} - {desc}{suffix}")

    return _read_choice_index(io, options, default_index)


def _parse_dual_float_input(raw: str) -> tuple[float | None, float | None]:
    """Parse input harga tunggal ('65000') atau pasangan ('65000, 64800')."""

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


def _parse_optional_float(raw: str) -> float | None:
    """Parse input string float opsional menjadi float atau None."""

    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _coerce_to_request(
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
    prompt_mode: str | None = None,
) -> RunRequest:
    """Normalisasi argumen ``RunRequest | str`` (termasuk kwargs legacy) ke ``RunRequest``."""

    if isinstance(request_or_symbol, RunRequest):
        return request_or_symbol
    is_rev = action == "review" or candles_only
    is_val = action == "validate" or validate_setup
    actual_provider = cfg.PROVIDER_BINANCE if provider == "csv" else provider
    return RunRequest(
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
        prompt_mode=prompt_mode,
    )


def format_cli_command(
    request_or_symbol: RunRequest | str,
    **legacy_kwargs: Any,
) -> str:
    """Rakit perintah CLI satu baris (one-liner) ``smc-prompt`` dari :class:`RunRequest`."""

    req = _coerce_to_request(request_or_symbol, **legacy_kwargs)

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

    if req.outlook:
        cli_parts.append("--otl")
        cli_parts.append(f"--horizon {req.horizon}")
        if req.htf_interval is not cfg.UNSET:
            h_htf, h_mtf = cfg.OUTLOOK_HORIZON_INTERVALS.get(
                req.horizon, cfg.OUTLOOK_HORIZON_INTERVALS[cfg.OUTLOOK_HORIZON_DAILY]
            )
            if str(req.htf_interval) != h_htf:
                cli_parts.append(f"--htf-interval {req.htf_interval}")
            if req.mtf_interval is not cfg.UNSET and str(req.mtf_interval) != h_mtf:
                cli_parts.append(f"--mtf-interval {req.mtf_interval}")
        if req.prompt_mode and req.prompt_mode.strip().lower() != cfg.PROMPT_MODE_PAYLOAD_ONLY:
            cli_parts.append(f"--prompt-mode {req.prompt_mode.strip().lower()}")
    elif req.candles_only:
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
        if req.no_smt:
            cli_parts.append("--no-smt")
        elif req.smt_triad:
            cli_parts.append("--smt-triad")
        elif req.smt_pair:
            cli_parts.append(f"--smt-pair {req.smt_pair}")
            if req.smt_inverse:
                cli_parts.append("--smt-inverse")

    if (
        not req.candles_only
        and not req.outlook
        and req.prompt_mode
        and req.prompt_mode.strip().lower() != cfg.PROMPT_MODE_FULL
    ):
        cli_parts.append(f"--prompt-mode {req.prompt_mode.strip().lower()}")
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
    io: WizardIO,
    title: str,
    options: list[tuple[str, str]],
    *,
    default_index: int = 0,
    snap: QuarterlySnapshot,
    provider: str,
    assessments: dict[str, QuarterlyAssessment],
) -> str:
    """Tampilkan pilihan preset gaya trading beserta badge status QT & jam saran lokal."""

    io.secho(title, fg="yellow", bold=True)
    show_live_badge = provider != "csv"
    for idx, (label, desc) in enumerate(options, 1):
        default_suffix = (
            io.style(" [Default]", fg="green", bold=True)
            if idx - 1 == default_index
            else ""
        )
        badge_suffix = ""
        if label != "custom" and show_live_badge and label in assessments:
            level = assessments[label].level
            badge_text, badge_color = _QT_MENU_BADGES.get(level, (level, "cyan"))
            badge_suffix = " " + io.style(f"[{badge_text}]", fg=badge_color, bold=True)

        io.echo(
            f"  {io.style(str(idx), fg='cyan', bold=True)}. "
            f"{label} - {desc}{default_suffix}{badge_suffix}"
        )
        if label != "custom":
            rec_hours = format_preset_schedule_local(label, snap)
            if rec_hours:
                io.echo(
                    f"     {io.style(f'Jam pas ({snap.local_tz_abbr}):', fg='bright_black')} "
                    f"{io.style(rec_hours, fg='white')}"
                )

    return _read_choice_index(io, options, default_index)


def _print_qt_assessment_box(io: WizardIO, assessment: QuarterlyAssessment) -> None:
    """Cetak evaluasi timing Quarterly Theory non-blocking di Wizard."""

    badge, color = _QT_LEVEL_STYLES.get(assessment.level, ("INFO", "cyan"))
    io.secho(f"  [{badge} QT] {assessment.headline}", fg=color, bold=True)
    io.echo(f"    {assessment.detail}")
    if assessment.recommended_hours_local:
        slot_part = f" · Terdekat: {assessment.next_slot_hint}" if assessment.next_slot_hint else ""
        io.echo(
            f"    Jam pas {assessment.preset.upper()} ({assessment.snapshot.local_tz_abbr}): "
            f"{assessment.recommended_hours_local}{slot_part}"
        )
    io.secho(f"    -> {assessment.next_ideal_hint}", fg="cyan")
    if assessment.alternative_presets:
        label_text = format_alternative_presets_label(assessment.alternative_level)
        if assessment.alternative_level == "IDEAL":
            alt_label = f"Alternatif saat ini [{label_text}]"
            alt_color = "bright_green"
        else:
            alt_label = f"Alternatif saat ini ({label_text})"
            alt_color = "cyan"
        io.secho(
            f"    -> {alt_label}: {', '.join(assessment.alternative_presets)}",
            fg=alt_color,
        )
    for note in assessment.extra_notes:
        io.secho(f"    * {note}", fg="yellow")


def _collect_provider_and_symbol(io: WizardIO) -> _ProviderSymbolChoice:
    """Langkah 1 & 2: kumpulkan sumber data provider dan ticker simbol/CSV."""

    provider_options = [
        (cfg.PROVIDER_BINANCE, "Binance Futures (Crypto USDT-M, otomatis fallback jika terblokir)"),
        (cfg.PROVIDER_BITUNIX, "Bitunix Futures (Crypto USDT-M, tanpa API key)"),
        (cfg.PROVIDER_MEXC, "MEXC Futures (Crypto USDT-M, tanpa API key)"),
        (cfg.PROVIDER_GATE, "Gate.io Futures (Crypto USDT-M, tanpa API key)"),
        (cfg.PROVIDER_TWELVEDATA, "Twelve Data (Spot Forex & Logam Mulia seperti XAUUSD)"),
        (cfg.PROVIDER_OANDA, "OANDA (Spot Forex & Logam Mulia seperti XAUUSD)"),
        (cfg.PROVIDER_MT5, "MetaTrader 5 Lokal (Forex/Gold/Indeks langsung dari broker MT5 kamu)"),
        (cfg.PROVIDER_BITUNIX_CFD, "Bitunix CFD / TradFi (Forex, Logam, Indeks & Komoditas — tanpa API key)"),
        ("csv", "Offline CSV (Membaca file data lokal di komputer)"),
    ]
    provider = _prompt_choice(
        io,
        "[Langkah 1/5] Pilih Sumber Data (Data Provider):",
        provider_options,
        default_index=0,
    )
    io.echo("")

    default_symbol = "BTCUSDT"
    symbol_hint = "Contoh: BTCUSDT, ETHUSDT, SOLUSDT"
    if provider in (
        cfg.PROVIDER_TWELVEDATA,
        cfg.PROVIDER_OANDA,
        cfg.PROVIDER_MT5,
    ):
        default_symbol = "XAUUSD"
        symbol_hint = "Contoh: XAUUSD, EURUSD, GBPUSD"
    elif provider == cfg.PROVIDER_BITUNIX_CFD:
        default_symbol = "XAUUSD"
        symbol_hint = "Contoh: XAUUSD, EURUSD, NAS100USD, US500USD"

    input_csv: str | None = None
    if provider == "csv":
        io.secho("[Langkah 2/5] Tentukan Berkas CSV Lokal:", fg="yellow", bold=True)
        input_csv = str(
            io.prompt(
                io.style("Path file CSV (kolom: open_time,open,high,low,close,volume)", fg="bright_white"),
                type=click.Path(exists=True, dir_okay=False),
            )
        ).strip()
        symbol = str(
            io.prompt(
                io.style("Label Simbol Aset", fg="bright_white"),
                default="BTCUSDT",
            )
        ).strip().upper()
    else:
        io.secho(f"[Langkah 2/5] Masukkan Ticker / Simbol ({symbol_hint}):", fg="yellow", bold=True)
        entered_symbol = str(
            io.prompt(
                io.style("Ticker Simbol", fg="bright_white"),
                default=default_symbol,
            )
        ).strip()
        # Pertahankan kapitalisasi asli untuk MT5 karena suffix broker bisa case-sensitive (mis. EURUSDm).
        symbol = entered_symbol if provider == cfg.PROVIDER_MT5 else entered_symbol.upper()
    io.echo("")

    return _ProviderSymbolChoice(provider=provider, symbol=symbol, input_csv=input_csv)


def _collect_credentials(io: WizardIO, *, provider: str) -> _CredentialsChoice:
    """Validasi dan kumpulkan kredensial API atau konfigurasi MT5 Lokal."""

    twelvedata_key: str | None = None
    oanda_token: str | None = None
    oanda_account_id: str | None = None
    mt5_files_dir: str | None = None
    mt5_symbol_suffix: str | None = None

    if provider == cfg.PROVIDER_TWELVEDATA:
        existing_key = os.environ.get("TWELVEDATA_API_KEY", "").strip()
        if not existing_key:
            io.secho(
                "  [!] TWELVEDATA_API_KEY tidak terdeteksi di .env maupun shell environment.",
                fg="yellow",
                bold=True,
            )
            twelvedata_key = str(
                io.prompt(
                    io.style("  Masukkan Twelve Data API Key", fg="bright_white"),
                    type=str,
                )
            ).strip()

    elif provider == cfg.PROVIDER_OANDA:
        existing_token = os.environ.get("OANDA_API_TOKEN", "").strip()
        if not existing_token:
            io.secho(
                "  [!] OANDA_API_TOKEN tidak terdeteksi di .env maupun shell environment.",
                fg="yellow",
                bold=True,
            )
            oanda_token = str(
                io.prompt(
                    io.style("  Masukkan OANDA API Token", fg="bright_white"),
                    type=str,
                )
            ).strip()
        oanda_account_id = os.environ.get("OANDA_ACCOUNT_ID", "").strip() or None

    elif provider == cfg.PROVIDER_MT5:
        env_mt5_dir = os.environ.get("MT5_FILES_DIR", "").strip()
        candidate_dir = env_mt5_dir or cfg.default_mt5_files_dir()
        if not os.path.isdir(candidate_dir):
            io.secho(
                f"  [!] Direktori MQL5/Files MT5 tidak ditemukan di '{candidate_dir}'.",
                fg="yellow",
                bold=True,
            )
            mt5_files_dir = str(
                io.prompt(
                    io.style("  Masukkan path direktori MQL5/Files MT5", fg="bright_white"),
                    type=click.Path(exists=True, file_okay=False),
                )
            ).strip()
        else:
            mt5_files_dir = env_mt5_dir or None

        active_dir = mt5_files_dir or candidate_dir
        hb_active, hb_path, hb_age = check_mt5_heartbeat(active_dir)
        if hb_active:
            io.secho(f"  [+] Bridge MT5 terdeteksi aktif di: {active_dir}", fg="green")
        elif hb_age is not None:
            io.secho(
                f"  [!] Heartbeat Service SmcPromptBridge sudah kedaluwarsa ({hb_age:.0f}s lalu).\n"
                f"      Pastikan MT5 aktif dan Service SmcPromptBridge berjalan.",
                fg="yellow",
            )
        else:
            io.secho(
                f"  [!] Heartbeat Service SmcPromptBridge belum ditemukan di '{hb_path}'.\n"
                f"      Pastikan MT5 aktif dan Service SmcPromptBridge berjalan.",
                fg="yellow",
            )

        env_suffix = os.environ.get("MT5_SYMBOL_SUFFIX", "").strip()
        entered_suffix = str(
            io.prompt(
                io.style("  Suffix simbol broker MT5 (mis. 'm' untuk EURUSDm, Enter jika tidak ada)", fg="bright_white"),
                default=env_suffix,
                show_default=bool(env_suffix),
            )
        ).strip()
        mt5_symbol_suffix = entered_suffix or None

    return _CredentialsChoice(
        credentials=ProviderCredentials(
            twelvedata_key=twelvedata_key,
            oanda_token=oanda_token,
            oanda_account_id=oanda_account_id,
            oanda_env=cfg.OANDA_ENV_PRACTICE,
            mt5_files_dir=mt5_files_dir,
            mt5_symbol_suffix=mt5_symbol_suffix,
        )
    )


def _prompt_prompt_mode(io: WizardIO) -> str:
    """Pilih mode ukuran prompt (``full`` / ``compact`` / ``payload-only``)."""

    raw_env = os.environ.get(cfg.ENV_PROMPT_MODE, "").strip()
    try:
        default_mode = cfg.normalize_prompt_mode(raw_env) if raw_env else cfg.PROMPT_MODE_FULL
    except ConfigError:
        default_mode = cfg.PROMPT_MODE_FULL
    mode_options = [
        (cfg.PROMPT_MODE_FULL, "Prompt lengkap mandiri (kompatibilitas penuh, ~11k-13k token)"),
        (cfg.PROMPT_MODE_COMPACT, "Prompt ringkas hemat ~55-60% token (rekomendasi chat sekali pakai)"),
        (
            cfg.PROMPT_MODE_PAYLOAD_ONLY,
            "Hanya data pasar hemat ~78-82% token (pasangkan dengan SKILL.md / --export-skill)",
        ),
    ]
    default_index = list(cfg.PROMPT_MODES).index(default_mode)
    return _prompt_choice(
        io,
        "Pilih Mode Ukuran Prompt (--prompt-mode):",
        mode_options,
        default_index=default_index,
    )


def _prompt_smt_options(
    io: WizardIO,
    *,
    provider: str,
    symbol: str,
) -> SmtOptions:
    """Pilihan opsional mode korelasi SMT/SSMT pada alur prompt live."""

    io.echo("")
    smt_options = [
        ("auto", "Auto 1-pair (bawaan)"),
        ("triad", "Triad 3-aset (--smt-triad)"),
        ("custom", "Custom pair (--smt-pair)"),
        ("off", "Nonaktif (--no-smt)"),
    ]
    choice = _prompt_choice(
        io,
        f"Mode Korelasi SMT/SSMT ({symbol} · {cfg.provider_label(provider)}):",
        smt_options,
        default_index=0,
    )
    if choice == "triad":
        return SmtOptions(smt_triad=True)
    if choice == "custom":
        raw_pair = str(
            io.prompt(
                io.style("  Simbol peer (pisahkan koma maks. 2, mis. GBPUSD,DXY)", fg="bright_white"),
                default="",
                show_default=False,
            )
        ).strip()
        if not raw_pair:
            return SmtOptions()
        is_inverse = io.confirm(
            io.style("  Mode invers (mis. DXY)?", fg="bright_white"),
            default=False,
        )
        return SmtOptions(smt_pair=raw_pair, smt_inverse=is_inverse)
    if choice == "off":
        return SmtOptions(no_smt=True)
    return SmtOptions()


def _collect_prompt_options(
    io: WizardIO,
    *,
    provider: str,
    local_tz: str | None,
    symbol: str = "",
    input_csv: str | None = None,
) -> _ModeOptionsChoice:
    """Langkah 4 untuk mode ``prompt``: pilih preset gaya trading atau interval kustom."""

    io.secho("[Langkah 4/5] Pengaturan Timeframe & Template Gaya Trading:", fg="yellow", bold=True)
    step_now = datetime.now(timezone.utc)
    step_snap, _ = describe_qt_moment(step_now, local_tz=local_tz)
    io.secho(f"  Konteks QT saat ini: {format_qt_status_line(step_snap)}", fg="cyan")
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
        io,
        "Pilih Template Gaya Trading:",
        preset_options,
        default_index=0,
        snap=step_snap,
        provider=provider,
        assessments=preset_assessments,
    )
    if chosen_style != "custom":
        htf_iv, mtf_iv, ltf_iv = cfg.TIMEFRAME_PRESETS[chosen_style]
        io.echo(
            f"  * Template aktif: {io.style(chosen_style.upper(), fg='cyan', bold=True)} "
            f"({htf_iv} / {mtf_iv} / {ltf_iv})"
        )
        qt_assessment = None
        if provider != "csv":
            qt_assessment = preset_assessments.get(chosen_style)
            if qt_assessment is None:
                qt_assessment, _ = evaluate_qt_timing(
                    step_now,
                    preset=chosen_style,
                    provider=provider,
                    local_tz=local_tz,
                )
            _print_qt_assessment_box(io, qt_assessment)
        selected_preset: str | None = chosen_style
        swing_lookback = cfg.DEFAULT_SWING_LOOKBACK
    else:
        htf_iv = str(io.prompt("HTF interval (e.g. 1d, 4h)", default=cfg.HTF_INTERVAL))
        mtf_iv = str(io.prompt("MTF interval (e.g. 4h, 2h)", default=cfg.MTF_INTERVAL))
        ltf_iv = str(io.prompt("LTF interval (e.g. 1h, 15m)", default=cfg.LTF_INTERVAL))
        swing_lookback = int(
            io.prompt("Swing lookback N (ganjil >= 3)", type=int, default=cfg.DEFAULT_SWING_LOOKBACK)
        )
        qt_assessment = None
        if provider != "csv":
            inferred = infer_preset_from_intervals(htf_iv, mtf_iv, ltf_iv)
            if inferred is not None:
                qt_assessment, _ = evaluate_qt_timing(
                    step_now,
                    preset=inferred,
                    provider=provider,
                    local_tz=local_tz,
                )
                _print_qt_assessment_box(io, qt_assessment)
        selected_preset = None

    smt_opts = (
        _prompt_smt_options(io, provider=provider, symbol=symbol)
        if input_csv is None and provider != "csv"
        else SmtOptions()
    )
    return _ModeOptionsChoice(
        action="prompt",
        selected_preset=selected_preset,
        htf_interval=htf_iv,
        mtf_interval=mtf_iv,
        ltf_interval=ltf_iv,
        swing_lookback=swing_lookback,
        qt_assessment=qt_assessment,
        smt_triad=smt_opts.smt_triad,
        smt_pair=smt_opts.smt_pair,
        smt_inverse=smt_opts.smt_inverse,
        no_smt=smt_opts.no_smt,
    )


def _collect_outlook_options(
    io: WizardIO,
    *,
    default_target: str,
) -> _ModeOptionsChoice:
    """Langkah 4 untuk mode ``outlook``: pilih target basket/simbol, horizon, & prompt mode."""

    io.secho("[Langkah 4/5] Pengaturan Market Outlook (OTL — tanpa setup):", fg="yellow", bold=True)
    target_options = [
        ("crypto", "Basket Kripto (BTCUSDT, ETHUSDT, SOLUSDT · auto binance)"),
        ("fx", "Basket Forex (EURUSD, GBPUSD, USDCHF · auto bitunix-cfd)"),
        ("metals", "Basket Logam (XAUUSD, XAGUSD · auto bitunix-cfd)"),
        ("indices", "Basket Indeks (NAS100, US500, US30 · auto bitunix-cfd)"),
        ("custom", f"Gunakan target sebelumnya / kustom (default: {default_target})"),
    ]
    target_choice = _prompt_choice(
        io,
        "Pilih Target Outlook:",
        target_options,
        default_index=0,
    )
    if target_choice == "custom":
        outlook_target = str(
            io.prompt(
                io.style("Simbol tunggal atau daftar dipisah koma (maks 5)", fg="bright_white"),
                default=default_target,
            )
        ).strip()
        is_basket = False
    else:
        outlook_target = target_choice
        is_basket = True

    horizon_options = [
        (cfg.OUTLOOK_HORIZON_DAILY, "Harian (HTF 1d + MTF 1h · Daily QT / Asia Q1)"),
        (cfg.OUTLOOK_HORIZON_WEEKLY, "Mingguan (HTF 1w + MTF 1d · Weekly QT / PWH-PWL)"),
    ]
    horizon = _prompt_choice(
        io,
        "Pilih Horizon Outlook:",
        horizon_options,
        default_index=0,
    )
    h_htf, h_mtf = cfg.OUTLOOK_HORIZON_INTERVALS[horizon]
    override_iv = io.confirm(
        io.style(f"Override interval default ({h_htf} + {h_mtf})?", fg="bright_white"),
        default=False,
    )
    if override_iv:
        htf_iv = str(io.prompt("HTF interval (e.g. 1d, 1w, 4h)", default=h_htf)).strip()
        mtf_iv = str(io.prompt("MTF interval (e.g. 1h, 4h, 1d)", default=h_mtf)).strip()
    else:
        htf_iv, mtf_iv = h_htf, h_mtf

    mode_options = [
        (cfg.PROMPT_MODE_PAYLOAD_ONLY, "Payload saja (default hemat token, pasangkan dgn smc-outlook)"),
        (cfg.PROMPT_MODE_COMPACT, "Compact mandiri (instruksi ringkas 5 bagian + anti-setup)"),
    ]
    selected_mode = _prompt_choice(
        io,
        "Pilih Mode Prompt Outlook:",
        mode_options,
        default_index=0,
    )

    return _ModeOptionsChoice(
        action="outlook",
        selected_preset=None,
        prompt_mode=selected_mode,
        htf_interval=htf_iv,
        mtf_interval=mtf_iv,
        outlook=True,
        outlook_target=outlook_target,
        horizon=horizon,
        provider_explicit=not is_basket,
    )


def _collect_review_options(io: WizardIO) -> _ModeOptionsChoice:
    """Langkah 4 untuk mode ``review``: interval candle dan jurnal pasca-trade."""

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
    review_exit: float | None = None

    io.secho("[Langkah 4/5] Pengaturan Review Pasca-Trade:", fg="yellow", bold=True)
    io.echo(
        f"  Setelan default: Interval {io.style(review_interval, fg='cyan')}, "
        f"Jumlah {io.style(str(review_candles), fg='cyan')} candle"
    )
    use_default_review = io.confirm(
        io.style("Gunakan setelan default di atas?", fg="bright_white"),
        default=True,
    )
    if not use_default_review:
        review_interval = str(io.prompt("Interval candle (e.g. 1h, 15m, 4h)", default=review_interval))
        review_candles = int(
            io.prompt("Jumlah closed candle yang diekspor", type=int, default=review_candles)
        )

    io.echo("")
    fill_journal = io.confirm(
        io.style("Ingin melengkapi jurnal & evaluasi trade sekarang? (Tekan Enter jika Ya)", fg="bright_white", bold=True),
        default=True,
    )
    if fill_journal:
        io.secho("  --- Input Data Jurnal & Evaluasi Trade ---", fg="cyan")
        dir_opts = [
            ("long", "Long (Beli / Naik)"),
            ("short", "Short (Jual / Turun)"),
        ]
        review_direction = _prompt_choice(io, "Arah Posisi:", dir_opts, default_index=0)

        entry_input = str(
            io.prompt(
                "Level Entry (harga masuk, kosongkan jika belum ada)",
                default="",
                show_default=False,
            )
        ).strip()
        review_entry, review_entry2 = _parse_dual_float_input(entry_input)

        sl_input = str(
            io.prompt(
                "Stop Loss (SL) (opsional, kosongkan jika belum ada)",
                default="",
                show_default=False,
            )
        ).strip()
        review_sl, _ = _parse_dual_float_input(sl_input)

        tp_input = str(
            io.prompt(
                "Take Profit (TP) (opsional, kosongkan jika belum ada)",
                default="",
                show_default=False,
            )
        ).strip()
        review_tp, review_tp2 = _parse_dual_float_input(tp_input)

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
                io.secho(f"  [!] Perhatian susunan setup: {err}", fg="yellow")

        outcome_opts = [
            ("Hit TP", "Hit TP (Target Profit Tercapai)"),
            ("Hit SL", "Hit SL (Stop Loss Kena)"),
            ("BE", "BE (Break-Even / Impas)"),
            ("Cut Manual", "Cut Manual (Ditutup Manual Sebelum TP/SL)"),
        ]
        review_outcome = _prompt_choice(io, "Hasil Akhir Trade:", outcome_opts, default_index=0)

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

        exit_input = str(
            io.prompt(
                f"Level Exit / Harga Hit ({exit_default_hint})",
                default=exit_default,
                show_default=bool(exit_default),
            )
        ).strip()
        review_exit = _parse_optional_float(exit_input)

        notes_input = str(
            io.prompt(
                "Evaluasi / Catatan (misal: reaksi harga di FVG, liquidity sweep, dll.)",
                default="",
                show_default=False,
            )
        ).strip()
        if notes_input:
            review_notes = notes_input

    return _ModeOptionsChoice(
        action="review",
        candles_only=True,
        review_interval=review_interval,
        review_candles=review_candles,
        review_direction=review_direction,
        review_entry=review_entry,
        review_entry2=review_entry2,
        review_sl=review_sl,
        review_tp=review_tp,
        review_tp2=review_tp2,
        review_outcome=review_outcome,
        review_notes=review_notes,
        review_exit=review_exit,
    )


def _collect_validate_options(io: WizardIO) -> _ModeOptionsChoice | None:
    """Langkah 4 untuk mode ``validate``: kumpulkan & verifikasi parameter setup SMC v2."""

    validate_interval = cfg.DEFAULT_VALIDATE_INTERVAL
    validate_candles = cfg.DEFAULT_VALIDATE_CANDLES

    io.secho("[Langkah 4/5] Parameter Setup Validasi (SMC v2):", fg="yellow", bold=True)
    while True:
        entry_price = float(io.prompt("Harga Rencana Entry 1 (Aggressive / Proximal Edge)", type=float))
        e2_input = str(
            io.prompt(
                "Harga Rencana Entry 2 (Moderate / 50% CE/MT, opsional - Enter jika single entry)",
                default="",
                show_default=False,
            )
        )
        entry2_price = _parse_optional_float(e2_input)

        tp_price = float(io.prompt("Harga Target TP1 (Nearest DOL)", type=float))
        tp2_input = str(
            io.prompt(
                "Harga Target TP2 (Main DOL, opsional - Enter jika tidak ada)",
                default="",
                show_default=False,
            )
        )
        tp2_price = _parse_optional_float(tp2_input)

        sl_input = str(
            io.prompt("Harga Stop Loss (opsional, kosongkan jika belum ada)", default="", show_default=False)
        )
        sl_price = _parse_optional_float(sl_input)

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
            io.echo("")
            io.secho(f"[!] Parameter setup tidak valid: {err}", fg="bright_red", bold=True)
            io.secho(
                "    Tips: Pastikan jumlah digit/desimal konsisten dan posisi SL/TP logis terhadap Entry.",
                fg="yellow",
            )
            retry = io.confirm(
                io.style("    Masukkan ulang parameter setup?", fg="bright_white", bold=True),
                default=True,
            )
            if not retry:
                io.secho("Proses dibatalkan oleh pengguna.", fg="yellow")
                return None
            io.echo("")

    status_opts = [
        ("unfilled", "Belum Terjemput (Limit order pending di bursa)"),
        ("partial", "Terisi Sebagian (Entry 1 aktif 40%, Entry 2 pending 60%)"),
        ("filled", "Sudah Terjemput (Posisi sedang aktif / running)"),
    ]
    order_status = _prompt_choice(io, "Status Order Anda:", status_opts, default_index=0)

    use_default_val = io.confirm(
        f"Gunakan interval default ({validate_interval}, {validate_candles} candle)?",
        default=True,
    )
    if not use_default_val:
        validate_interval = str(io.prompt("Interval validasi (e.g. 15m, 5m, 1h)", default=validate_interval))
        validate_candles = int(io.prompt("Jumlah candle validasi", type=int, default=validate_candles))

    return _ModeOptionsChoice(
        action="validate",
        validate_setup=True,
        entry_price=entry_price,
        entry2_price=entry2_price,
        tp_price=tp_price,
        tp2_price=tp2_price,
        sl_price=sl_price,
        order_status=order_status,
        validate_interval=validate_interval,
        validate_candles=validate_candles,
    )


def _print_wizard_summary(
    io: WizardIO,
    *,
    raw_provider: str,
    symbol: str,
    creds: ProviderCredentials,
    mode_opts: _ModeOptionsChoice,
    one_liner: str,
    output_dir: str = cfg.DEFAULT_OUTPUT_DIR,
) -> None:
    """Cetak kotak ringkasan pengaturan dan perintah one-liner sebelum eksekusi."""

    io.secho("=" * 70, fg="cyan", bold=True)
    io.secho("  RINGKASAN PENGATURAN", fg="bright_white", bold=True)
    io.secho("=" * 70, fg="cyan", bold=True)
    src_label = cfg.provider_label(raw_provider) if raw_provider != "csv" else "Offline CSV"
    io.echo(f"  * Sumber Data    : {io.style(src_label, fg='bright_yellow', bold=True)}")
    if raw_provider == cfg.PROVIDER_TWELVEDATA:
        key_status = "Tersedia (via .env/environment)" if not creds.twelvedata_key else "Diberikan secara manual"
        io.echo(f"  * Twelve Data Key: {io.style(key_status, fg='cyan')}")
    elif raw_provider == cfg.PROVIDER_OANDA:
        token_status = "Tersedia (via .env/environment)" if not creds.oanda_token else "Diberikan secara manual"
        io.echo(f"  * Token OANDA    : {io.style(token_status, fg='cyan')}")
    elif raw_provider == cfg.PROVIDER_MT5:
        shown_dir = creds.mt5_files_dir or os.environ.get("MT5_FILES_DIR", "").strip() or cfg.default_mt5_files_dir()
        io.echo(f"  * MT5 Files Dir  : {io.style(shown_dir, fg='cyan')}")
        if creds.mt5_symbol_suffix:
            io.echo(f"  * MT5 Suffix     : {io.style(creds.mt5_symbol_suffix, fg='cyan')}")
    io.echo(f"  * Simbol Aset    : {io.style(symbol, fg='bright_green', bold=True)}")

    action = mode_opts.action
    if action == "outlook":
        action_label = f"Market Outlook ({mode_opts.horizon.upper()}, tanpa setup)"
    elif action == "prompt":
        action_label = "SMC/ICT Prompt Generator"
    elif action == "review":
        action_label = "Review Pasca-Trade"
    else:
        action_label = "Validasi Setup"
    io.echo(f"  * Mode Tindakan  : {io.style(action_label, fg='bright_white')}")
    if action in ("prompt", "validate", "outlook"):
        io.echo(f"  * Mode Prompt    : {io.style(mode_opts.prompt_mode, fg='cyan')}")

    if action == "outlook":
        io.echo(
            f"  * Horizon / TF   : {mode_opts.horizon.upper()} "
            f"(HTF={mode_opts.htf_interval} / MTF={mode_opts.mtf_interval}, tanpa LTF)"
        )
    elif action == "prompt":
        preset_badge = f" [{mode_opts.selected_preset.upper()}]" if mode_opts.selected_preset else " [CUSTOM]"
        io.echo(
            f"  * Timeframes     : HTF={mode_opts.htf_interval} ({mode_opts.htf_candles}c) | "
            f"MTF={mode_opts.mtf_interval} ({mode_opts.mtf_candles}c) | "
            f"LTF={mode_opts.ltf_interval} ({mode_opts.ltf_candles}c){preset_badge}"
        )
        if mode_opts.qt_assessment is not None:
            _, qt_color = _QT_LEVEL_STYLES.get(mode_opts.qt_assessment.level, ("INFO", "bright_cyan"))
            io.echo(
                f"  * Timing QT      : "
                f"{io.style(f'[{mode_opts.qt_assessment.level}] {mode_opts.qt_assessment.headline}', fg=qt_color, bold=True)}"
            )
    elif action == "review":
        io.echo(f"  * Interval/Count : {mode_opts.review_interval} ({mode_opts.review_candles} candles)")
        if (
            mode_opts.review_direction
            or mode_opts.review_entry is not None
            or mode_opts.review_outcome
            or mode_opts.review_exit is not None
        ):
            parts = []
            if mode_opts.review_direction:
                parts.append(f"Arah={mode_opts.review_direction.capitalize()}")
            if mode_opts.review_entry is not None:
                e_str = (
                    f"{mode_opts.review_entry}"
                    if mode_opts.review_entry2 is None
                    else f"{mode_opts.review_entry}/{mode_opts.review_entry2}"
                )
                parts.append(f"Entry={e_str}")
            if mode_opts.review_sl is not None:
                parts.append(f"SL={mode_opts.review_sl}")
            if mode_opts.review_tp is not None:
                tp_str = (
                    f"{mode_opts.review_tp}"
                    if mode_opts.review_tp2 is None
                    else f"{mode_opts.review_tp}/{mode_opts.review_tp2}"
                )
                parts.append(f"TP={tp_str}")
            if mode_opts.review_exit is not None:
                parts.append(f"Exit={mode_opts.review_exit}")
            if mode_opts.review_outcome:
                parts.append(f"Hasil={mode_opts.review_outcome}")
            io.echo(f"  * Jurnal Trade   : {' | '.join(parts)}")
        if mode_opts.review_notes:
            preview = mode_opts.review_notes if len(mode_opts.review_notes) <= 50 else mode_opts.review_notes[:47] + "..."
            io.echo(f"  * Catatan        : {preview}")
    elif action == "validate":
        e2_desc = f", Entry2={mode_opts.entry2_price}" if mode_opts.entry2_price is not None else ""
        tp2_desc = f", TP2={mode_opts.tp2_price}" if mode_opts.tp2_price is not None else ""
        io.echo(
            f"  * Setup Params   : Entry1={mode_opts.entry_price}{e2_desc}, "
            f"TP1={mode_opts.tp_price}{tp2_desc}, SL={mode_opts.sl_price or '-'}, Status={mode_opts.order_status}"
        )

    shown_output_dir = output_dir.rstrip("/\\") or output_dir
    io.echo(f"  * Output         : File di folder {shown_output_dir}/ & Otomatis Copy ke Clipboard")
    io.secho("-" * 70, fg="cyan")
    io.echo("  Tips: Perintah one-liner yang ekuivalen:")
    io.secho(f"    {one_liner}", fg="bright_cyan", bold=True)
    io.secho("=" * 70, fg="cyan", bold=True)
    io.echo("")


def run_interactive_wizard(
    *,
    local_tz: str | None = None,
    output_dir: str = cfg.DEFAULT_OUTPUT_DIR,
    runner: Callable[[RunRequest], RunResult] | None = None,
    io: WizardIO | None = None,
) -> None:
    """Jalankan wizard terminal interaktif lalu eksekusi :class:`RunRequest` melalui ``runner``."""

    if runner is None:
        raise ConfigError("Runner eksekusi wizard tidak tersedia.")
    active_io: WizardIO = io or _DEFAULT_IO

    try:
        _banner(active_io)
        wizard_now = datetime.now(timezone.utc)
        qt_snap, qt_tz_warn = describe_qt_moment(wizard_now, local_tz=local_tz)
        if qt_tz_warn:
            active_io.secho(f"  [!] {qt_tz_warn}", fg="yellow")
        active_io.secho(f"  [Waktu & QT] {format_qt_status_line(qt_snap)}", fg="bright_cyan")
        active_io.echo("")

        prov_sym = _collect_provider_and_symbol(active_io)
        creds_choice = _collect_credentials(active_io, provider=prov_sym.provider)

        action_options = [
            ("prompt", "Generate Prompt SMC/ICT (Trend, FVG, Liquidity Swings untuk LLM)"),
            ("review", "Review Pasca-Trade / Ekspor Candlestick Mentah (--candles-only)"),
            ("validate", "Validasi Setup / Checklist Sebelum Entry (--validate-setup)"),
            ("outlook", "Market Outlook (OTL — Harian / Mingguan, tanpa setup)"),
        ]
        action = _prompt_choice(
            active_io,
            "[Langkah 3/5] Mau ngapain? (Pilih Mode Tindakan):",
            action_options,
            default_index=0,
        )
        active_io.echo("")

        if action == "prompt":
            mode_opts = _collect_prompt_options(
                active_io,
                provider=prov_sym.provider,
                local_tz=local_tz,
                symbol=prov_sym.symbol,
                input_csv=prov_sym.input_csv,
            )
        elif action == "review":
            mode_opts = _collect_review_options(active_io)
        elif action == "outlook":
            mode_opts = _collect_outlook_options(
                active_io,
                default_target=prov_sym.symbol,
            )
        else:
            collected_val = _collect_validate_options(active_io)
            if collected_val is None:
                return
            mode_opts = collected_val

        active_io.echo("")
        active_io.secho("[Langkah 5/5] Opsi Tampilan Terminal:", fg="yellow", bold=True)
        if action == "outlook":
            selected_prompt_mode = mode_opts.prompt_mode
        elif action in ("prompt", "validate"):
            selected_prompt_mode = _prompt_prompt_mode(active_io)
        else:
            selected_prompt_mode = cfg.PROMPT_MODE_FULL
        print_stdout = active_io.confirm(
            active_io.style("Tampilkan seluruh isi teks prompt ke layar terminal (stdout)?", fg="bright_white"),
            default=False,
        )
        active_io.echo("")

        actual_provider = cfg.PROVIDER_BINANCE if prov_sym.provider == "csv" else prov_sym.provider
        effective_symbol = (
            mode_opts.outlook_target
            if (action == "outlook" and mode_opts.outlook_target)
            else prov_sym.symbol
        )
        resolved_entry = mode_opts.review_entry if action == "review" else mode_opts.entry_price
        resolved_entry2 = mode_opts.review_entry2 if action == "review" else mode_opts.entry2_price
        resolved_tp = mode_opts.review_tp if action == "review" else mode_opts.tp_price
        resolved_tp2 = mode_opts.review_tp2 if action == "review" else mode_opts.tp2_price
        resolved_sl = mode_opts.review_sl if action == "review" else mode_opts.sl_price
        resolved_direction = mode_opts.review_direction if action == "review" else None

        request = RunRequest(
            symbol=effective_symbol,
            preset=mode_opts.selected_preset,
            htf_candles=mode_opts.htf_candles,
            mtf_candles=mode_opts.mtf_candles,
            ltf_candles=mode_opts.ltf_candles,
            htf_interval=mode_opts.htf_interval,
            mtf_interval=mode_opts.mtf_interval,
            ltf_interval=mode_opts.ltf_interval,
            swing_lookback=mode_opts.swing_lookback,
            distance_reference=cfg.DISTANCE_REFERENCE_NEAREST,
            include_atr=True,
            output_dir=output_dir,
            print_stdout=print_stdout,
            base_urls=cfg.DEFAULT_BASE_URLS,
            input_csv=prov_sym.input_csv,
            provider=actual_provider,
            credentials=creds_choice.credentials,
            candles_only=mode_opts.candles_only,
            review_interval=mode_opts.review_interval,
            review_candles=mode_opts.review_candles,
            validate_setup=mode_opts.validate_setup,
            entry=resolved_entry,
            entry2=resolved_entry2,
            tp=resolved_tp,
            tp2=resolved_tp2,
            sl=resolved_sl,
            direction=resolved_direction,
            outcome=mode_opts.review_outcome,
            notes=mode_opts.review_notes,
            exit_price=mode_opts.review_exit,
            order_status=mode_opts.order_status,
            validate_interval=mode_opts.validate_interval,
            validate_candles=mode_opts.validate_candles,
            smt_triad=mode_opts.smt_triad,
            smt_pair=mode_opts.smt_pair,
            smt_inverse=mode_opts.smt_inverse,
            no_smt=mode_opts.no_smt,
            local_tz=local_tz,
            emit_qt_warning=False,
            prompt_mode=selected_prompt_mode,
            outlook=mode_opts.outlook,
            horizon=mode_opts.horizon,
            provider_explicit=mode_opts.provider_explicit,
        )

        one_liner = format_cli_command(request)
        summary_mode_opts = replace(mode_opts, prompt_mode=selected_prompt_mode)
        _print_wizard_summary(
            active_io,
            raw_provider=prov_sym.provider,
            symbol=effective_symbol,
            creds=creds_choice.credentials,
            mode_opts=summary_mode_opts,
            one_liner=one_liner,
            output_dir=output_dir,
        )

        execute = active_io.confirm(
            active_io.style("Jalankan analisis sekarang?", fg="bright_white", bold=True),
            default=True,
        )
        if not execute:
            active_io.secho("Proses dibatalkan oleh pengguna.", fg="yellow")
            return

        active_io.echo("")
        src_label = cfg.provider_label(prov_sym.provider) if prov_sym.provider != "csv" else "Offline CSV"
        active_io.secho(
            f"[*] Menjalankan analisis untuk {prov_sym.symbol} via {src_label}...",
            fg="green",
            bold=True,
        )
        run_result = runner(request)
        if run_result is not None and run_result.prompt:
            size_bytes, approx_tokens = cfg.estimate_prompt_size(run_result.prompt)
            active_io.secho(
                f"[+] Ukuran output: {size_bytes:,} bytes (~{approx_tokens:,} token, mode={selected_prompt_mode}).",
                fg="cyan",
            )
        active_io.secho("\n[+] Selesai! Prompt siap dipaste (Ctrl+V) ke AI kesayangan Anda.", fg="bright_green", bold=True)

    except (click.Abort, KeyboardInterrupt):
        active_io.echo("")
        active_io.secho("Operasi dibatalkan (Ctrl+C).", fg="yellow")
        sys.exit(0)
    except SmcPromptError as exc:
        active_io.echo("")
        active_io.secho(f"[!] Error: {exc}", fg="bright_red", bold=True)
        sys.exit(exit_code_for(exc))
    except Exception as exc:  # pragma: no cover - defensive
        active_io.echo("")
        active_io.secho(f"[!] Kesalahan tak terduga: {exc}", fg="bright_red", bold=True)
        sys.exit(1)
