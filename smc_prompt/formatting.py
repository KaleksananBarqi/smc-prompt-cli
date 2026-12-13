"""Primitif pemformatan murni yang stabil secara byte (``spec §8.1``).

Modul ini bebas dependensi konfigurasi runtime, URL exchange, maupun path sistem.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

#: Presisi desimal tertinggi yang dapat diekspresikan Binance (``tickSize`` 8 dp).
MAX_PRICE_DECIMALS: int = 8


def price_decimals(value: Decimal | float | int | str) -> int:
    """Pilih jumlah desimal berdasarkan magnitudo: >=1000 -> 2dp, >=1 -> 4dp, selainnya 8dp."""

    magnitude = abs(Decimal(str(value)))
    if magnitude >= Decimal("1000"):
        return 2
    if magnitude >= Decimal("1"):
        return 4
    return 8


def decimals_from_tick_size(
    tick_size: Decimal | float | int | str | None,
) -> int | None:
    """Turunkan jumlah desimal harga dari ``PRICE_FILTER.tickSize`` provider."""

    if tick_size is None:
        return None
    try:
        tick = Decimal(str(tick_size))
    except (InvalidOperation, ValueError):
        return None
    if not tick.is_finite() or tick <= 0:
        return None
    exponent = tick.normalize().as_tuple().exponent
    if not isinstance(exponent, int) or exponent >= 0:
        return 0
    return min(-exponent, MAX_PRICE_DECIMALS)


def fmt_price(value: Decimal | float | int | str) -> str:
    """Format harga menggunakan aturan desimal berbasis magnitudo."""

    dec = Decimal(str(value))
    return f"{dec:.{price_decimals(dec)}f}"


def fmt_atr(value: Decimal | float | int | str) -> str:
    """Format ATR sebagai ukuran volatilitas (2 dp untuk nilai >= 1, selainnya ikut magnitudo)."""

    dec = Decimal(str(value))
    dp = 2 if abs(dec) >= Decimal("1") else price_decimals(dec)
    return f"{dec:.{dp}f}"


def fmt_distance(current: Decimal, reference: Decimal) -> str:
    """Format jarak bertanda sebagai ``{sign}{pct:.2f}% ({sign}{abs})``."""

    abs_val = Decimal(current) - Decimal(reference)
    pct = (abs_val / Decimal(reference)) * Decimal("100")
    sign = "+" if abs_val >= 0 else "-"
    dp = price_decimals(reference)
    return f"{sign}{abs(pct):.2f}% ({sign}{abs(abs_val):.{dp}f})"


@dataclass(frozen=True)
class PriceFormat:
    """Pemformat harga yang terikat pada ``tick_size`` simbol (fallback ke aturan magnitudo)."""

    tick_decimals: int | None = None

    def decimals(self, value: Decimal | float | int | str) -> int:
        """Jumlah desimal untuk ``value``: dari tick bila diketahui, selainnya magnitudo."""

        if self.tick_decimals is not None:
            return self.tick_decimals
        return price_decimals(value)

    def fmt(self, value: Decimal | float | int | str) -> str:
        """Render ``value`` sesuai presisi format ini."""

        dec = Decimal(str(value))
        return f"{dec:.{self.decimals(dec)}f}"

    def fmt_distance(self, current: Decimal, reference: Decimal) -> str:
        """Render jarak bertanda sesuai presisi format ini."""

        abs_val = Decimal(current) - Decimal(reference)
        pct = (abs_val / Decimal(reference)) * Decimal("100")
        sign = "+" if abs_val >= 0 else "-"
        dp = self.decimals(reference)
        return f"{sign}{abs(pct):.2f}% ({sign}{abs(abs_val):.{dp}f})"


def fmt_ratio(value: Decimal | float | int | str) -> str:
    """Render pengali polos (mis. ``0.1``) tanpa notasi ilmiah."""

    return format(Decimal(str(value)), "f")


def fmt_volume(value: Decimal | float | int | str) -> str:
    """Render volume candle secara deterministik sebagai bilangan bulat (``ROUND_HALF_UP``)."""

    d = Decimal(str(value))
    return str(d.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def fmt_relative_volume(value: Decimal | float | int | str) -> str:
    """Render rasio volume relatif sebagai ``xN.NN`` (2 dp)."""

    return "x" + format(Decimal(str(value)).quantize(Decimal("0.01")), "f")


def fmt_atr_pct(atr: Decimal, price: Decimal) -> str:
    """Render ``ATR`` sebagai persentase dari ``price`` (2 dp)."""

    pct = (Decimal(atr) / Decimal(price)) * Decimal("100")
    return f"{abs(pct):.2f}% of price"


def fmt_atr_distance(
    current: Decimal, reference: Decimal, atr: Decimal
) -> str:
    """Render jarak ternormalisasi ATR sebagai ``xN.NN`` (2 dp)."""

    ratio = (
        abs(Decimal(current) - Decimal(reference)) / Decimal(atr)
    ).quantize(Decimal("0.01"))
    return "x" + format(ratio, "f")


def fmt_htf_date(moment: datetime) -> str:
    """Format tanggal HTF: ``%m-%d`` (UTC)."""

    return moment.astimezone(timezone.utc).strftime("%m-%d")


def fmt_ltf_datetime(moment: datetime) -> str:
    """Format waktu LTF: ``%m-%d %H:%M`` (UTC)."""

    return moment.astimezone(timezone.utc).strftime("%m-%d %H:%M")


def fmt_status_with_recency(
    status: str, sweep_age_candles: int | None
) -> str:
    """Format token status level dengan umur sweep ``(Nc)`` bila statusnya berupa sweep."""

    if status in ("wick_sweep", "reclaim_sweep") and sweep_age_candles is not None:
        return f"{status}({sweep_age_candles}c)"
    return status


def fmt_generated_at(moment: datetime) -> str:
    """Format ``GENERATED_AT_UTC``: ``%Y-%m-%dT%H:%M:%SZ``."""

    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fmt_output_stamp(moment: datetime) -> str:
    """Stempel nama file output: ``%Y%m%dT%H%M%SZ``."""

    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def fmt_output_stamp_hyphen(moment: datetime) -> str:
    """Stempel nama file UTC aman lintas OS: ``YYYY-MM-DD-HH-MM-SS-UTC``."""

    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d-%H-%M-%S-UTC")
