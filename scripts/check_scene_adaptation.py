"""Automatic checks of the adapt-sage-scene skill (.claude/skills/adapt-sage-scene/SKILL.md).

    python3 scripts/check_scene_adaptation.py <output file> [...]
    python3 scripts/check_scene_adaptation.py data/scenes/*.json

An output file holds one skill output object ({id, suite, deletions, initial_appraisals,
flags}) or a list of them; a scene file in data/scenes/ is one such object. For each scene:
every deleted span is copied verbatim and occurs exactly once in its SAGE field; the text left
after the deletions and the four initial appraisals name no attachment type and do not say
依恋; all four appraisals are present and 40 to 90 Chinese characters long; the SAGE record is
an adult's. Exits non-zero when any scene fails; nothing that fails may be merged.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sage_attach.scenes import (  # noqa: E402
    ATTACHMENT_TYPE_ORDER, DELETION_KEYS, DELETION_RULES, SCENE_KEYS, apply_deletions, load_cards, sage_age,
    sage_record,
)

APPRAISAL_HAN_RANGE = (40, 90)


def banned_words() -> list[str]:
    cards = load_cards()
    return [*(cards["types"][t]["name_zh"] for t in ATTACHMENT_TYPE_ORDER), "焦虑型", "回避型", "依恋",
            *ATTACHMENT_TYPE_ORDER]


def han_count(text: str) -> int:
    return len(re.findall(r"[一-鿿]", text))


def check_scene(suite: str, sage_id: str, deletions: list[dict[str, Any]], appraisals: dict[str, Any]) -> list[str]:
    """The problems of one adapted scene."""
    problems: list[str] = []
    try:
        record = sage_record(suite, sage_id)
    except ValueError as exc:
        return [str(exc)]
    if sage_age(record) < 18:
        problems.append(f"SAGE record is a minor's (age {sage_age(record)}); minors run only in plain mode")
    for i, d in enumerate(deletions):
        field, text = d.get("field"), d.get("text")
        if field in ("player", "scene") and isinstance(text, str) and text:
            count = record[field].count(text)
            if count != 1:
                problems.append(f"deletions[{i}]: occurs {count} times in SAGE {field}: {text[:40]!r}")
    try:
        remaining = apply_deletions(record, deletions, "deletions")
    except ValueError as exc:
        problems.append(str(exc))
        remaining = {"player": "", "scene": ""}
    words = banned_words()
    for field, text in remaining.items():
        problems += [f"{field} after deletions still says {w!r}" for w in words if w in text]
    if set(appraisals) != set(ATTACHMENT_TYPE_ORDER):
        problems.append(f"initial_appraisals must have exactly {list(ATTACHMENT_TYPE_ORDER)}, got {sorted(appraisals)}")
    for t, text in appraisals.items():
        if not isinstance(text, str):
            problems.append(f"initial_appraisals.{t} must be a string")
            continue
        problems += [f"initial_appraisals.{t} says {w!r}" for w in words if w in text]
        n = han_count(text)
        if not APPRAISAL_HAN_RANGE[0] <= n <= APPRAISAL_HAN_RANGE[1]:
            problems.append(f"initial_appraisals.{t} has {n} Chinese characters; the skill asks for "
                            f"{APPRAISAL_HAN_RANGE[0]} to {APPRAISAL_HAN_RANGE[1]}")
    return problems


def check_output(obj: Any) -> tuple[str, list[str]]:
    """One skill output object: its shape, then check_scene."""
    if not isinstance(obj, dict) or set(obj) != set(SCENE_KEYS):
        keys = sorted(obj) if isinstance(obj, dict) else type(obj).__name__
        return "?", [f"a skill output needs exactly the keys {list(SCENE_KEYS)}, got {keys}"]
    name = f"{obj['suite']} {obj['id']}"
    problems: list[str] = []
    for i, d in enumerate(obj["deletions"]):
        if not isinstance(d, dict) or set(d) != set(DELETION_KEYS):
            problems.append(f"deletions[{i}] needs exactly {list(DELETION_KEYS)}")
        elif d["rule"] not in DELETION_RULES or not isinstance(d["reason"], str) or not d["reason"].strip():
            problems.append(f"deletions[{i}] needs a rule from {list(DELETION_RULES)} and a reason, got {d['rule']!r}")
    if not isinstance(obj["flags"], list) or not all(isinstance(f, str) for f in obj["flags"]):
        problems.append("flags must be a list of strings")
    if problems:
        return name, problems
    return name, check_scene(obj["suite"], obj["id"], obj["deletions"], obj["initial_appraisals"])


def check_file(path: Path) -> list[tuple[str, list[str]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [check_output(obj) for obj in (data if isinstance(data, list) else [data])]


def main(paths: list[str]) -> int:
    failed = 0
    for path in paths:
        for name, problems in check_file(Path(path)):
            print(f"{path} [{name}]: {'FAIL' if problems else 'ok'}")
            for line in problems:
                print(f"  - {line}")
            failed += bool(problems)
    print(f"{failed} failing" if failed else "all pass")
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    sys.exit(main(sys.argv[1:]))
