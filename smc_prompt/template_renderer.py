"""Build the placeholder map and render the byte-frozen Jinja2 template.

Byte-stability contract (spec §8.1):
  * UTF-8, LF line endings only, no trailing whitespace, exactly one final ``\\n``.
  * Values are pre-formatted strings; the template uses plain substitution.
  * Missing/empty placeholders are a hard error — a prompt is never emitted
    with an empty field or an ``N/A`` placeholder.
"""

from __future__ import annotations

import html
import re
from decimal import Decimal
from datetime import datetime
from functools import lru_cache
from importlib import resources
from typing import Sequence

from jinja2 import Environment, StrictUndefined, TemplateError

from . import config as cfg
from .errors import SmcPromptError
from .ny_session import fmt_session_killzone, format_fvg_session_tags
from .models import (
    AuxiliaryContext,
    Candle,
    EqualLevel,
    FVG,
    FVGDirection,
    MarketRegime,
    OPTIONAL_PLACEHOLDERS,
    OrderBlock,
    REQUIRED_PLACEHOLDERS,
    RangeBox,
    RefLevelFact,
    RenderedPrompt,
    SwingPoint,
    SwingType,
    TimeframeAnalysis,
)
from .structure_analyzer import (
    atr_pct_of_price,
    compute_level_status_with_age,
    compute_ote_levels,
    compute_sd_projections,
    label_swings,
    select_manipulation_leg,
    select_relevant_fvgs,
    select_relevant_obs,
    volume_relative,
    volume_spike,
)

TEMPLATE_PACKAGE = "smc_prompt"
TEMPLATE_DIR = "templates"
TEMPLATE_NAME = "prompt_template.j2"
TEMPLATE_COMPACT_NAME = "prompt_template_compact.j2"
TEMPLATE_PAYLOAD_ONLY_NAME = "prompt_template_payload_only.j2"

_TEMPLATES_BY_MODE: dict[str, str] = {
    cfg.PROMPT_MODE_FULL: TEMPLATE_NAME,
    cfg.PROMPT_MODE_COMPACT: TEMPLATE_COMPACT_NAME,
    cfg.PROMPT_MODE_PAYLOAD_ONLY: TEMPLATE_PAYLOAD_ONLY_NAME,
}

#: Non-empty token rendered when an ATR-dependent fact cannot be computed
#: (ATR unavailable or zero). Required placeholders must never be empty.
ATR_NA = "n/a"
#: Non-empty token rendered when volume facts cannot be computed.
VOLUME_NA = "n/a"
#: Volume-spike flag tokens.
VOLUME_SPIKE_YES = "yes"
VOLUME_SPIKE_NO = "no"
VOLUME_SPIKE_UNKNOWN = "unknown"

#: Name of the boolean the template uses to toggle the two ATR lines. Exposed
#: as a constant so tests/other modules can reference the exact spelling.
INCLUDE_ATR_VAR = "INCLUDE_ATR"

#: Name of the render variable carrying the data provider's display name, used
#: by the template's provenance line. It is a *render variable* rather than a
#: placeholder because the provider is chosen at runtime, which lets one
#: byte-frozen template serve Binance, Twelve Data and OANDA unchanged. It is
#: deliberately NOT added to ``payload`` / ``REQUIRED_PLACEHOLDERS``: the
#: unresolved-placeholder guard only reports names present in the payload, so a
#: provider value that happens to contain ``{{`` / ``}}`` cannot false-positive.
PROVIDER_NAME_VAR = "provider"

#: Nama variabel render opsional untuk baris konteks derivatif (Funding Rate & OI).
DERIVATIVES_CONTEXT_VAR = "DERIVATIVES_CONTEXT_LINE"

#: Nama variabel render opsional untuk baris acuan struktur BTCUSDT (deteksi SMT Divergence).
BTC_BENCHMARK_VAR = "BTC_BENCHMARK_LINE"

#: Nama variabel render opsional untuk baris korelasi SSMT-Focused non-altcoin.
SMT_CONTEXT_VAR = "SMT_CONTEXT_LINE"

#: Nama variabel render opsional untuk blok konteks waktu & level Quarterly Theory.
QT_CONTEXT_VAR = "QT_CONTEXT_BLOCK"

#: Nama variabel render opsional untuk catatan konteks eksekusi MT5 (Bid/Ask/spread & tick_volume).
MARKET_EXECUTION_NOTE_VAR = "MARKET_EXECUTION_NOTE_LINE"

#: Flag render opsional untuk memilih profil biaya FX/CFD (spread & komisi) dibanding Crypto Perp.
IS_FX_CFD_COST_MODEL_VAR = "IS_FX_CFD_COST_MODEL"

#: Nama variabel render untuk penanda protokol & baris instruksi FlowState Vault MCP.
FLOWSTATE_MCP_HINT_VAR = "FLOWSTATE_MCP_HINT"
FLOWSTATE_MCP_NOTE_VAR = "FLOWSTATE_MCP_NOTE_LINE"

#: Matches a Jinja substitution tag naming a single placeholder, e.g. ``{{PAIR}}``
#: or ``{{ PAIR }}``. Used by :func:`check_unresolved_placeholders` instead of a
#: naive ``"{{" in text`` substring scan, which would false-positive on any
#: literal ``{{`` / ``}}`` that legitimately appears in the rendered body.
_PLACEHOLDER_RE = re.compile(r"\{\{\s*(\w+)\s*\}\}")


@lru_cache(maxsize=4)
def load_template_text(prompt_mode: str = cfg.PROMPT_MODE_FULL) -> str:
    """Baca aset template Jinja untuk ``prompt_mode`` sekali per proses."""

    mode = cfg.normalize_prompt_mode(prompt_mode)
    template_name = _TEMPLATES_BY_MODE[mode]
    try:
        asset = resources.files(TEMPLATE_PACKAGE).joinpath(
            TEMPLATE_DIR, template_name
        )
        return asset.read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError) as exc:  # pragma: no cover
        raise SmcPromptError(f"Prompt template asset not found ({exc}).")


