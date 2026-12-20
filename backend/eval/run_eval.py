"""Evaluation over the synthetic pack (PLT-05). Run after each build: python -m eval.run_eval [--out results.json]

For each scenario, the scripted dialogue stands in for a perfect transcript, so extraction is measured on its own:
precision and recall for findings (with the absent/present flag) and for actions, and the number of report lines
with no source (target 0). Where a stored speech-engine transcript exists (tests/fixtures), word error rate and
medical-term error rate are measured against the script too, and extraction is run on that transcript as well.
No network, no model download: it runs in CI.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.extract.numbers import NUM, fmt, parse_number  # noqa: E402
from app.extract.rules import RuleExtractor  # noqa: E402
from app.knowledge import file_glossary  # noqa: E402
from app.report.compose import Composer, build_sections  # noqa: E402

SCENARIOS = ROOT.parent / "synthetic" / "scenarios"
ASR_FIXTURES = {"SYN-GP-01": ROOT / "tests" / "fixtures" / "gp_visit_whisper_base_en.psv"}
STOP = {"a", "an", "the", "to", "of", "and", "or", "with", "for", "in", "on", "at", "your", "my", "you", "i", "it", "be", "is"}


def words(text: str) -> list[str]:
    text = re.sub(NUM, lambda m: fmt(v) if (v := parse_number(m.group(0))) is not None else m.group(0), text.lower())
    return re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", text.replace("%", " percent"))


def wer(ref: list[str], hyp: list[str]) -> float:
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
    return d[len(hyp)] / max(1, len(ref))


def term_error(ref_text: str, hyp_text: str, entries) -> tuple[float, list[str]]:
    """Share of glossary terms said in the script that the transcript lost."""
    ref, hyp = " ".join(words(ref_text)), " ".join(words(hyp_text))
    said = {n.lower() for e in entries for n in [e.term, *e.synonyms] if len(n) > 3 and re.search(rf"\b{re.escape(n.lower())}\b", ref)}
    missed = sorted(t for t in said if not re.search(rf"\b{re.escape(t)}\b", hyp))
    return (len(missed) / len(said) if said else 0.0), missed


def names(entries) -> dict[str, set[str]]:
    out = {}
    for e in entries:
        group = {n.lower() for n in [e.term, *e.abbreviations, *e.synonyms]}
        for n in group:
            out.setdefault(n, set()).update(group)
    return out


def finding_matches(exp: dict, item, alias: dict[str, set[str]]) -> bool:
    want = exp["text"].lower()
    have = {item.text.lower(), item.source_text.lower()} | alias.get(item.text.lower(), set())
    same = any(h and (h in want or want in h) for h in have)
    return same and bool(exp.get("negated")) == item.negated


def action_matches(exp: dict, item) -> bool:
    a = {w for w in words(exp["text"]) if w not in STOP}
    b = {w for w in words(item.text + " " + item.source_text) if w not in STOP}
    return bool(a) and len(a & b) / len(a) >= 0.5


def score(expected: list[dict], predicted: list, match) -> dict:
    used, hits = set(), 0
    for exp in expected:
        k = next((k for k, it in enumerate(predicted) if k not in used and match(exp, it)), None)
        if k is not None:
            used.add(k)
            hits += 1
    p = hits / len(predicted) if predicted else 0.0
    r = hits / len(expected) if expected else 1.0
    return {"expected": len(expected), "predicted": len(predicted), "matched": hits, "precision": round(p, 3), "recall": round(r, 3),
            "missed": [e["text"] for e in expected if not any(match(e, it) for it in predicted)]}


def evaluate(segments: list[dict], sc: dict, entries, alias) -> dict:
    result = RuleExtractor().extract(segments, {}, entries)
    findings = [i for i in result.items if i.kind == "finding"]
    actions = [i for i in result.items if i.kind == "action"]
    items = [i.dict() | {"review_status": "none", "review_reasons": [], "corrected_text": None} for i in result.items]
    starts = [dict(s, start=float(k)) for k, s in enumerate(segments)]
    _, dropped = build_sections(Composer().write(starts, items, {}), starts)
    return {"findings": score(sc["expected"]["entities"], findings, lambda e, i: finding_matches(e, i, alias)),
            "actions": score(sc["expected"]["actions"], actions, action_matches),
            "report_lines_without_source": dropped}


def main(out: str | None = None) -> dict:
    version, entries = file_glossary()
    entries = list(entries)
    alias = names(entries)
    report = {"glossary_version": version, "extractor": RuleExtractor.name, "scenarios": []}
    for path in sorted(SCENARIOS.glob("*.json")):
        sc = json.loads(path.read_text())
        script = [{"id": f"s{k}", "speaker": f"S{t['speaker'] + 1}", "text": t["text"], "unclear": False} for k, t in enumerate(sc["turns"])]
        row = {"id": sc["id"], "title": sc["title"], "script": evaluate(script, sc, entries, alias)}
        fixture = ASR_FIXTURES.get(sc["id"])
        if fixture and fixture.exists():
            lines = fixture.read_text().splitlines()
            asr = [{"id": f"s{k}", "speaker": ln.split("|")[0], "text": ln.split("|", 1)[1], "unclear": False} for k, ln in enumerate(lines)]
            ref = " ".join(t["text"] for t in sc["turns"])
            hyp = " ".join(s["text"] for s in asr)
            mter, missed = term_error(ref, hyp, entries)
            row["asr"] = {"engine": "faster-whisper base.en", "wer": round(wer(words(ref), words(hyp)), 3),
                          "medical_term_error_rate": round(mter, 3), "terms_lost": missed, **evaluate(asr, sc, entries, alias)}
        report["scenarios"].append(row)
    tot = lambda key, part: sum(s["script"][part][key] for s in report["scenarios"])  # noqa: E731
    report["overall"] = {part: {"precision": round(tot("matched", part) / max(1, tot("predicted", part)), 3),
                                "recall": round(tot("matched", part) / max(1, tot("expected", part)), 3)} for part in ("findings", "actions")}
    report["overall"]["report_lines_without_source"] = sum(s["script"]["report_lines_without_source"] for s in report["scenarios"])
    if out:
        Path(out).write_text(json.dumps(report, indent=1))
    lines = ["| Scenario | Findings P / R | Actions P / R | Unsourced lines | WER | Term error |", "|---|---|---|---|---|---|"]
    for s in report["scenarios"]:
        f, a, asr = s["script"]["findings"], s["script"]["actions"], s.get("asr")
        lines.append(f"| {s['id']} | {f['precision']:.2f} / {f['recall']:.2f} | {a['precision']:.2f} / {a['recall']:.2f} | "
                     f"{s['script']['report_lines_without_source']} | {asr['wer']:.2f} | {asr['medical_term_error_rate']:.2f} |" if asr else
                     f"| {s['id']} | {f['precision']:.2f} / {f['recall']:.2f} | {a['precision']:.2f} / {a['recall']:.2f} | "
                     f"{s['script']['report_lines_without_source']} | – | – |")
    o = report["overall"]
    lines.append(f"| **All** | {o['findings']['precision']:.2f} / {o['findings']['recall']:.2f} | {o['actions']['precision']:.2f} / "
                 f"{o['actions']['recall']:.2f} | {o['report_lines_without_source']} | | |")
    report["markdown"] = "\n".join(lines)
    print(report["markdown"])
    return report


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else None)
