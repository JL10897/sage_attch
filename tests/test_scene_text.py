"""Scene text that reaches the simulator must not name an attachment type.

A label in shared facts would leak the condition into every variant.
initial_appraisals may describe a type's reading of the facts, but never by its label.
"""

import unittest
from pathlib import Path

from sage_attach.scenes import load_cards, load_scene
from sage_attach.simulator import ATTACHMENT_TYPES

SCENES = sorted((Path(__file__).resolve().parents[1] / "data" / "scenes").glob("*.json"))


class SceneTextLabelTest(unittest.TestCase):
    def test_no_type_label_or_attachment_word_in_scene_text(self):
        cards = load_cards()
        banned = [*ATTACHMENT_TYPES, *(cards["types"][t]["name_zh"] for t in ATTACHMENT_TYPES), "依恋", "attachment"]
        for path in SCENES:
            scene = load_scene(path)
            texts = {key: scene[key] for key in ("player", "scene", "task", "first_talk")}
            texts.update({f"initial_appraisals.{t}": v for t, v in scene["initial_appraisals"].items()})
            for field, text in texts.items():
                for word in banned:
                    self.assertNotIn(word, text, (path.name, field, word))


if __name__ == "__main__":
    unittest.main()