def _template_env() -> Environment:
    """A fresh Jinja environment with byte-stable settings.

    ``trim_blocks=True`` makes a block tag (``{% ... %}``) consume only the
    trailing newline, so putting the two ATR lines inside a single
    ``{% if %}...{% endif %}`` leaves the surrounding prompt byte-identical in
    both the ATR-on and ATR-off cases. ``keep_trailing_newline=False`` plus the
    final :func:`_tidy` guarantees exactly one trailing LF.
    """

    return Environment(
        undefined=StrictUndefined,
        keep_trailing_newline=False,
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=False,
        newline_sequence="\n",
    )


def template_source(prompt_mode: str = cfg.PROMPT_MODE_FULL) -> str:
    """Kembalikan sumber template mentah (belum dirender) untuk ``prompt_mode``."""

    return load_template_text(prompt_mode)


def render_csv_table(
    candles: Sequence[Candle],
    *,
    htf: bool,
    price_format: cfg.PriceFormat | None = None,
    compact: bool = False,
    include_volume: bool = True,
) -> str:
    """Render blok CSV candle mentah tanpa header dan tanpa kolom indeks.

    Urutan kolom adalah ``date,open,high,low,close[,volume]`` (HTF) atau
    ``datetime,open,high,low,close[,volume]`` (intraday). Parameter ``compact``
    dipertahankan untuk kompatibilitas pemanggil (format ``fmt_ltf_datetime``
    sudah menggunakan ``MM-DD HH:MM`` tanpa tahun). Kolom ``volume`` dihilangkan
    bila ``include_volume=False`` untuk feed OHLC-only.
    """

    _ = compact
    fmt = (price_format or cfg.PriceFormat()).fmt
    rows: list[str] = []
    for candle in candles:
        stamp = (
            cfg.fmt_htf_date(candle.open_time)
            if htf
            else cfg.fmt_ltf_datetime(candle.open_time)
        )
        cols = [
            stamp,
            fmt(candle.open),
            fmt(candle.high),
            fmt(candle.low),
            fmt(candle.close),
        ]
        if include_volume:
            cols.append(cfg.fmt_volume(candle.volume))
        rows.append(",".join(cols))
    return "\n".join(rows)


def render_swings_table(
    swings: Sequence[SwingPoint],
    *,
    htf: bool,
    limit: int,
    atr: Decimal | None = None,
    equal_mult: Decimal = cfg.DEFAULT_EQUAL_LEVELS_ATR_MULT,
    price_format: cfg.PriceFormat | None = None,
) -> str:
    """Render sekuens swing (oldest -> newest, dibatasi ``limit`` baris)."""

    seq = list(swings)
    if not seq:
        return ""

    fmt = (price_format or cfg.PriceFormat()).fmt
    tol = equal_mult * atr if atr is not None else Decimal("0")
    labelled = list(zip(seq, label_swings(seq, tol=tol)))

    start = max(0, len(labelled) - limit)
    rows: list[str] = []
    for swing, label in labelled[start:]:
        stamp = (
            cfg.fmt_htf_date(swing.open_time)
            if htf
            else cfg.fmt_ltf_datetime(swing.open_time)
        )
        type_token = (
            "SH" if swing.type is SwingType.HIGH else "SL"
        )
        status_token = cfg.fmt_status_with_recency(
            swing.status, swing.sweep_age_candles
        )
        rows.append(
            ",".join([stamp, type_token, fmt(swing.price), label, status_token])
        )
    return "\n".join(rows)


def _render_equal_levels(
    clusters: Sequence[EqualLevel],
    *,
    price_format: cfg.PriceFormat | None = None,
) -> str:
    """Render equal-level clusters as ``<price> (<n> swings)`` or ``NONE``.

    Multiple clusters are joined with ``"; "`` in chronological order. The
    literal ``NONE`` (non-empty) is emitted when no pool exists, as required by
    the renderer's non-empty-placeholder contract.
    """

    if not clusters:
        return "NONE"
    fmt = (price_format or cfg.PriceFormat()).fmt
    return "; ".join(
        f"{fmt(cluster.price)} ({cluster.count} swings)"
        for cluster in clusters
    )


def render_fvg_table(
    fvgs: Sequence[FVG],
    *,
    htf: bool,
    limit: int,
    total_candles: int | None = None,
    price_format: cfg.PriceFormat | None = None,
    current_price: Decimal | None = None,
    atr: Decimal | None = None,
    max_atr_mult: Decimal | None = None,
    timeframe: str | None = None,
) -> str:
    """Render tabel FVG mekanis terbaru (oldest -> newest dalam batas ``limit``)."""

    relevant = select_relevant_fvgs(
        fvgs,
        total_candles=total_candles,
        htf=htf,
        current_price=current_price,
        atr=atr,
        max_atr_mult=max_atr_mult,
    )
    if not relevant:
        return "NONE"

    fmt = (price_format or cfg.PriceFormat()).fmt
    window = list(relevant)[-limit:]
    rows: list[str] = []
    for fvg in window:
        stamp = (
            cfg.fmt_htf_date(fvg.birth_time)
            if htf
            else cfg.fmt_ltf_datetime(fvg.birth_time)
        )
        direction = (
            "BULL"
            if fvg.direction is FVGDirection.BULLISH
            else "BEAR"
        )
        if fvg.inverted:
            if total_candles is not None and fvg.inverted_index is not None:
                age = max(0, total_candles - 1 - fvg.inverted_index)
                age_suffix = f"({age}c)"
            else:
                age_suffix = ""
            if fvg.direction is FVGDirection.BULLISH:
                status = f"inverted_bear{age_suffix}"
            else:
                status = f"inverted_bull{age_suffix}"
        else:
            status = "filled" if fvg.filled else "unfilled"
        if timeframe in ("1m", "3m", "5m", "15m", "30m"):
            session_tags = format_fvg_session_tags(fvg.birth_time)
            if session_tags:
                status = f"{status}{session_tags}"
        ce_val = (
            fvg.ce
            if fvg.ce is not None
            else (fvg.lower + fvg.upper) / Decimal("2")
        )
        rows.append(
            ",".join(
                [
                    stamp,
                    direction,
                    fmt(fvg.lower),
                    fmt(fvg.upper),
                    fmt(ce_val),
                    status,
                ]
            )
        )
    return "\n".join(rows)


