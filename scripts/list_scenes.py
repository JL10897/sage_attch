"""Write the scene lists that configs run (data/scene_lists/).

    python3 scripts/list_scenes.py

adult.json: every scene with attachment versions, i.e. the SAGE record behind each
data/scenes/*.json (all adults). minors.json: every SAGE record whose player text gives an
age under 18; the attachment cards describe adults, so these run only in plain mode.
baseline.json (our own 10-scene baseline) is chosen by hand and not written here. Rerun after
scenes change; a test checks both files against what this script computes.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sage_attach.scenes import SAGE_PROFILE_PATHS, load_sage_profiles, load_scene, sage_age  # noqa: E402

LISTS_DIR = ROOT / "data" / "scene_lists"
ADULT_PATH = LISTS_DIR / "adult.json"
MINORS_PATH = LISTS_DIR / "minors.json"


def adult() -> dict[str, list[str]]:
    scenes = [load_scene(p) for p in sorted((ROOT / "data" / "scenes").glob("*.json"))]
    return {suite: [s["source"]["id"] for s in scenes if s["suite"] == suite] for suite in SAGE_PROFILE_PATHS}


def minors() -> dict[str, list[str]]:
    return {suite: [i for i, r in load_sage_profiles(suite).items() if sage_age(r) < 18] for suite in SAGE_PROFILE_PATHS}


def render(ids: dict[str, list[str]]) -> str:
    return json.dumps(ids, ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    for path, ids in ((ADULT_PATH, adult()), (MINORS_PATH, minors())):
        path.write_text(render(ids), encoding="utf-8")
        print(path.relative_to(ROOT), {suite: len(v) for suite, v in ids.items()})
