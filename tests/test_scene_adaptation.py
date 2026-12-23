"""The adapt-sage-scene skill's automatic checks: what fails may not be merged into data/scenes/."""

import copy
import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCENES = sorted((ROOT / "data" / "scenes").glob("*.json"))
spec = importlib.util.spec_from_file_location("check_scene_adaptation", ROOT / "scripts" / "check_scene_adaptation.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def problems(obj) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "output.json"
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return [p for _, found in check.check_file(path) for p in found]


class SceneAdaptationCheckTest(unittest.TestCase):
    def test_every_scene_in_data_scenes_passes(self):
        for path in SCENES:
            self.assertEqual([p for _, found in check.check_file(path) for p in found], [], path.name)

    def test_a_skill_output_passes_and_each_broken_rule_fails(self):
        good = json.loads(SCENES[0].read_text(encoding="utf-8"))  # a scene file is a skill output object
        self.assertEqual(problems(good), [])
        self.assertEqual(problems([good, good]), [])
        minor = json.loads((ROOT / "data" / "scene_lists" / "minors.json").read_text(encoding="utf-8"))["challenging"][0]
        cases = {
            r"occurs 0 times": lambda o: o["deletions"][0].update(text=o["deletions"][0]["text"] + "不存在"),
            r"occurs ([2-9]|\d\d+) times": lambda o: o["deletions"].insert(
                0, {"field": "player", "text": "的", "rule": "R1", "reason": "r"}),
            "says '依恋'": lambda o: o["initial_appraisals"].update(secure=o["initial_appraisals"]["secure"] + "依恋"),
            "says '回避型'": lambda o: o["initial_appraisals"].update(secure=o["initial_appraisals"]["secure"] + "回避型"),
            "must have exactly": lambda o: o["initial_appraisals"].pop("fearful_avoidant"),
            "has 2 Chinese characters": lambda o: o["initial_appraisals"].update(secure="还好。"),
            "has 91 Chinese characters": lambda o: o["initial_appraisals"].update(secure="好" * 91),
            "needs a rule": lambda o: o["deletions"][0].update(rule="R6"),
            "minor's": lambda o: o.update(id=minor, deletions=[]),
            "exactly the keys": lambda o: o.pop("flags"),
        }
        for pattern, breaks in cases.items():
            bad = copy.deepcopy(good)
            breaks(bad)
            self.assertTrue(any(re.search(pattern, p) for p in problems(bad)), (pattern, problems(bad)))


if __name__ == "__main__":
    unittest.main()