def render_ob_table(
    obs: Sequence[OrderBlock],
    *,
    htf: bool,
    limit: int = 5,
    total_candles: int | None = None,
    price_format: cfg.PriceFormat | None = None,
    current_price: Decimal | None = None,
    atr: Decimal | None = None,
    max_atr_mult: Decimal | None = None,
) -> str:
    """Render tabel Order Block aktif & Breaker/Mitigation Block segar (oldest -> newest)."""

    relevant = select_relevant_obs(
        obs,
        total_candles=total_candles,
        htf=htf,
        current_price=current_price,
        atr=atr,
        max_atr_mult=max_atr_mult,
    )
    if not relevant:
        return "NONE"

    fmt = (price_format or cfg.PriceFormat()).fmt
    window = list(relevant)[-limit:]
    rows: list[str] = []
    for ob in window:
        stamp = (
            cfg.fmt_htf_date(ob.birth_time)
            if htf
            else cfg.fmt_ltf_datetime(ob.birth_time)
        )
        if ob.is_breaker or ob.is_mitigation:
            suffix = "BREAKER" if ob.is_breaker else "MITIGATION"
            prefix = "BEAR" if ob.direction is FVGDirection.BULLISH else "BULL"
            type_token = f"{prefix}_{suffix}"
            tag_name = "breaker" if ob.is_breaker else "mitigation"
            if total_candles is not None and ob.invalidated_index is not None:
                age = max(0, total_candles - 1 - ob.invalidated_index)
                status_token = f"{tag_name}({age}c)"
            else:
                status_token = tag_name
        else:
            type_token = (
                "BULL_OB" if ob.direction is FVGDirection.BULLISH else "BEAR_OB"
            )
            status_token = ob.status
        rows.append(
            ",".join(
                [
                    stamp,
                    type_token,
                    fmt(ob.lower),
                    fmt(ob.upper),
                    fmt(ob.mt),
                    status_token,
                ]
            )
        )
    return "\n".join(rows)


def _format_extra_structure_signals(
    analysis: TimeframeAnalysis,
    *,
    price_format: cfg.PriceFormat | None = None,
) -> str:
    """Ringkas fakta MSS, CISD, BPR, Rejection Block, dan NDOG/NWOG/VI aktif dalam 1 baris."""

    fmt = (price_format or cfg.PriceFormat()).fmt
    parts: list[str] = []
    if analysis.mss_signal:
        parts.append(f"MSS: {analysis.mss_signal.summary}")
    if analysis.cisd_signal:
        parts.append(f"CISD: {analysis.cisd_signal.summary}")

    active_bprs = [b for b in analysis.bprs if not b.filled]
    if active_bprs:
        latest_bpr = active_bprs[-1]
        parts.append(
            f"BPR: {fmt(latest_bpr.lower)}–{fmt(latest_bpr.upper)} (ce {fmt(latest_bpr.ce)})"
        )

    if analysis.rejection_blocks:
        latest_rb = analysis.rejection_blocks[-1]
        rb_lbl = "BULL_RB" if latest_rb.direction is FVGDirection.BULLISH else "BEAR_RB"
        parts.append(f"Rejection: {rb_lbl} {fmt(latest_rb.lower)}–{fmt(latest_rb.upper)}")

    active_gaps = [g for g in analysis.opening_gaps if not g.filled][-2:]
    if active_gaps:
        g_strs = [f"{g.kind} {fmt(g.lower)}–{fmt(g.upper)}" for g in active_gaps]
        parts.append("Opening Gap: " + ", ".join(g_strs))

    active_vis = [v for v in analysis.volume_imbalances if not v.filled][-2:]
    if active_vis:
        v_strs = [f"{v.kind} {fmt(v.lower)}–{fmt(v.upper)}" for v in active_vis]
        parts.append("Vol Imbalance: " + ", ".join(v_strs))

    if not parts:
        return ""
    return "- Sinyal Struktur & Imbalance: " + " | ".join(parts)


