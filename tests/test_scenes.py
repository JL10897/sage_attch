"""A scene is one SAGE record minus listed deletions (D14); its four variants differ only in attachment inputs."""

import copy
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from sage_attach import scenes
from sage_attach.scenes import SAGE_PROFILE_PATHS, compile_variant, file_sha256, load_cards, load_sage_profiles, load_scene
from sage_attach.simulator import ATTACHMENT_TYPES, build_planning_messages, build_reply_messages, parse_planning

SCENES = sorted((Path(__file__).resolve().parents[1] / "data" / "scenes").glob("*.json"))
# SAGE/<suite>/profile/simulator_profile_withfirsttalk.jsonl at 989eb4c (docs/SOURCES.md).
SAGE_SHA256 = {"challenging": "99a2ed2ce2da3702a12c4abb4ccac85703bd1ad2a984012bf81b292458c3ee8b",
               "chitchat": "1d63d99e684933707414d679b1663373ae5cb5b106b23d583cc2a5480cba7e6c"}
SHARED = ("suite", "base_id", "player", "scene", "task", "first_talk")


class SageDataTest(unittest.TestCase):
    def test_profile_files_are_sage_byte_for_byte(self):
        for suite, path in SAGE_PROFILE_PATHS.items():
            self.assertEqual(file_sha256(path), SAGE_SHA256[suite], suite)
            self.assertEqual(len(load_sage_profiles(suite)), 100, suite)


class SceneFileTest(unittest.TestCase):
    def test_every_scene_is_its_sage_record_minus_the_listed_deletions(self):
        for path in SCENES:
            scene = load_scene(path)  # rebuilds player and scene from the SAGE record minus the deletions
            record = scenes.sage_record(scene["suite"], scene["source"]["id"])
            self.assertEqual((scene["task"], scene["first_talk"]), (record["task"], record["first_talk"]))
            self.assertEqual(sum(len(d["text"]) for d in scene["deletions"]),
                             len(record["player"]) + len(record["scene"]) - len(scene["player"]) - len(scene["scene"]))

    def test_a_scene_file_that_breaks_the_format_is_refused(self):
        original = json.loads(SCENES[0].read_text(encoding="utf-8"))
        cases = {
            "exactly once": lambda o: o["deletions"][0].update(text=o["deletions"][0]["text"] + "不存在的字"),
            "rule must be one of": lambda o: o["deletions"][0].update(rule="R6"),
            "reason must be": lambda o: o["deletions"][0].update(reason=" "),
            "exactly the keys": lambda o: o.update(judge_context="共同事实"),
            "in that order": lambda o: o.update(initial_appraisals=dict(reversed(o["initial_appraisals"].items()))),
            "flags must be": lambda o: o.update(flags="none"),
        }
        for message, breaks in cases.items():
            bad = copy.deepcopy(original)
            breaks(bad)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / SCENES[0].name
                path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, message):
                    load_scene(path)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "renamed.json"
            path.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "file name"):
                load_scene(path)


def _script(name):
    spec = importlib.util.spec_from_file_location(name, SCENES[0].parents[2] / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SceneListTest(unittest.TestCase):
    def test_scene_lists_are_what_the_script_computes_and_the_baseline_is_adult(self):
        lists = _script("list_scenes")
        minors = lists.minors()
        self.assertEqual({suite: len(ids) for suite, ids in minors.items()}, {"challenging": 10, "chitchat": 36})
        for suite, ids in minors.items():
            self.assertTrue(all(scenes.sage_age(scenes.sage_record(suite, i)) < 18 for i in ids))
        self.assertEqual(lists.MINORS_PATH.read_text(encoding="utf-8"), lists.render(minors))
        # Rerun scripts/list_scenes.py after adding or replacing scenes.
        self.assertEqual(lists.ADULT_PATH.read_text(encoding="utf-8"), lists.render(lists.adult()))
        adult = scenes.load_scene_list(lists.ADULT_PATH)
        self.assertLessEqual(set(scenes.load_scene_list(lists.LISTS_DIR / "baseline.json")), set(adult))
        # The team default runs every adult SAGE scene: each has a scene file.
        self.assertEqual({suite: len(ids) for suite, ids in lists.adult().items()}, {"challenging": 90, "chitchat": 64})
        self.assertEqual(len(adult), 154)
        self.assertEqual({suite: sorted(ids) for suite, ids in lists.adult().items()},
                         {suite: sorted(i for i, r in load_sage_profiles(suite).items() if scenes.sage_age(r) >= 18)
                          for suite in SAGE_PROFILE_PATHS})


class SceneVariantTest(unittest.TestCase):
    def test_variants_share_sage_text_and_differ_only_in_attachment_inputs(self):
        cards = load_cards()
        for path in SCENES:
            scene = load_scene(path)
            variants = [compile_variant(scene, cards, t) for t in ATTACHMENT_TYPES]
            for key in SHARED:
                self.assertEqual(len({json.dumps(v[key], ensure_ascii=False) for v in variants}), 1, (path.name, key))
            self.assertEqual(len({v["variant_id"] for v in variants}), 4)
            self.assertEqual(len({v["initial_appraisal"] for v in variants}), 4)

    def test_chitchat_prompts_carry_no_hidden_need(self):
        cards = load_cards()
        history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
        appraisal = parse_planning("Content:\nc\nTargetCompletion:\nt\nActivity:\na\nAnalyse:\nb\nChange:\n0", 40)
        for path in SCENES:
            scene = load_scene(path)
            if scene["suite"] != "chitchat":
                continue
            for t in ATTACHMENT_TYPES:
                profile = compile_variant(scene, cards, t)
                for (message,) in (build_planning_messages(profile, history),
                                   build_reply_messages(profile, history, appraisal)):
                    self.assertNotIn("隐藏需求", message["content"], (path.name, t))


if __name__ == "__main__":
    unittest.main()
