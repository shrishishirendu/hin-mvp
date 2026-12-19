"""Check every scenario is well formed and synthetic-only. Run by CI."""
import json
import re
import sys
from pathlib import Path

REQUIRED = {"id", "title", "department", "interaction_type", "participants", "turns", "expected"}
VOICES = {"female_1", "female_2", "male_1", "male_2"}

errors = []
for path in sorted((Path(__file__).parent / "scenarios").glob("*.json")):
    sc = json.loads(path.read_text())
    if missing := REQUIRED - sc.keys():
        errors.append(f"{path.name}: missing {missing}")
        continue
    if len(sc["participants"]) < 2:
        errors.append(f"{path.name}: needs at least two participants")
    for p in sc["participants"]:
        if p.get("voice") not in VOICES:
            errors.append(f"{path.name}: unknown voice for {p.get('name')}")
        if "synthetic" not in p["name"].lower():
            errors.append(f"{path.name}: participant name must be marked synthetic: {p['name']}")
    for t in sc["turns"]:
        if not 0 <= t["speaker"] < len(sc["participants"]):
            errors.append(f"{path.name}: bad speaker index {t['speaker']}")
    text = " ".join(t["text"] for t in sc["turns"])
    if re.search(r"\b\d{3}[- ]?\d{3}[- ]?\d{3}\b", text):
        errors.append(f"{path.name}: looks like a real identifier (9-digit number)")
    if not sc["expected"].get("entities") or not sc["expected"].get("actions"):
        errors.append(f"{path.name}: expected entities and actions are required")
print("\n".join(errors) or "All scenarios valid")
sys.exit(1 if errors else 0)