def format_ref_summary(
    current_price: Decimal,
    recent: SwingPoint,
    nearest: SwingPoint,
    extreme: SwingPoint | None,
    swing_type: SwingType,
    candles: Sequence[Candle],
    *,
    htf: bool,
    atr: Decimal | None = None,
    price_format: cfg.PriceFormat | None = None,
    precomputed_facts: tuple[RefLevelFact, RefLevelFact, RefLevelFact | None] | None = None,
) -> str:
    """Format baris ringkasan referensi swing terdeduplikasi untuk HIGH atau LOW."""

    pf = price_format or cfg.PriceFormat()
    fmt = pf.fmt
    type_label = "HIGH" if swing_type is SwingType.HIGH else "LOW"
    fact_map: dict[str, RefLevelFact] = {}
    if precomputed_facts is not None:
        fact_map["recent"] = precomputed_facts[0]
        fact_map["nearest"] = precomputed_facts[1]
        if precomputed_facts[2] is not None:
            fact_map["extreme"] = precomputed_facts[2]

    def _details(s: SwingPoint, role: str, include_distance: bool = True) -> str:
        stamp = (
            cfg.fmt_htf_date(s.open_time)
            if htf
            else cfg.fmt_ltf_datetime(s.open_time)
        )
        if role in fact_map:
            raw_status = fact_map[role].status
            sweep_age = fact_map[role].sweep_age_candles
        else:
            raw_status, sweep_age = compute_level_status_with_age(candles, s, swing_type)
        status = cfg.fmt_status_with_recency(raw_status, sweep_age)
        if not include_distance:
            return f"({stamp}, {status})"

        diff = current_price - s.price
        pct = (diff / s.price) * Decimal("100")
        sign = "+" if diff >= 0 else "-"
        pct_str = f"{sign}{abs(pct):.2f}%"
        atr_str = ""
        if atr is not None and atr > Decimal("0"):
            mult = (abs(diff) / atr).quantize(Decimal("0.01"))
            atr_str = f", {mult:.2f}xATR"
        return f"({stamp}, {pct_str}{atr_str}, {status})"

    p_rec = recent.price
    p_near = nearest.price
    p_ext = extreme.price if extreme is not None else None

    if p_ext is not None and p_rec == p_near == p_ext:
        return f"- Ref {type_label}: Recent/Nearest/Extreme={fmt(p_rec)} {_details(recent, 'recent', True)}"

    if p_rec == p_near:
        rec_part = f"Recent/Nearest={fmt(p_rec)} {_details(recent, 'recent', True)}"
        if p_ext is not None and extreme is not None:
            return f"- Ref {type_label}: {rec_part} | Extreme={fmt(p_ext)} {_details(extreme, 'extreme', False)}"
        return f"- Ref {type_label}: {rec_part}"

    if p_ext is not None and extreme is not None and p_rec == p_ext:
        return (
            f"- Ref {type_label}: Recent/Extreme={fmt(p_rec)} {_details(recent, 'recent', True)}"
            f" | Nearest={fmt(p_near)} {_details(nearest, 'nearest', True)}"
        )

    if p_ext is not None and extreme is not None and p_near == p_ext:
        return (
            f"- Ref {type_label}: Recent={fmt(p_rec)} {_details(recent, 'recent', True)}"
            f" | Nearest/Extreme={fmt(p_near)} {_details(nearest, 'nearest', True)}"
        )

    parts = [
        f"Recent={fmt(p_rec)} {_details(recent, 'recent', True)}",
        f"Nearest={fmt(p_near)} {_details(nearest, 'nearest', True)}",
    ]
    if p_ext is not None and extreme is not None:
        parts.append(f"Extreme={fmt(p_ext)} {_details(extreme, 'extreme', False)}")
    return f"- Ref {type_label}: " + " | ".join(parts)


def format_dealing_range_summary(
    current_price: Decimal,
    recent_low: SwingPoint,
    recent_high: SwingPoint,
    *,
    price_format: cfg.PriceFormat | None = None,
) -> str:
    """Format baris ringkasan Dealing Range mekanis beserta Equilibrium (EQ) 50% dan zona valuasi harga."""

    pf = price_format or cfg.PriceFormat()
    fmt = pf.fmt
    eq = (recent_low.price + recent_high.price) / Decimal("2")
    if current_price < eq:
        zone = "DISCOUNT"
    elif current_price > eq:
        zone = "PREMIUM"
    else:
        zone = "AT EQ"
    return (
        f"- Dealing Range (Recent): {fmt(recent_low.price)}–{fmt(recent_high.price)} "
        f"| EQ (50%): {fmt(eq)} (posisi harga: {zone})"
    )


def format_ote_and_sd_summary(
    current_price: Decimal,
    recent_low: SwingPoint,
    recent_high: SwingPoint,
    *,
    swings: Sequence[SwingPoint] = (),
    price_format: cfg.PriceFormat | None = None,
) -> str:
    """Format ringkasan OTE (0.618/0.705/0.786) dari Dealing Range & proyeksi SD dari manipulation leg."""

    pf = price_format or cfg.PriceFormat()
    fmt = pf.fmt
    ote = compute_ote_levels(recent_low.price, recent_high.price)
    if ote is None:
        return ""

    eq = (recent_low.price + recent_high.price) / Decimal("2")
    in_disc_ote = ote.discount_786 <= current_price <= ote.discount_618
    in_prem_ote = ote.premium_618 <= current_price <= ote.premium_786

    if current_price <= eq:
        ote_tag = " [IN_OTE]" if in_disc_ote else ""
        ote_part = (
            f"OTE Discount (0.618/0.705/0.786): "
            f"{fmt(ote.discount_618)}/{fmt(ote.discount_705)}/{fmt(ote.discount_786)}{ote_tag}"
        )
    else:
        ote_tag = " [IN_OTE]" if in_prem_ote else ""
        ote_part = (
            f"OTE Premium (0.618/0.705/0.786): "
            f"{fmt(ote.premium_618)}/{fmt(ote.premium_705)}/{fmt(ote.premium_786)}{ote_tag}"
        )

    manip_leg = select_manipulation_leg(swings)
    sd_part = ""
    if manip_leg is not None:
        leg_lo, leg_hi, manip_dir = manip_leg
        sd = compute_sd_projections(leg_lo, leg_hi)
        if sd is not None:
            if manip_dir is FVGDirection.BULLISH:
                sd_part = (
                    f" | SD Manip Leg Atas (-1/-2/-2.5/-4): "
                    f"{fmt(sd.up_1)}/{fmt(sd.up_2)}/{fmt(sd.up_25)}/{fmt(sd.up_4)}"
                )
            else:
                sd_part = (
                    f" | SD Manip Leg Bawah (-1/-2/-2.5/-4): "
                    f"{fmt(sd.down_1)}/{fmt(sd.down_2)}/{fmt(sd.down_25)}/{fmt(sd.down_4)}"
                )

    return f"- {ote_part}{sd_part}"


def _volatility_ratio(analysis: TimeframeAnalysis) -> str:
    """Render rasio kompresi volatilitas ATR terkini vs baseline atau ``n/a``."""

    if analysis.volatility is None:
        return ATR_NA
    return f"{analysis.volatility.ratio:.2f}x ({analysis.volatility.state})"


