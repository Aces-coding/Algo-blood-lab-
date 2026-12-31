"""
DST-aware global market-open session window guard (pure Python stdlib).

Allowed trading windows (half-open intervals [start, end)):
  - NYC Open:          09:30 - 11:00 America/New_York  (Stocks, Forex, Crypto)
  - UK / London Open:  08:00 - 10:00 Europe/London     (Forex, Crypto; US Stocks BLOCKED)
  - Asian / Tokyo Open: 09:00 - 11:00 Asia/Tokyo       (Forex, Crypto; US Stocks BLOCKED)

Outside those 3 windows: ALL new entries are strictly blocked with reason
`OUTSIDE_SESSION_WINDOW`. Open paper positions are allowed to resolve at TP/SL.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


OUTSIDE_SESSION_WINDOW = "OUTSIDE_SESSION_WINDOW"
ASSET_NOT_ELIGIBLE_FOR_SESSION = "ASSET_NOT_ELIGIBLE_FOR_SESSION"


@dataclass(frozen=True)
class SessionWindowSpec:
    """Definition of one market-open session window in its local timezone."""

    code: str
    label: str
    tz_name: str
    start_hour: int
    start_minute: int
    end_hour: int
    end_minute: int
    eligible_asset_classes: Tuple[str, ...]


SESSION_WINDOWS: Tuple[SessionWindowSpec, ...] = (
    SessionWindowSpec(
        code="NYC_OPEN",
        label="NYC Open (09:30-11:00 ET)",
        tz_name="America/New_York",
        start_hour=9,
        start_minute=30,
        end_hour=11,
        end_minute=0,
        eligible_asset_classes=("stocks", "forex", "crypto"),
    ),
    SessionWindowSpec(
        code="LONDON_OPEN",
        label="UK / London Open (08:00-10:00 London)",
        tz_name="Europe/London",
        start_hour=8,
        start_minute=0,
        end_hour=10,
        end_minute=0,
        eligible_asset_classes=("forex", "crypto"),
    ),
    SessionWindowSpec(
        code="TOKYO_OPEN",
        label="Asian / Tokyo Open (09:00-11:00 Tokyo)",
        tz_name="Asia/Tokyo",
        start_hour=9,
        start_minute=0,
        end_hour=11,
        end_minute=0,
        eligible_asset_classes=("forex", "crypto"),
    ),
)

_ZONE_CACHE = {}


def _get_zoneinfo(tz_name: str) -> Optional[ZoneInfo]:
    if tz_name in _ZONE_CACHE:
        return _ZONE_CACHE[tz_name]
    try:
        zi = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        zi = None
    _ZONE_CACHE[tz_name] = zi
    return zi


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> int:
    """Return day-of-month for the nth occurrence (1-based) of weekday (0=Mon..6=Sun)."""
    first = datetime(year, month, 1)
    delta = (weekday - first.weekday()) % 7
    return 1 + delta + (n - 1) * 7


def _last_weekday_of_month(year: int, month: int, weekday: int) -> int:
    """Return day-of-month for the last occurrence of weekday (0=Mon..6=Sun)."""
    if month == 12:
        next_first = datetime(year + 1, 1, 1)
    else:
        next_first = datetime(year, month + 1, 1)
    last_day = next_first - timedelta(days=1)
    delta = (last_day.weekday() - weekday) % 7
    return last_day.day - delta


def _fallback_local_dt(dt_utc: datetime, tz_name: str) -> datetime:
    """
    Exact US/UK/Japan DST fallback used ONLY if Windows lacks system tzdata.
    Never used when zoneinfo finds the IANA database.
    """
    y = dt_utc.year
    if tz_name == "Asia/Tokyo":
        return dt_utc + timedelta(hours=9)

    if tz_name == "America/New_York":
        # US DST: 2nd Sunday in March 07:00 UTC -> 1st Sunday in November 06:00 UTC
        start_day = _nth_weekday_of_month(y, 3, 6, 2)
        end_day = _nth_weekday_of_month(y, 11, 6, 1)
        dst_start = datetime(y, 3, start_day, 7, 0, tzinfo=timezone.utc)
        dst_end = datetime(y, 11, end_day, 6, 0, tzinfo=timezone.utc)
        offset_h = -4 if (dst_start <= dt_utc < dst_end) else -5
        return dt_utc + timedelta(hours=offset_h)

    if tz_name == "Europe/London":
        # UK DST (BST): last Sunday in March 01:00 UTC -> last Sunday in October 01:00 UTC
        start_day = _last_weekday_of_month(y, 3, 6)
        end_day = _last_weekday_of_month(y, 10, 6)
        dst_start = datetime(y, 3, start_day, 1, 0, tzinfo=timezone.utc)
        dst_end = datetime(y, 10, end_day, 1, 0, tzinfo=timezone.utc)
        offset_h = 1 if (dst_start <= dt_utc < dst_end) else 0
        return dt_utc + timedelta(hours=offset_h)

    raise ValueError(f"Unsupported timezone fallback: {tz_name}")


def to_local(dt: datetime, tz_name: str) -> datetime:
    """Convert an aware datetime (or naive treated as UTC) into the target timezone."""
    dt_utc = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    zi = _get_zoneinfo(tz_name)
    if zi is not None:
        return dt_utc.astimezone(zi)
    return _fallback_local_dt(dt_utc, tz_name)


def to_eastern(dt: datetime) -> datetime:
    """Convert any timestamp to America/New_York (EST/EDT)."""
    return to_local(dt, "America/New_York")


def get_active_sessions(dt_utc: datetime, weekdays_only: bool = True) -> List[SessionWindowSpec]:
    """Return all session windows active at `dt_utc` using half-open [start, end) bounds."""
    active: List[SessionWindowSpec] = []
    for spec in SESSION_WINDOWS:
        local = to_local(dt_utc, spec.tz_name)
        if weekdays_only and local.weekday() >= 5:
            continue
        cur_min = local.hour * 60 + local.minute
        start_min = spec.start_hour * 60 + spec.start_minute
        end_min = spec.end_hour * 60 + spec.end_minute
        if start_min <= cur_min < end_min:
            active.append(spec)
    return active


def check_session_access(
    dt_utc: datetime,
    asset_class: str,
    weekdays_only: bool = True,
) -> Tuple[bool, str, Optional[str]]:
    """
    Check if `asset_class` ('stocks', 'forex', 'crypto') is allowed to open a new trade.

    Returns (allowed, reason, active_session_code_or_none).
    """
    normalized = asset_class.strip().lower()
    active = get_active_sessions(dt_utc, weekdays_only=weekdays_only)
    if not active:
        return False, OUTSIDE_SESSION_WINDOW, None

    for spec in active:
        if normalized in spec.eligible_asset_classes:
            return True, "ok", spec.code

    # Active session exists (e.g. London or Tokyo), but asset class isn't allowed there (e.g. US stocks)
    return False, ASSET_NOT_ELIGIBLE_FOR_SESSION, active[0].code


def next_session_open_utc(dt_utc: datetime, asset_class: Optional[str] = None) -> Tuple[SessionWindowSpec, datetime]:
    """Find the next upcoming session open strictly after `dt_utc`."""
    base = dt_utc.replace(tzinfo=timezone.utc) if dt_utc.tzinfo is None else dt_utc.astimezone(timezone.utc)
    normalized = asset_class.strip().lower() if asset_class else None
    candidates: List[Tuple[datetime, SessionWindowSpec]] = []

    for spec in SESSION_WINDOWS:
        if normalized and normalized not in spec.eligible_asset_classes:
            continue
        local_base = to_local(base, spec.tz_name)
        zi = _get_zoneinfo(spec.tz_name)
        for day_offset in range(0, 5):
            cand_date = local_base.date() + timedelta(days=day_offset)
            if cand_date.weekday() >= 5:
                continue
            cand_naive = datetime(
                cand_date.year,
                cand_date.month,
                cand_date.day,
                spec.start_hour,
                spec.start_minute,
                0,
            )
            if zi is not None:
                cand_local = cand_naive.replace(tzinfo=zi)
                cand_utc = cand_local.astimezone(timezone.utc)
            else:
                # Approximate UTC via iterating offset from base day
                probe = datetime(cand_date.year, cand_date.month, cand_date.day, 12, 0, tzinfo=timezone.utc)
                probe_local = _fallback_local_dt(probe, spec.tz_name)
                offset = probe_local.replace(tzinfo=timezone.utc) - probe
                cand_utc = cand_naive.replace(tzinfo=timezone.utc) - offset
            if cand_utc > base:
                candidates.append((cand_utc, spec))
                break

    candidates.sort(key=lambda item: item[0])
    next_utc, next_spec = candidates[0]
    return next_spec, next_utc


def describe_session_status(now_utc: Optional[datetime] = None) -> str:
    """Plain-English status line in Eastern Time (active session or countdown to next open)."""
    current = datetime.now(timezone.utc) if now_utc is None else now_utc.astimezone(timezone.utc)
    now_et = to_eastern(current)
    et_label = now_et.strftime("%a %Y-%m-%d %H:%M ET")
    active = get_active_sessions(current)

    if active:
        names = ", ".join(s.label for s in active)
        eligible = sorted({a for s in active for a in s.eligible_asset_classes})
        return f"[{et_label}] ACTIVE: {names} | Eligible: {', '.join(eligible)}"

    next_spec, next_utc = next_session_open_utc(current)
    delta = next_utc - current
    total_mins = max(0, int(delta.total_seconds() // 60))
    hours, mins = divmod(total_mins, 60)
    next_et = to_eastern(next_utc).strftime("%a %H:%M ET")
    return (
        f"[{et_label}] CLOSED ({OUTSIDE_SESSION_WINDOW}) | "
        f"Next Open: {next_spec.label} at {next_et} (in {hours}h {mins:02d}m)"
    )
