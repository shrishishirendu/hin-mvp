"""Data quality (MON-04). Readings with a quality issue stay visible but are left out of baselines and deviation rules,
so bad data cannot raise or hide a flag. Issues are worked out from the readings each time; nothing is guessed or fixed."""
from datetime import datetime, timedelta, timezone
from statistics import median

from ..models import Observation

# The largest change between two readings taken within an hour that is still physiologically believable.
JUMP_PER_HOUR = {"bp": 40, "hr": 50, "temp": 2.0, "spo2": 8, "rr": 15, "weight": 3, "glucose": 10}
DUPLICATE_WINDOW = timedelta(minutes=10)


def aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def issues_for(readings: list[Observation]) -> dict[str, list[str]]:
    """Reading id -> issues, for one measure's readings."""
    out: dict[str, list[str]] = {r.id: [] for r in readings}
    rs = sorted(readings, key=lambda r: aware(r.observed_at))
    for r in rs:
        if r.unit_assumed:
            out[r.id].append("Unit not stated; the standard unit is assumed")
    for a, b in zip(rs, rs[1:]):
        gap = aware(b.observed_at) - aware(a.observed_at)
        same = a.value == b.value and a.value2 == b.value2
        if gap <= DUPLICATE_WINDOW and not same:
            msg = "Conflicts with another reading taken within 10 minutes"
            out[a.id].append(msg)
            out[b.id].append(msg)
        elif gap <= timedelta(hours=1):
            limit = JUMP_PER_HOUR.get(a.code)
            jump = max(abs(b.value - a.value), abs((b.value2 or 0) - (a.value2 or 0)))
            if limit is not None and jump > limit:
                out[b.id].append(f"Changed by {jump:g} within an hour of the previous reading")
    return {k: v for k, v in out.items() if v}


def gap_issue(readings: list[Observation], now: datetime) -> str | None:
    """A series that was regular and has stopped: the last reading is older than twice the usual interval (and 3 days)."""
    if len(readings) < 3:
        return None
    ts = sorted(aware(r.observed_at) for r in readings)
    usual = median((b - a).total_seconds() for a, b in zip(ts, ts[1:]))
    since = (now - ts[-1]).total_seconds()
    if since > max(2 * usual, 3 * 86400):
        return f"No reading for {int(since // 86400)} days; they usually come every {max(1, round(usual / 86400))} day(s)"
    return None
