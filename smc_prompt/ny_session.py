"""Aturan kalender sesi perdagangan New York (DST-aware), Killzone, dan Silver Bullet.

Memusatkan seluruh konversi zona waktu ``America/New_York``, pemetaan jendela
Killzone institusional, serta penandaan Silver Bullet (``SB-LDN``, ``SB-AM``,
``SB-PM``) pada satu *seam* agar konfigurasi aplikasi di ``config.py`` dan logika
siklus di ``quarterly_theory.py`` tidak tercampur.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

#: Nama zona waktu IANA acuan untuk Killzone & Quarterly Theory (DST-aware).
NY_TZ_NAME: str = "America/New_York"

#: Tabel jendela Killzone (jam mulai NY inklusif, jam akhir NY eksklusif, tag) untuk penandaan FVG intraday.
KILLZONE_TAG_WINDOWS: tuple[tuple[int, int, str], ...] = (
    (2, 5, "KZ-LDN"),
    (7, 10, "KZ-NYO"),
    (10, 12, "KZ-LC"),
)


def to_ny_datetime(moment: datetime) -> datetime:
    """Konversi datetime ke zona waktu New York (DST-aware)."""

    utc_dt = (
        moment.replace(tzinfo=timezone.utc)
        if moment.tzinfo is None
        else moment.astimezone(timezone.utc)
    )
    return utc_dt.astimezone(ZoneInfo(NY_TZ_NAME))


def _fmt_utc_window_from_ny(
    moment_ny: datetime,
    start_hour_ny: int,
    end_hour_ny: int,
) -> str:
    """Konversi rentang jam NY pada tanggal efektif ``moment_ny`` menjadi rentang ``HH:00-HH:00 UTC``."""

    ny_tz = ZoneInfo(NY_TZ_NAME)
    base_date = moment_ny.date()
    start_ny = datetime.combine(base_date, datetime.min.time(), tzinfo=ny_tz).replace(
        hour=start_hour_ny
    )
    end_day = base_date if end_hour_ny > start_hour_ny else base_date + timedelta(days=1)
    end_ny = datetime.combine(end_day, datetime.min.time(), tzinfo=ny_tz).replace(
        hour=end_hour_ny % 24
    )
    s_utc = start_ny.astimezone(timezone.utc)
    e_utc = end_ny.astimezone(timezone.utc)
    return f"{s_utc:%H:%M}-{e_utc:%H:%M} UTC"


def _killzone_tag_from_ny(ny_dt: datetime) -> str | None:
    """Cari tag Killzone dari jam NY ``ny_dt`` menurut ``KILLZONE_TAG_WINDOWS``."""

    for start_h, end_h, tag in KILLZONE_TAG_WINDOWS:
        if start_h <= ny_dt.hour < end_h:
            return tag
    return None


def _silver_bullet_tag_from_ny(ny_dt: datetime) -> str | None:
    """Cari tag Silver Bullet dari jam NY ``ny_dt`` (``SB-LDN`` 03, ``SB-AM`` 10, ``SB-PM`` 14)."""

    return {3: "SB-LDN", 10: "SB-AM", 14: "SB-PM"}.get(ny_dt.hour)


def qt_silver_bullet_tag(moment: datetime) -> str | None:
    """Kembalikan tag jendela ICT Silver Bullet (``SB-LDN``, ``SB-AM``, ``SB-PM``) berbasis waktu NY."""

    return _silver_bullet_tag_from_ny(to_ny_datetime(moment))


def qt_killzone_tag(moment: datetime) -> str | None:
    """Kembalikan tag Killzone ICT aktif (``KZ-LDN``, ``KZ-NYO``, ``KZ-LC``) berbasis waktu NY DST-aware."""

    return _killzone_tag_from_ny(to_ny_datetime(moment))


def is_ny_equity_open_chaos(moment: datetime) -> bool:
    """Kembalikan ``True`` bila waktu NY berada pada jendela pembukaan ekuitas 09:30–10:00 NY."""

    ny_dt = to_ny_datetime(moment)
    return ny_dt.hour == 9 and ny_dt.minute >= 30


def format_fvg_session_tags(moment: datetime) -> str:
    """Rakit gabungan tag Killzone dan Silver Bullet untuk FVG intraday (kosong bila di luar sesi aktif)."""

    ny_dt = to_ny_datetime(moment)
    tags = [t for t in (_killzone_tag_from_ny(ny_dt), _silver_bullet_tag_from_ny(ny_dt)) if t]
    return "".join(f"[{tag}]" for tag in tags)


def fmt_session_killzone(moment: datetime) -> str:
    """Petakan waktu ``moment`` secara DST-aware (America/New_York) ke jendela Killzone ICT."""

    ny_dt = to_ny_datetime(moment)
    ny_abbr = ny_dt.tzname() or "EST"
    h = ny_dt.hour

    if h >= 18:
        utc_win = _fmt_utc_window_from_ny(ny_dt, 18, 0)
        return f"Asia Session (18:00-00:00 {ny_abbr} / {utc_win})"
    if h < 2:
        utc_win = _fmt_utc_window_from_ny(ny_dt, 0, 2)
        return f"Asia-London Transition (00:00-02:00 {ny_abbr} / {utc_win})"
    if h < 5:
        utc_win = _fmt_utc_window_from_ny(ny_dt, 2, 5)
        return f"London Open Killzone (02:00-05:00 {ny_abbr} / {utc_win})"
    if h < 7:
        utc_win = _fmt_utc_window_from_ny(ny_dt, 5, 7)
        return f"London Lunch / Pre-NY (05:00-07:00 {ny_abbr} / {utc_win})"
    if h < 10:
        utc_win = _fmt_utc_window_from_ny(ny_dt, 7, 10)
        return f"New York Open Killzone (07:00-10:00 {ny_abbr} / {utc_win})"
    if h < 12:
        utc_win = _fmt_utc_window_from_ny(ny_dt, 10, 12)
        return f"NY AM Late / London Close (10:00-12:00 {ny_abbr} / {utc_win})"
    utc_win = _fmt_utc_window_from_ny(ny_dt, 12, 18)
    return f"NY Afternoon / Off-Session (12:00-18:00 {ny_abbr} / {utc_win})"
