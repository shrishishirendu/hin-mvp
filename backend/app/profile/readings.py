"""Reading codes, their units and labels (PRF-04). Units are fixed per code so readings stay comparable."""
import re

CODES = {
    "bp": {"label": "Blood pressure", "unit": "mmHg", "pair": True, "range": (40, 300)},
    "hr": {"label": "Heart rate", "unit": "bpm", "range": (20, 250)},
    "temp": {"label": "Temperature", "unit": "°C", "range": (30, 45)},
    "spo2": {"label": "Oxygen saturation", "unit": "%", "range": (50, 100)},
    "rr": {"label": "Respiratory rate", "unit": "/min", "range": (4, 80)},
    "weight": {"label": "Weight", "unit": "kg", "range": (1, 400)},
    "glucose": {"label": "Blood glucose", "unit": "mmol/L", "range": (0.5, 50)},
}
SOURCES = {
    "patient_reported": "Patient-reported",
    "device": "Device",
    "imported": "Imported",
    "clinician_verified": "Clinician-verified",
}
# The extractor's vital names (CTX-01) to reading codes.
FROM_VITAL = {"Blood pressure": "bp", "Blood pressure (unclear)": "bp", "Heart rate": "hr", "Temperature": "temp",
              "Oxygen saturation": "spo2", "Respiratory rate": "rr"}
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def parse(code: str, text: str | None) -> tuple[float, float | None] | None:
    """Numbers from a value as said, e.g. "142/88" or "36.9". Anything that is not clean numbers gives None,
    so a misheard value such as "140 to over 88" is never guessed into a reading."""
    if not text:
        return None
    t = text.strip()
    if CODES[code].get("pair"):
        m = re.fullmatch(r"(\d{2,3})\s*(?:/|over)\s*(\d{2,3})", t)
        if not m:
            return None
        return float(m.group(1)), float(m.group(2))
    m = re.fullmatch(r"(\d+(?:\.\d+)?)", t)
    return (float(m.group(1)), None) if m else None


def in_range(code: str, value: float, value2: float | None) -> bool:
    lo, hi = CODES[code]["range"]
    return lo <= value <= hi and (value2 is None or lo <= value2 <= hi)


def label(source: str, verified: bool) -> str:
    if source == "clinician_verified":
        return SOURCES[source]
    return f"Clinician-verified ({SOURCES[source].lower()})" if verified else SOURCES[source]


def fmt(code: str, value: float, value2: float | None) -> str:
    n = lambda x: f"{x:g}"  # noqa: E731
    return f"{n(value)}/{n(value2)}" if value2 is not None else n(value)
