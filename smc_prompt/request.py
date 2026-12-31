"""Kontrak request & result terpadu untuk orkestrasi eksekusi CLI dan Wizard.

Memusatkan seluruh parameter konfigurasi, mode eksekusi, kredensial, opsi
QT/SSMT, dan opsi output ke dalam ``RunRequest`` agar ``cli.py``,
``market_acquisition.py``, dan ``interactive.py`` berkomunikasi lewat satu objek
tanpa *parameter bag* panjang atau ketergantungan sirkular.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from . import config as cfg
from .provider_factory import ProviderCredentials

AcquisitionMode = Literal["prompt", "validate_setup", "candles_only", "outlook"]


@dataclass(frozen=True)
class RunResult:
    """Keluaran satu kali eksekusi :func:`smc_prompt.cli.execute_request` / :func:`cli.run`."""

    prompt: str
    output_path: str
    copied_to_clipboard: bool
    printed_to_stdout: bool
    warnings: tuple[str, ...]
    #: True saat dijalankan dalam mode ``--dry-run`` (validasi & cetak pengaturan tanpa fetch/tulis).
    dry_run: bool = False


@dataclass(frozen=True)
class RunRequest:
    """Bundel parameter terstruktur untuk satu eksekusi ``smc-prompt``."""

    symbol: str
    preset: str | None = None
    htf_candles: int = cfg.DEFAULT_HTF_CANDLES
    mtf_candles: int = cfg.DEFAULT_MTF_CANDLES
    ltf_candles: int = cfg.DEFAULT_LTF_CANDLES
    full_candles: bool = False
    swing_lookback: int = cfg.DEFAULT_SWING_LOOKBACK
    distance_reference: str = cfg.DISTANCE_REFERENCE_NEAREST
    include_atr: bool = True
    output_dir: str = cfg.DEFAULT_OUTPUT_DIR
    htf_interval: str | object = cfg.UNSET
    mtf_interval: str | object = cfg.UNSET
    ltf_interval: str | object = cfg.UNSET
    print_stdout: bool = False
    base_urls: tuple[str, ...] | None = None
    input_csv: str | None = None
    htf_file: str | None = None
    mtf_file: str | None = None
    ltf_file: str | None = None
    max_prompt_bytes: int | None = None
    dry_run: bool = False
    provider: str = cfg.PROVIDER_BINANCE
    credentials: ProviderCredentials = field(default_factory=ProviderCredentials)
    candles_only: bool = False
    review_interval: str = cfg.DEFAULT_REVIEW_INTERVAL
    review_candles: int = cfg.DEFAULT_REVIEW_CANDLES
    validate_setup: bool = False
    entry: float | None = None
    tp: float | None = None
    sl: float | None = None
    direction: str | None = None
    order_status: str | None = None
    unfilled: bool = False
    filled: bool = False
    outcome: str | None = None
    notes: str | None = None
    exit_price: float | None = None
    validate_interval: str = cfg.DEFAULT_VALIDATE_INTERVAL
    validate_candles: int = cfg.DEFAULT_VALIDATE_CANDLES
    no_fallback: bool = False
    entry1: float | None = None
    entry2: float | None = None
    tp1: float | None = None
    tp2: float | None = None
    partial: bool = False
    no_structure: bool = False
    local_tz: str | None = None
    emit_qt_warning: bool = True
    smt_pair: str | None = None
    smt_inverse: bool = False
    smt_triad: bool = False
    smt_csv: str | None = None
    no_smt: bool = False
    qt_json: str | None = None
    export_qt_json: str | None = None
    #: Mode rendering prompt ('full', 'compact', 'payload-only'); None -> env SMC_PROMPT_MODE / 'full'.
    prompt_mode: str | None = None
    #: True bila pengguna secara eksplisit mengisi --validate-candles agar tidak tertimpa window compact.
    validate_candles_explicit: bool = False
    #: Aktifkan mode Market Outlook (--outlook / --otl) tanpa setup eksekusi.
    outlook: bool = False
    #: Horizon Market Outlook ('daily' atau 'weekly').
    horizon: str = cfg.OUTLOOK_HORIZON_DAILY
    #: Path file JSON state kejadian level Outlook sebelumnya (smc_outlook_state.v1).
    outlook_state: str | None = None
    #: True bila --provider diberikan secara eksplisit agar tidak ditimpa auto-provider basket.
    provider_explicit: bool = False

    @property
    def effective_mode(self) -> AcquisitionMode:
        """Tentukan mode akuisisi aktif dari flag boolean."""

        if self.candles_only:
            return "candles_only"
        if self.validate_setup:
            return "validate_setup"
        if self.outlook:
            return "outlook"
        return "prompt"

    @property
    def resolved_entry1(self) -> float | None:
        """Kembalikan Entry 1 efektif (``entry1`` diprioritaskan atas ``entry``)."""

        return self.entry1 if self.entry1 is not None else self.entry

    @property
    def resolved_tp1(self) -> float | None:
        """Kembalikan TP1 efektif (``tp1`` diprioritaskan atas ``tp``)."""

        return self.tp1 if self.tp1 is not None else self.tp

    @property
    def single_interval(self) -> str | None:
        """Interval target untuk mode single-timeframe, atau ``None`` pada mode prompt."""

        if self.candles_only:
            return self.review_interval
        if self.validate_setup:
            return self.validate_interval
        return None

    @property
    def single_candles(self) -> int | None:
        """Jumlah candle target untuk mode single-timeframe, atau ``None`` pada mode prompt."""

        if self.candles_only:
            return self.review_candles
        if self.validate_setup:
            return self.validate_candles
        return None
