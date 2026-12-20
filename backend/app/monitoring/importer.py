"""Reading import from a device or app export (MON-01). Each row is checked; nothing is silently converted or guessed.
Columns: measure, value, taken_at, and optionally unit. Blood pressure values are "148/92". Times without a zone are
read as Sydney time."""
import csv
import io
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ..profile import readings as codes

SYDNEY = ZoneInfo("Australia/Sydney")
MAX_ROWS = 2000
UNIT_ALIASES = {
    "bp": {"mmhg"}, "hr": {"bpm", "/min", "beats/min"}, "temp": {"°c", "c", "degc", "celsius"}, "spo2": {"%", "percent"},
    "rr": {"/min", "breaths/min", "rpm"}, "weight": {"kg"}, "glucose": {"mmol/l"},
}
WRONG_UNITS = {"temp": {"°f", "f", "fahrenheit"}, "weight": {"lb", "lbs", "pounds"}, "glucose": {"mg/dl"}}
LABELS = {c["label"].lower(): k for k, c in codes.CODES.items()} | {k: k for k in codes.CODES} | {
    "blood pressure": "bp", "pulse": "hr", "heart rate": "hr", "temperature": "temp", "sats": "spo2", "spo2": "spo2",
    "oxygen saturation": "spo2", "respiratory rate": "rr", "weight": "weight", "glucose": "glucose", "blood glucose": "glucose"}


def parse_time(s: str) -> datetime | None:
    s = s.strip()
    for fmt in (None, "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00")) if fmt is None else datetime.strptime(s, fmt)
        except ValueError:
            continue
        return (dt.replace(tzinfo=SYDNEY) if dt.tzinfo is None else dt).astimezone(timezone.utc)
    return None


def parse(content: str, now: datetime) -> list[dict]:
    """Rows as {row, ok, error?, code, value, value2, observed_at, unit_assumed}."""
    reader = csv.DictReader(io.StringIO(content.strip()))
    fields = {f.strip().lower(): f for f in (reader.fieldnames or [])}
    missing = [f for f in ("measure", "value", "taken_at") if f not in fields]
    if missing:
        raise ValueError(f"The file needs the columns measure, value and taken_at (missing: {', '.join(missing)})")
    out = []
    for i, raw in enumerate(reader, start=2):
        if i - 1 > MAX_ROWS:
            raise ValueError(f"At most {MAX_ROWS} rows per file")
        row = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
        res = {"row": i, "ok": False, "measure": row.get("measure"), "value_text": row.get("value"), "taken_at": row.get("taken_at")}
        code = LABELS.get(row.get("measure", "").lower())
        if not code:
            out.append({**res, "error": "Unknown measure"}); continue
        unit = row.get("unit", "").lower()
        if unit and unit in WRONG_UNITS.get(code, set()):
            out.append({**res, "error": f"Unit {row['unit']} is not accepted; convert to {codes.CODES[code]['unit']} first"}); continue
        if unit and unit not in UNIT_ALIASES[code]:
            out.append({**res, "error": f"Unit {row['unit']} does not fit {codes.CODES[code]['label'].lower()}"}); continue
        parsed = codes.parse(code, row.get("value", "").replace(" ", "") if code != "bp" else row.get("value", ""))
        if parsed is None:
            out.append({**res, "error": "Value is not a clean number" + (" pair like 148/92" if code == "bp" else "")}); continue
        if not codes.in_range(code, *parsed):
            out.append({**res, "error": "Value outside the possible range"}); continue
        at = parse_time(row.get("taken_at", ""))
        if at is None:
            out.append({**res, "error": "Time not understood; use 2026-12-01 07:30"}); continue
        if at > now + timedelta(minutes=5):
            out.append({**res, "error": "Time is in the future"}); continue
        out.append({**res, "ok": True, "code": code, "value": parsed[0], "value2": parsed[1], "observed_at": at, "unit_assumed": not unit})
    return out
