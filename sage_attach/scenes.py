"""SAGE's scene profiles, our adult scenes, and the profiles the simulator receives.

data/sage/<suite>/simulator_profile_withfirsttalk.jsonl are SAGE's profile files,
byte for byte. A plain profile is one of their records as SAGE uses it. A scene
file data/scenes/<suite>_<first 8 characters of id>.json is the adapt-sage-scene
skill's output for one adult SAGE record: its id, the spans deleted from its player
and scene text (only spans that would fix, for all four versions alike, what the
attachment card decides; each with a rule R1 to R5 and a reason), one initial
appraisal per attachment type, and the adapter's flags for review. load_scene
rebuilds the simulator's player and scene text from the SAGE record minus the
deletions; task and first_talk are SAGE's.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .simulator import ATTACHMENT_TYPES, SUITES, validate_profile

ROOT = Path(__file__).resolve().parents[1]
CARDS_PATH = ROOT / "data" / "cards" / "attachment_cards_v0_2.json"
SAGE_PROFILE_PATHS = {suite: ROOT / "data" / "sage" / suite / "simulator_profile_withfirsttalk.jsonl"
                      for suite in sorted(SUITES)}
SAGE_RECORD_KEYS = ["id", "player", "scene", "main_cha", "cha_group", "task", "first_talk"]
SAGE_REPO = "https://github.com/Tencent/digitalhuman"
SAGE_COMMIT = "989eb4c9d787f411abc0bbb68533f4f4a55f3f12"
SCENE_KEYS = ("id", "suite", "deletions", "initial_appraisals", "flags")
DELETION_KEYS = ("field", "text", "rule", "reason")
DELETION_RULES = ("R1", "R2", "R3", "R4", "R5")  # the skill's R6 lists what is never deleted
ATTACHMENT_TYPE_ORDER = ("secure", "anxious_preoccupied", "dismissive_avoidant", "fearful_avoidant")
SAGE_AGE_LINE = re.compile(r"^\* 年龄：(\d+)岁\s*$", re.M)


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_cards(path: Path = CARDS_PATH) -> dict[str, Any]:
    cards = json.loads(path.read_text(encoding="utf-8"))
    missing = set(ATTACHMENT_TYPES) - set(cards.get("types", {}))
    if missing:
        raise ValueError(f"{path}: cards missing types {sorted(missing)}")
    return cards


def load_sage_profiles(suite: str) -> dict[str, dict[str, Any]]:
    """SAGE's records of one suite by id, in file order."""
    if suite not in SAGE_PROFILE_PATHS:
        raise ValueError(f"unknown suite {suite!r}")
    path = SAGE_PROFILE_PATHS[suite]
    records: dict[str, dict[str, Any]] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        record = json.loads(line)
        if list(record) != SAGE_RECORD_KEYS:
            raise ValueError(f"{path}:{number}: keys {list(record)} != {SAGE_RECORD_KEYS}")
        if record["id"] in records:
            raise ValueError(f"{path}:{number}: duplicate id {record['id']}")
        records[record["id"]] = record
    return records


def sage_record(suite: str, sage_id: str) -> dict[str, Any]:
    records = load_sage_profiles(suite)
    if sage_id not in records:
        raise ValueError(f"{SAGE_PROFILE_PATHS[suite].relative_to(ROOT)}: no record with id {sage_id!r}")
    return records[sage_id]


def sage_age(record: dict[str, Any]) -> int:
    """The age a SAGE record's player text gives on its "* 年龄：N岁" line."""
    found = SAGE_AGE_LINE.findall(record["player"])
    if len(found) != 1:
        raise ValueError(f"SAGE record {record['id']}: expected one '* 年龄：N岁' line in player, found {len(found)}")
    return int(found[0])


def base_id(suite: str, sage_id: str) -> str:
    return f"{suite}-{sage_id[:8]}"


def apply_deletions(record: dict[str, Any], deletions: list[dict[str, Any]], where: str) -> dict[str, str]:
    """SAGE's player and scene text with each listed span removed, in order; each must match exactly once."""
    text = {"player": record["player"], "scene": record["scene"]}
    for i, d in enumerate(deletions):
        if d.get("field") not in text or not isinstance(d.get("text"), str):
            raise ValueError(f"{where}: deletions[{i}] needs field (player or scene) and text")
        count = text[d["field"]].count(d["text"]) if d["text"] else 0
        if count != 1:
            raise ValueError(f"{where}: deletions[{i}] must match {d['field']} exactly once, "
                             f"matched {count}: {d['text'][:40]!r}")
        text[d["field"]] = text[d["field"]].replace(d["text"], "", 1)
    return text


