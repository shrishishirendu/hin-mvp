"""The patient's own baseline and trend (MON-02). Baseline: the median of clean readings 8 to 90 days ago (at least 3).
Recent: clean readings in the last 7 days. Trend: least-squares slope over the last 30 days, per week."""
from datetime import datetime, timedelta
from statistics import median

from ..models import Observation
from .quality import aware

RECENT = timedelta(days=7)
BASELINE_FROM = timedelta(days=90)
TREND = timedelta(days=30)
MIN_BASELINE = 3


def parts(code: str) -> list[str]:
    return ["systolic", "diastolic"] if code == "bp" else ["value"]


def get(r: Observation, part: str) -> float:
    return r.value2 if part == "diastolic" else r.value


def summarise(code: str, clean: list[Observation], now: datetime) -> dict:
    base = [r for r in clean if now - BASELINE_FROM <= aware(r.observed_at) < now - RECENT]
    recent = [r for r in clean if aware(r.observed_at) >= now - RECENT]
    trend_rs = [r for r in clean if aware(r.observed_at) >= now - TREND]
    out = {"baseline": None, "recent": None, "trend_per_week": None, "baseline_note": None}
    if len(base) >= MIN_BASELINE:
        out["baseline"] = {p: round(median(get(r, p) for r in base), 1) for p in parts(code)}
        out["baseline"].update(n=len(base), low={p: min(get(r, p) for r in base) for p in parts(code)},
                               high={p: max(get(r, p) for r in base) for p in parts(code)},
                               start=min(aware(r.observed_at) for r in base), end=max(aware(r.observed_at) for r in base))
    else:
        out["baseline_note"] = f"Not enough readings for a baseline: {len(base)} of {MIN_BASELINE} needed from 8 to 90 days ago"
    if recent:
        out["recent"] = {p: round(sum(get(r, p) for r in recent) / len(recent), 1) for p in parts(code)}
        out["recent"]["n"] = len(recent)
        if out["baseline"]:
            out["change"] = {p: round(out["recent"][p] - out["baseline"][p], 1) for p in parts(code)}
            out["change_pct"] = {p: round(100 * (out["recent"][p] - out["baseline"][p]) / out["baseline"][p], 1)
                                 for p in parts(code) if out["baseline"][p]}
    if len(trend_rs) >= 3:
        t0 = min(aware(r.observed_at) for r in trend_rs)
        xs = [(aware(r.observed_at) - t0).total_seconds() / (7 * 86400) for r in trend_rs]
        if max(xs) - min(xs) > 0.2:
            out["trend_per_week"] = {}
            for p in parts(code):
                ys = [get(r, p) for r in trend_rs]
                mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
                den = sum((x - mx) ** 2 for x in xs)
                out["trend_per_week"][p] = round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den, 1) if den else 0.0
    return out