def format_range_box_summary(
    range_box: RangeBox | None,
    *,
    price_format: cfg.PriceFormat | None = None,
    exhaustion_touches: int = cfg.DEFAULT_RANGE_EXHAUSTION_TOUCHES,
) -> str:
    """Format baris ringkasan fakta Range Box mekanis beserta lebar, posisi, dan touch count."""

    if range_box is None:
        return "- Range Box: n/a"

    pf = price_format or cfg.PriceFormat()
    fmt = pf.fmt

    if range_box.width_atr is not None:
        narrow_tag = ", Too Narrow" if range_box.is_too_narrow else ""
        width_str = f"{range_box.width_pct:.2f}% ({range_box.width_atr:.2f}xATR{narrow_tag})"
    else:
        width_str = f"{range_box.width_pct:.2f}%"

    h_exh = (
        " [Exhaustion Risk]"
        if range_box.high_touches >= exhaustion_touches
        else ""
    )
    l_exh = (
        " [Exhaustion Risk]"
        if range_box.low_touches >= exhaustion_touches
        else ""
    )
    h_st = cfg.fmt_status_with_recency(
        range_box.high_status, range_box.high_sweep_age
    )
    l_st = cfg.fmt_status_with_recency(
        range_box.low_status, range_box.low_sweep_age
    )

    return (
        f"- Range Box: {fmt(range_box.low)}–{fmt(range_box.high)} "
        f"| EQ: {fmt(range_box.eq)} | Pos: {range_box.position_pct:.1f}% ({range_box.zone}) "
        f"| Width: {width_str} "
        f"| Touches: H={range_box.high_touches}{h_exh} ({h_st}) / L={range_box.low_touches}{l_exh} ({l_st})"
    )


def _resolve_dealing_range(
    current_price: Decimal,
    analysis: TimeframeAnalysis,
    *,
    price_format: cfg.PriceFormat | None = None,
) -> str:
    """Ambil ringkasan dealing range dari analysis facts atau fallback berbasis swing high/low."""
    facts = analysis.reference_facts
    if facts is not None and facts.range_low_point is not None and facts.range_high_point is not None:
        return format_dealing_range_summary(
            current_price,
            facts.range_low_point,
            facts.range_high_point,
            price_format=price_format,
        )
    return format_dealing_range_summary(
        current_price,
        analysis.swing_low,
        analysis.swing_high,
        price_format=price_format,
    )


def _render_timeframe_tables(
    analysis: TimeframeAnalysis,
    *,
    is_daily: bool,
    config: cfg.Config,
    current_price: Decimal | None = None,
    filter_poi_distance: bool = True,
) -> tuple[str, str, str, str, str]:
    """Render tabel swings, equal highs, equal lows, FVG table, dan Order Block table."""
    price_format = config.price_format
    swings_table = render_swings_table(
        analysis.swings if analysis.swings else (analysis.swing_high, analysis.swing_low),
        htf=is_daily,
        limit=config.swings_table_rows,
        atr=analysis.atr,
        equal_mult=config.equal_levels_atr_mult,
        price_format=price_format,
    )
    eq_highs = _render_equal_levels(analysis.equal_highs, price_format=price_format)
    eq_lows = _render_equal_levels(analysis.equal_lows, price_format=price_format)

    filter_price = current_price if filter_poi_distance else None
    filter_mult = config.max_poi_atr_mult if filter_poi_distance else None

    fvg_table = render_fvg_table(
        analysis.fvgs,
        htf=is_daily,
        limit=config.fvg_table_rows,
        total_candles=(analysis.closed_count or analysis.candle_count),
        price_format=price_format,
        current_price=filter_price,
        atr=analysis.atr,
        max_atr_mult=filter_mult,
        timeframe=analysis.timeframe,
    )
    ob_table = render_ob_table(
        analysis.order_blocks,
        htf=is_daily,
        limit=config.ob_table_rows,
        total_candles=(analysis.closed_count or analysis.candle_count),
        price_format=price_format,
        current_price=filter_price,
        atr=analysis.atr,
        max_atr_mult=filter_mult,
    )
    return swings_table, eq_highs, eq_lows, fvg_table, ob_table


def _build_dealing_range_block(
    current_price: Decimal,
    analysis: TimeframeAnalysis,
    *,
    price_format: cfg.PriceFormat,
) -> str:
    """Rakit blok Dealing Range, OTE/SD, dan sinyal struktur tambahan tanpa duplikasi."""

    facts = analysis.reference_facts
    dealing_range = _resolve_dealing_range(
        current_price, analysis, price_format=price_format
    )
    dr_lines = [dealing_range]
    if facts is not None and facts.range_low_point is not None and facts.range_high_point is not None:
        ote_sd_summary = format_ote_and_sd_summary(
            current_price,
            facts.range_low_point,
            facts.range_high_point,
            swings=analysis.swings,
            price_format=price_format,
        )
        if ote_sd_summary:
            dr_lines.append(ote_sd_summary)
    extra_signals = _format_extra_structure_signals(
        analysis, price_format=price_format
    )
    if extra_signals:
        dr_lines.append(extra_signals)
    return "\n".join(dr_lines)


