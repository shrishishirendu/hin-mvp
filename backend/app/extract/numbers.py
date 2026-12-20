"""Spoken numbers: "one hundred and forty-two" -> 142, "thirty-six point nine" -> 36.9. Digits pass through."""
import re

UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                     "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}
WORD = r"(?:seventeen|thirteen|fourteen|eighteen|nineteen|thousand|fifteen|sixteen|seventy|hundred|eleven|twelve|twenty|thirty|eighty|ninety|three|seven|eight|forty|fifty|sixty|zero|four|five|nine|one|two|six|ten)(?![a-z])"
NUM = rf"(?:\d+(?:\.\d+)?|{WORD}(?:(?:[ -]|\s+and\s+|\s+point\s+){WORD})*)"


def parse_number(text: str) -> float | None:
    t = text.strip().lower().replace(",", "")
    if re.fullmatch(r"\d+(?:\.\d+)?", t):
        return float(t)
    whole, _, frac = t.partition(" point ")
    tokens = [w for w in re.split(r"[ -]+", whole) if w and w != "and"]
    if not tokens or tokens == ["a"]:
        return None
    total, current = 0, 0
    for w in tokens:
        if w in UNITS:
            current += UNITS[w]
        elif w in TENS:
            current += TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w == "thousand":
            total += (current or 1) * 1000
            current = 0
        elif w == "a":
            current += 0
        else:
            return None
    value = float(total + current)
    if frac:
        digits = [UNITS.get(w) for w in frac.split()]
        if any(d is None or d > 9 for d in digits):
            return None
        value += float("0." + "".join(str(d) for d in digits))
    return value


def fmt(v: float) -> str:
    return str(int(v)) if v == int(v) else f"{v:g}"