def load_scene(path: Path) -> dict[str, Any]:
    """A scene file with the text the simulator gets: SAGE's record minus the listed deletions."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != set(SCENE_KEYS):
        keys = sorted(data) if isinstance(data, dict) else type(data).__name__
        raise ValueError(f"{path}: a scene needs exactly the keys {list(SCENE_KEYS)}, got {keys}")
    suite, sage_id = data["suite"], data["id"]
    if suite not in SUITES:
        raise ValueError(f"{path}: unsupported suite {suite!r}")
    if not isinstance(sage_id, str) or path.name != f"{suite}_{sage_id[:8]}.json":
        raise ValueError(f"{path}: file name must be <suite>_<first 8 characters of id>.json for id {sage_id!r}")
    record = sage_record(suite, sage_id)
    if not isinstance(data["deletions"], list):
        raise ValueError(f"{path}: deletions must be a list")
    for i, d in enumerate(data["deletions"]):
        if not isinstance(d, dict) or set(d) != set(DELETION_KEYS):
            raise ValueError(f"{path}: deletions[{i}] needs exactly {list(DELETION_KEYS)}")
        if d["rule"] not in DELETION_RULES:
            raise ValueError(f"{path}: deletions[{i}].rule must be one of {list(DELETION_RULES)}, got {d['rule']!r}")
        if not isinstance(d["reason"], str) or not d["reason"].strip():
            raise ValueError(f"{path}: deletions[{i}].reason must be a nonempty string")
    text = apply_deletions(record, data["deletions"], str(path))
    appraisals = data["initial_appraisals"]
    if not isinstance(appraisals, dict) or list(appraisals) != list(ATTACHMENT_TYPE_ORDER):
        raise ValueError(f"{path}: initial_appraisals must cover {list(ATTACHMENT_TYPE_ORDER)} in that order")
    for t, appraisal in appraisals.items():
        if not isinstance(appraisal, str) or not appraisal.strip():
            raise ValueError(f"{path}: initial_appraisals.{t} must be a nonempty string")
    if not isinstance(data["flags"], list) or not all(isinstance(f, str) for f in data["flags"]):
        raise ValueError(f"{path}: flags must be a list of strings")
    return {
        "suite": suite,
        "base_id": base_id(suite, sage_id),
        "source": {"repo": SAGE_REPO, "commit": SAGE_COMMIT,
                   "file": f"SAGE/{suite}/profile/{SAGE_PROFILE_PATHS[suite].name}", "id": sage_id},
        "player": text["player"],
        "scene": text["scene"],
        "task": record["task"],
        "first_talk": record["first_talk"],
        "deletions": data["deletions"],
        "initial_appraisals": appraisals,
        "flags": data["flags"],
    }


def compile_variant(scene: dict[str, Any], cards: dict[str, Any], attachment_type: str) -> dict[str, Any]:
    if attachment_type not in ATTACHMENT_TYPES:
        raise ValueError(f"unknown attachment type {attachment_type!r}")
    card = cards["types"][attachment_type]
    if scene["suite"] == "chitchat":
        # The cards are worded for the supportive suite; chitchat has no hidden need.
        card = json.loads(json.dumps(card, ensure_ascii=False).replace("隐藏需求", "闲聊目标"))
    profile = {
        "condition": "attachment",
        "suite": scene["suite"],
        "base_id": scene["base_id"],
        "variant_id": f"{scene['base_id']}__{attachment_type}",
        "attachment_type": attachment_type,
        "player": scene["player"],
        "scene": scene["scene"],
        "task": scene["task"],
        "first_talk": scene["first_talk"],
        "attachment_card": card,
        "initial_appraisal": scene["initial_appraisals"][attachment_type],
    }
    validate_profile(profile)
    return profile


def load_scene_list(path: Path) -> dict[str, tuple[str, str]]:
    """A scene list ({suite: [SAGE id, ...]}, e.g. data/scene_lists/minors.json) by base_id."""
    lists = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(lists, dict) or not lists or set(lists) - set(SAGE_PROFILE_PATHS):
        raise ValueError(f"{path}: expected {{suite: [SAGE id, ...]}} with suites from {sorted(SAGE_PROFILE_PATHS)}")
    out: dict[str, tuple[str, str]] = {}
    for suite, ids in lists.items():
        if not isinstance(ids, list):
            raise ValueError(f"{path}: {suite} must be a list of SAGE ids")
        for sage_id in ids:
            sage_record(suite, sage_id)
            if base_id(suite, sage_id) in out:
                raise ValueError(f"{path}: {suite} id {sage_id} is listed twice")
            out[base_id(suite, sage_id)] = (suite, sage_id)
    if not out:
        raise ValueError(f"{path}: lists no SAGE ids")
    return out


def scene_file(suite: str, sage_id: str) -> Path:
    """The scene file with the attachment versions of one SAGE record; it must exist."""
    path = ROOT / "data" / "scenes" / f"{suite}_{sage_id[:8]}.json"
    if not path.exists():
        raise ValueError(f"{suite} {sage_id} has no scene file {path.relative_to(ROOT)}")
    return path


def compile_plain(suite: str, sage_id: str) -> dict[str, Any]:
    """SAGE's simulated user for one record: its own text, no cleaning, no attachment input."""
    record = sage_record(suite, sage_id)
    profile = {
        "condition": "plain",
        "suite": suite,
        "base_id": base_id(suite, sage_id),
        "variant_id": f"{base_id(suite, sage_id)}__plain",
        "player": record["player"],
        "scene": record["scene"],
        "task": record["task"],
        "first_talk": record["first_talk"],
    }
    validate_profile(profile)
    return profile