def _format_ref_summary_for_tier(
    facts: Any,
    swing_type: SwingType,
    *,
    current_price: Decimal,
    candles: Sequence[Candle],
    is_daily: bool,
    atr: Decimal | None,
    price_format: cfg.PriceFormat,
) -> str:
    """Format ringkasan Ref HIGH atau Ref LOW dari ``ReferenceFacts`` terstruktur."""

    if facts is None:
        return ""
    if swing_type is SwingType.HIGH:
        recent_fact, nearest_fact, window_fact = (
            facts.recent_high_fact,
            facts.nearest_high_fact,
            facts.window_high_fact,
        )
        fallback_label, fallback_text = "HIGH", facts.recent_high
    else:
        recent_fact, nearest_fact, window_fact = (
            facts.recent_low_fact,
            facts.nearest_low_fact,
            facts.window_low_fact,
        )
        fallback_label, fallback_text = "LOW", facts.recent_low

    if recent_fact is not None and nearest_fact is not None:
        return format_ref_summary(
            current_price,
            recent_fact.point,
            nearest_fact.point,
            window_fact.point if window_fact is not None else None,
            swing_type,
            candles,
            htf=is_daily,
            atr=atr,
            price_format=price_format,
            precomputed_facts=(recent_fact, nearest_fact, window_fact),
        )
    return f"- Ref {fallback_label}: {fallback_text}"


def _compute_regime_flags(
    htf: TimeframeAnalysis,
    mtf: TimeframeAnalysis,
    ltf: TimeframeAnalysis,
) -> dict[str, bool]:
    """Hitung flag kondisional Jinja berbasis regime HTF/MTF dan sinyal Layer A aktif."""

    anchor_regimes = (htf.market_regime, mtf.market_regime)
    has_extra_signals = any(
        bool(
            tf.mss_signal
            or tf.cisd_signal
            or any(not b.filled for b in tf.bprs)
            or tf.rejection_blocks
            or any(not g.filled for g in tf.opening_gaps)
            or any(not v.filled for v in tf.volume_imbalances)
        )
        for tf in (htf, mtf, ltf)
    )
    return {
        "HAS_RANGE_REGIME": MarketRegime.HORIZONTAL_RANGE in anchor_regimes,
        "HAS_SQUEEZE_REGIME": MarketRegime.CONTRACTION in anchor_regimes,
        "HAS_CHOP_REGIME": MarketRegime.BROADENING_CHOP in anchor_regimes,
        "HAS_EXTRA_SIGNALS": has_extra_signals,
    }


def _compute_regime_flags_from_payload(payload: dict[str, str]) -> dict[str, bool]:
    """Fallback flag regime dari nilai string payload saat ``render()`` dipanggil langsung."""

    anchor_regimes = (
        payload.get("HTF_REGIME", ""),
        payload.get("MTF_REGIME", ""),
    )
    extra_marker = "Sinyal Struktur & Imbalance:"
    has_extra_signals = any(
        extra_marker in payload.get(f"{prefix}_DEALING_RANGE", "")
        for prefix in ("HTF", "MTF", "LTF")
    )
    return {
        "HAS_RANGE_REGIME": MarketRegime.HORIZONTAL_RANGE.value in anchor_regimes,
        "HAS_SQUEEZE_REGIME": MarketRegime.CONTRACTION.value in anchor_regimes,
        "HAS_CHOP_REGIME": MarketRegime.BROADENING_CHOP.value in anchor_regimes,
        "HAS_EXTRA_SIGNALS": has_extra_signals,
    }


def _build_timeframe_payload(
    prefix: str,
    analysis: TimeframeAnalysis,
    candles: Sequence[Candle],
    *,
    interval_label: str,
    is_daily: bool,
    render_candle_count: int,
    current_price: Decimal,
    config: cfg.Config,
    filter_poi_distance: bool = True,
) -> dict[str, str]:
    """Format seluruh 19 placeholder field untuk satu timeframe (HTF, MTF, atau LTF)."""
    price_format = config.price_format
    is_compact_mode = cfg.is_compact_prompt_mode(config.prompt_mode)
    rendered_candles = (
        list(candles)
        if config.full_candles
        else list(candles)[-render_candle_count:]
    )

    swings_table, eq_highs, eq_lows, fvg_table, ob_table = _render_timeframe_tables(
        analysis,
        is_daily=is_daily,
        config=config,
        current_price=current_price,
        filter_poi_distance=filter_poi_distance,
    )

    facts = analysis.reference_facts
    ref_high = _format_ref_summary_for_tier(
        facts,
        SwingType.HIGH,
        current_price=current_price,
        candles=candles,
        is_daily=is_daily,
        atr=analysis.atr,
        price_format=price_format,
    )
    ref_low = _format_ref_summary_for_tier(
        facts,
        SwingType.LOW,
        current_price=current_price,
        candles=candles,
        is_daily=is_daily,
        atr=analysis.atr,
        price_format=price_format,
    )
    dealing_range_block = _build_dealing_range_block(
        current_price, analysis, price_format=price_format
    )

    return {
        f"{prefix}_STRUCTURE_CLASS": analysis.structure_class.value,
        f"{prefix}_REGIME": analysis.market_regime.value,
        f"{prefix}_REF_HIGH_SUMMARY": ref_high,
        f"{prefix}_REF_LOW_SUMMARY": ref_low,
        f"{prefix}_DEALING_RANGE": dealing_range_block,
        f"{prefix}_RANGE_BOX": format_range_box_summary(
            analysis.range_box,
            price_format=price_format,
            exhaustion_touches=config.range_exhaustion_touches,
        ),
        f"{prefix}_VOLATILITY_RATIO": _volatility_ratio(analysis),
        f"{prefix}_VOLUME_RELATIVE": volume_relative(analysis),
        f"{prefix}_VOLUME_SPIKE": volume_spike(analysis),
        f"{prefix}_INTERVAL_LABEL": interval_label,
        f"{prefix}_CANDLE_COUNT": str(len(rendered_candles)),
        f"{prefix}_CANDLE_TABLE_CSV": render_csv_table(
            rendered_candles,
            htf=is_daily,
            price_format=price_format,
            compact=is_compact_mode,
            include_volume=(config.volume_available if is_compact_mode else True),
        ),
        f"{prefix}_SWINGS_TABLE": swings_table,
        f"{prefix}_EQUAL_HIGHS": eq_highs,
        f"{prefix}_EQUAL_LOWS": eq_lows,
        f"{prefix}_FVG_TABLE": fvg_table,
        f"{prefix}_FVG_COUNT": str(config.fvg_table_rows),
        f"{prefix}_OB_TABLE": ob_table,
        f"{prefix}_OB_COUNT": str(config.ob_table_rows),
    }


def render_structure_context_block(
    analysis: TimeframeAnalysis,
    timeframe: str,
    current_price: Decimal,
    config: cfg.Config,
    *,
    compact: bool = False,
) -> str:
    """Render blok konteks struktur pasar SMC v2 (Dealing Range, Swings, FVG ce, OB mt)."""
    is_daily = not cfg.is_intraday_interval(timeframe)
    interval_lbl = cfg.interval_label(timeframe)

    dealing_range_block = _build_dealing_range_block(
        current_price, analysis, price_format=config.price_format
    )

    swings_table, eq_highs, eq_lows, fvg_table, ob_table = _render_timeframe_tables(
        analysis,
        is_daily=is_daily,
        config=config,
        current_price=current_price,
        filter_poi_distance=True,
    )

    if compact:
        lines = [
            f"### Struktur ({interval_lbl})",
            f"- Struct: {analysis.structure_class.value} | Regime: {analysis.market_regime.value} | VolRatio: {_volatility_ratio(analysis)}",
            dealing_range_block,
            format_range_box_summary(
                analysis.range_box,
                price_format=config.price_format,
                exhaustion_touches=config.range_exhaustion_touches,
            ),
            f"- EQH: {eq_highs} | EQL: {eq_lows}",
            f"Swings ({interval_lbl}):",
            "```",
            swings_table,
            "```",
            f"FVG ({interval_lbl}, stamp,tipe,lower,upper,ce,status):",
            "```",
            fvg_table,
            "```",
            f"OB ({interval_lbl}, stamp,tipe,lower,upper,mt,status):",
            "```",
            ob_table,
            "```",
        ]
        return "\n".join(lines)

    lines = [
        f"### Konteks Struktur Pasar ({interval_lbl})",
        f"- Klasifikasi Struktur (Mekanis): {analysis.structure_class.value}",
        f"- Regime Pasar (Mekanis): {analysis.market_regime.value}",
        dealing_range_block,
        format_range_box_summary(
            analysis.range_box,
            price_format=config.price_format,
            exhaustion_touches=config.range_exhaustion_touches,
        ),
        f"- Kompresi Volatilitas (rasio ATR vs rata-rata 50 bar): {_volatility_ratio(analysis)}",
        f"- Equal Highs (Liquidity Pool): {eq_highs}",
        f"- Equal Lows (Liquidity Pool): {eq_lows}",
        "",
        f"#### Sequence Swing Terdeteksi ({interval_lbl}, oldest→newest)",
        "```",
        swings_table,
        "```",
        "",
        f"#### FVG Mekanis Unfilled ({interval_lbl}, oldest→newest, kolom: stamp,tipe,lower,upper,ce,status)",
        "```",
        fvg_table,
        "```",
        "",
        f"#### Order Block Aktif ({interval_lbl}, oldest→newest, kolom: stamp,tipe,lower,upper,mt,status)",
        "```",
        ob_table,
        "```",
    ]
    return "\n".join(lines)


def build_payload(
    *,
    symbol: str,
    generated_at: datetime,
    current_price: Decimal,
    htf: TimeframeAnalysis,
    mtf: TimeframeAnalysis,
    ltf: TimeframeAnalysis,
    htf_candles: Sequence[Candle],
    mtf_candles: Sequence[Candle],
    ltf_candles: Sequence[Candle],
    config: cfg.Config,
) -> dict[str, str]:
    """Build the complete placeholder map (spec §10).

    All price values are rendered through ``config.price_format`` — the
    tick-size derived precision (magnitude fallback when the tick is unknown).
    For the frozen BTCUSDT sample both agree, so the artifact is unchanged.
    """
    if (
        htf.reference_facts is None
        or mtf.reference_facts is None
        or ltf.reference_facts is None
    ):
        raise SmcPromptError(
            "Reference facts missing from analysis; aborting before render."
        )

    fmt = config.price_format.fmt
    payload: dict[str, str] = {
        "PAIR": symbol.upper(),
        "GENERATED_AT_UTC": cfg.fmt_generated_at(generated_at),
        "SESSION_KILLZONE_UTC": fmt_session_killzone(generated_at),
        "CURRENT_PRICE": fmt(current_price),
        "ATR_PCT_OF_PRICE": atr_pct_of_price(htf, current_price),
    }

    payload.update(
        _build_timeframe_payload(
            "HTF",
            htf,
            htf_candles,
            interval_label=config.htf_interval_label,
            is_daily=not cfg.is_intraday_interval(config.htf_interval),
            render_candle_count=config.htf_render_candles,
            current_price=current_price,
            config=config,
            filter_poi_distance=False,
        )
    )
    payload.update(
        _build_timeframe_payload(
            "MTF",
            mtf,
            mtf_candles,
            interval_label=config.mtf_interval_label,
            is_daily=not cfg.is_intraday_interval(config.mtf_interval),
            render_candle_count=config.mtf_render_candles,
            current_price=current_price,
            config=config,
            filter_poi_distance=True,
        )
    )
    payload.update(
        _build_timeframe_payload(
            "LTF",
            ltf,
            ltf_candles,
            interval_label=config.ltf_interval_label,
            is_daily=not cfg.is_intraday_interval(config.ltf_interval),
            render_candle_count=config.ltf_render_candles,
            current_price=current_price,
            config=config,
            filter_poi_distance=True,
        )
    )

    if config.include_atr:
        if htf.atr is None or mtf.atr is None or ltf.atr is None:
            raise SmcPromptError(
                "ATR requested but not computable; aborting before render."
            )
        payload["HTF_ATR14"] = cfg.fmt_atr(htf.atr)
        payload["MTF_ATR14"] = cfg.fmt_atr(mtf.atr)
        payload["LTF_ATR14"] = cfg.fmt_atr(ltf.atr)

    _validate_payload(payload, include_atr=config.include_atr)
    return payload


def _validate_payload(payload: dict[str, str], *, include_atr: bool) -> None:
    required = list(REQUIRED_PLACEHOLDERS)
    if include_atr:
        required.extend(OPTIONAL_PLACEHOLDERS)

    missing = [key for key in required if key not in payload]
    if missing:
        raise SmcPromptError(
            "Missing placeholder values: " + ", ".join(missing) + "."
        )

    empty = [key for key in required if not str(payload[key]).strip()]
    if empty:
        raise SmcPromptError(
            "Empty placeholder values: " + ", ".join(empty) + "."
        )


def _tidy(text: str) -> str:
    """Normalize to byte-stable output: LF only, no trailing ws, one final LF."""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in normalized.split("\n")]
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n"


def check_unresolved_placeholders(
    text: str, declared: set[str] | None = None
) -> list[str]:
    """Return placeholder names left unresolved in ``text`` (Phase 5, #16).

    Uses a targeted ``\\{\\{\\s*\\w+\\s*\\}\\}`` regex instead of a naive
    ``"{{" in text`` substring scan, so a literal ``{{`` / ``}}`` that
    legitimately belongs to the rendered body cannot false-positive. When
    ``declared`` is given, only tags naming a **declared** placeholder are
    reported — a literal ``{{100}}`` in the body is ignored because ``100`` is
    not a declared placeholder, while a declared key that was somehow left
    un-substituted is reported. Undeclared tags are already rejected earlier by
    ``StrictUndefined`` during the render itself.
    """

    found = _PLACEHOLDER_RE.findall(text)
    if declared is None:
        return sorted(set(found))
    return sorted({name for name in found if name in declared})


def render(
    payload: dict[str, str],
    *,
    include_atr: bool = True,
    provider_name: str = "Binance",
    auxiliary_context: AuxiliaryContext | None = None,
    derivatives_context_line: str = "",
    btc_benchmark_line: str = "",
    smt_context_line: str = "",
    qt_context_block: str = "",
    execution_note_line: str = "",
    is_fx_cfd_cost_model: bool = False,
    is_offline: bool = False,
    prompt_mode: str = cfg.PROMPT_MODE_FULL,
    regime_flags: dict[str, bool] | None = None,
    volume_available: bool = True,
) -> RenderedPrompt:
    """Render the template with strict undefined handling.

    The two ATR lines are wrapped in ``{% if INCLUDE_ATR %}`` in the template;
    ``include_atr`` is passed as a render variable so ``--no-atr`` is driven by
    Jinja control flow rather than brittle line-string filtering. The output is
    byte-stable in both cases.

    ``provider_name`` is the data source named on the prompt's provenance line
    (e.g. ``Twelve Data``). It is a render variable rather than a payload
    placeholder so the frozen template stays provider-agnostic; the default
    reproduces the original Binance wording byte for byte.
    """

    aux = AuxiliaryContext.resolve(
        auxiliary_context,
        derivatives_context_line=derivatives_context_line,
        btc_benchmark_line=btc_benchmark_line,
        smt_context_line=smt_context_line,
        qt_context_block=qt_context_block,
        execution_note_line=execution_note_line,
    )
    mode = cfg.normalize_prompt_mode(prompt_mode)
    flags = (
        regime_flags
        if regime_flags is not None
        else _compute_regime_flags_from_payload(payload)
    )
    csv_columns = "stamp,o,h,l,c,v" if volume_available else "stamp,o,h,l,c"
    cost_model = cfg.cost_model_label(is_fx_cfd_cost_model)
    flowstate_mcp_hint = cfg.resolve_flowstate_mcp_hint(
        cost_model,
        provider_name,
        is_offline=is_offline,
    )
    flowstate_mcp_note_line = cfg.format_flowstate_mcp_note_line(
        payload.get("PAIR", ""),
        flowstate_mcp_hint=flowstate_mcp_hint,
        has_smt_context=bool(aux.smt_context_line),
    )

    env = _template_env()
    try:
        template = env.from_string(template_source(mode))
        text = template.render(
            **{
                **payload,
                INCLUDE_ATR_VAR: include_atr,
                # A provider name is a literal string, never markup, and the
                # template is autoescape=False; escaping here is what keeps a
                # provider label from ever being read as a Jinja tag.
                PROVIDER_NAME_VAR: html.escape(provider_name, quote=False),
                DERIVATIVES_CONTEXT_VAR: aux.derivatives_line,
                BTC_BENCHMARK_VAR: aux.btc_benchmark_line,
                SMT_CONTEXT_VAR: aux.smt_context_line,
                QT_CONTEXT_VAR: aux.qt_context_block,
                MARKET_EXECUTION_NOTE_VAR: aux.execution_note_line,
                IS_FX_CFD_COST_MODEL_VAR: is_fx_cfd_cost_model,
                "SKILL_PROTOCOL_VERSION": cfg.SKILL_PROTOCOL_VERSION,
                "COST_MODEL": cost_model,
                FLOWSTATE_MCP_HINT_VAR: flowstate_mcp_hint,
                FLOWSTATE_MCP_NOTE_VAR: flowstate_mcp_note_line,
                "VOLUME_AVAILABLE": volume_available,
                "CSV_COLUMNS": csv_columns,
                **flags,
            }
        )
    except TemplateError as exc:
        raise SmcPromptError(f"Template rendering failed: {exc}.")

    unresolved = check_unresolved_placeholders(text, set(payload))
    if unresolved:
        raise SmcPromptError(
            "Template rendering left unresolved placeholder(s): "
            + ", ".join(unresolved)
            + "; aborting."
        )

    return RenderedPrompt(text=_tidy(text), placeholders=dict(payload))
