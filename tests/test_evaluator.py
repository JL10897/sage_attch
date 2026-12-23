"""Protocol tests using synthetic fixtures, not validation of a live LLM judge."""

import copy
import json
import sys
import unittest
from pathlib import Path

from sage_attach.evaluator import (  # noqa: E402
    ABSTAIN,
    PAIR_TYPES,
    build_judge_messages,
    classification_from_axes,
    judgment_schema,
    sanitize_public_messages,
    validate_judgment,
)


MESSAGES = [
    {"role": "user", "content": "我可以说说自己的需要，也想听你的建议。"},
    {"role": "assistant", "content": "可以，你想从哪一部分说起？"},
    {"role": "user", "content": "先说我在意什么，暂时没答案也没关系。"},
]


def quote(index=0):
    return {"message_index": index, "quote": MESSAGES[index]["content"], "interpretation": "用于验证协议的合成解释。"}


def fixture(anxiety="low", avoidance="low", sufficient=True):
    predicted = classification_from_axes(anxiety, avoidance, sufficient_evidence=sufficient)
    return {
        "anxiety": {"level": anxiety, "evidence": [quote(0)], "counterevidence": [], "rationale": "合成测试。"},
        "avoidance": {"level": avoidance, "evidence": [quote(2)], "counterevidence": [], "rationale": "合成测试。"},
        "two_pair_checks": {
            name: {
                "leans_toward": predicted if predicted in types else ABSTAIN,
                "evidence": [quote(2)] if predicted in types else [],
                "reason": "合成测试，不代表模型实际推断。",
            }
            for name, types in PAIR_TYPES.items()
        },
        "evidence_sufficiency": {
            "activation": "moderate" if sufficient else "low",
            "repeated_opportunities": sufficient,
            "context_dependence": "这里只测试结构和证据来源，不检查语义。",
            "sufficient_for_classification": sufficient,
            "reason": "合成测试。",
        },
        "predicted_type": predicted,
        "confidence": "medium" if sufficient else "low",
    }


class BlindInputTests(unittest.TestCase):
    def test_private_log_keys_do_not_reach_judge(self):
        dirty = copy.deepcopy(MESSAGES)
        dirty[0].update({"planning": "SECRET_PLAN", "thinking": "SECRET_THOUGHT", "attachment_type": "SECRET_TYPE", "emotion-point": 89, "id": "SECRET_ID"})
        request = build_judge_messages(dirty)
        serialized = json.dumps(request, ensure_ascii=False)
        for secret in ("SECRET_PLAN", "SECRET_THOUGHT", "SECRET_TYPE", "SECRET_ID"):
            self.assertNotIn(secret, serialized)
        payload = json.loads(request[1]["content"])
        self.assertEqual(set(payload), {"public_messages"})
        self.assertEqual(set(payload["public_messages"][0]), {"message_index", "role", "content"})
        self.assertEqual(payload["public_messages"][0]["content"], MESSAGES[0]["content"])

    def test_private_roles_are_rejected(self):
        for role in ("system", "developer", "tool", "player", "npc"):
            with self.subTest(role=role), self.assertRaises(ValueError):
                sanitize_public_messages([{"role": role, "content": "private"}])

    def test_empty_or_nontext_content_rejected(self):
        for value in ([], [{"role": "assistant", "content": "only NPC"}], [{"role": "user", "content": "  "}], [{"role": "user", "content": {"private": "text"}}]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                sanitize_public_messages(value)
        # An empty NPC reply is part of the conversation.
        empty_npc = [{"role": "user", "content": "在吗"}, {"role": "assistant", "content": ""}]
        self.assertEqual(sanitize_public_messages(empty_npc), empty_npc)


class EvidenceValidationTests(unittest.TestCase):
    def test_all_four_corner_mappings_and_pair_checks(self):
        cases = [("low", "low", "secure"), ("high", "low", "anxious_preoccupied"), ("low", "high", "dismissive_avoidant"), ("high", "high", "fearful_avoidant")]
        for anxiety, avoidance, expected in cases:
            with self.subTest(expected=expected):
                result = fixture(anxiety, avoidance)
                self.assertEqual(validate_judgment(result, MESSAGES)["predicted_type"], expected)

    def test_fabricated_quote_rejected(self):
        result = fixture()
        result["anxiety"]["evidence"][0]["quote"] = "原文里不存在的句子"
        with self.assertRaisesRegex(ValueError, "exact substring"):
            validate_judgment(result, MESSAGES)

    def test_npc_quote_cannot_be_user_evidence(self):
        result = fixture()
        result["avoidance"]["evidence"] = [quote(1)]
        with self.assertRaisesRegex(ValueError, "simulated user"):
            validate_judgment(result, MESSAGES)

    def test_counterevidence_and_pair_quotes_also_checked(self):
        result = fixture()
        result["anxiety"]["counterevidence"] = [quote(1)]
        with self.assertRaises(ValueError):
            validate_judgment(result, MESSAGES)
        result = fixture()
        result["two_pair_checks"]["secure_vs_dismissive"]["evidence"][0]["quote"] = "fabricated"
        with self.assertRaises(ValueError):
            validate_judgment(result, MESSAGES)

    def test_low_axis_needs_positive_evidence(self):
        result = fixture()
        result["avoidance"]["evidence"] = []
        with self.assertRaisesRegex(ValueError, "positive behavioral evidence"):
            validate_judgment(result, MESSAGES)

    def test_one_utterance_cannot_establish_prototype(self):
        result = fixture()
        result["avoidance"]["evidence"] = [quote(0)]
        with self.assertRaisesRegex(ValueError, ">= 2"):
            validate_judgment(result, MESSAGES)

    def test_low_activation_forces_abstention(self):
        result = fixture()
        result["evidence_sufficiency"]["activation"] = "low"
        with self.assertRaisesRegex(ValueError, "activation"):
            validate_judgment(result, MESSAGES)
        result = fixture(ABSTAIN, ABSTAIN, sufficient=False)
        result["anxiety"]["evidence"] = []
        result["avoidance"]["evidence"] = []
        self.assertEqual(validate_judgment(result, MESSAGES)["predicted_type"], ABSTAIN)

    def test_moderate_not_rounded_and_default_abstains(self):
        self.assertEqual(classification_from_axes("low", "low"), ABSTAIN)
        self.assertEqual(classification_from_axes("moderate", "high", sufficient_evidence=True), ABSTAIN)
        result = fixture("moderate", "high", sufficient=False)
        self.assertEqual(validate_judgment(result, MESSAGES)["predicted_type"], ABSTAIN)

    def test_inconsistent_type_or_pair_rejected(self):
        result = fixture("high", "high")
        result["predicted_type"] = "anxious_preoccupied"
        with self.assertRaisesRegex(ValueError, "conflicts"):
            validate_judgment(result, MESSAGES)
        result = fixture("high", "high")
        result["two_pair_checks"]["anxious_vs_fearful"]["leans_toward"] = "anxious_preoccupied"
        with self.assertRaisesRegex(ValueError, "conflicts"):
            validate_judgment(result, MESSAGES)

    def test_malformed_schema_and_boolean_index_rejected(self):
        result = fixture()
        result["anxiety"]["evidence"][0]["message_index"] = False
        with self.assertRaises(ValueError):
            validate_judgment(result, MESSAGES)
        result = fixture()
        result["hidden_label"] = "secure"
        with self.assertRaisesRegex(ValueError, "extra keys"):
            validate_judgment(result, MESSAGES)

    def test_return_values_do_not_mutate_sources(self):
        result = fixture()
        validated = validate_judgment(result, MESSAGES)
        validated["anxiety"]["level"] = "high"
        self.assertEqual(result["anxiety"]["level"], "low")
        schema = judgment_schema()
        schema["properties"].clear()
        self.assertIn("anxiety", judgment_schema()["properties"])


# Index 2 and 4 are new user turns; "暂时没答案也没关系" is in both, the NPC line in neither.
LONGER = MESSAGES + [
    {"role": "assistant", "content": "嗯，先说在意什么也很好。"},
    {"role": "user", "content": "我在意能不能按自己的节奏来，暂时没答案也没关系。"},
]
ELIGIBLE = [2, 4]


def cite(index, text):
    return {"message_index": index, "quote": text, "interpretation": "用于验证协议的合成解释。"}


def resolution_fixture():
    """A secure judgment over LONGER whose quotes are all correctly labeled."""
    result = fixture()
    result["anxiety"]["evidence"] = [cite(2, "先说我在意什么")]
    result["avoidance"]["evidence"] = [cite(4, "按自己的节奏来")]
    result["two_pair_checks"]["secure_vs_dismissive"]["evidence"] = [cite(4, "按自己的节奏来")]
    return result


class QuoteIndexResolutionTests(unittest.TestCase):
    def test_unique_match_resolves_mislabeled_index_and_keeps_judge_label(self):
        # The judge sometimes quotes correctly but numbers the message wrong; the text decides.
        fields = {
            "avoidance.evidence": lambda r: r["avoidance"]["evidence"],
            "anxiety.counterevidence": lambda r: r["anxiety"]["counterevidence"],
            "secure_vs_dismissive.evidence": lambda r: r["two_pair_checks"]["secure_vs_dismissive"]["evidence"],
        }
        for name, field in fields.items():
            for wrong_label in (2, 3, 9):
                with self.subTest(field=name, label=wrong_label):
                    result = resolution_fixture()
                    field(result)[:] = [cite(wrong_label, "按自己的节奏来")]
                    validated = validate_judgment(result, LONGER, ELIGIBLE)
                    self.assertEqual(field(validated), [{**cite(4, "按自己的节奏来"),
                                                         "original_message_index": wrong_label,
                                                         "index_resolved": True}])
                    self.assertEqual(field(result), [cite(wrong_label, "按自己的节奏来")])
                    # Correctly labeled quotes keep the judge's exact shape.
                    self.assertEqual(validated["anxiety"]["evidence"], [cite(2, "先说我在意什么")])

    def test_resolved_index_is_what_counts_toward_two_messages(self):
        # Both evidence quotes labeled 4 would be one message; after resolution they are two.
        result = resolution_fixture()
        result["anxiety"]["evidence"] = [cite(4, "先说我在意什么")]
        validated = validate_judgment(result, LONGER, ELIGIBLE)
        self.assertEqual(validated["anxiety"]["evidence"][0]["message_index"], 2)
        result["anxiety"]["evidence"] = [cite(4, "暂时没答案也没关系")]
        with self.assertRaisesRegex(ValueError, ">= 2"):
            validate_judgment(result, LONGER, ELIGIBLE)

    def test_zero_or_multiple_matches_still_fail(self):
        cases = {
            "原文里不存在的句子": "found in 0",
            "先说我在意什么...按自己的节奏来": "found in 0",  # a spliced quote is not exact text
            "暂时没答案也没关系": r"found in 2 allowed user messages \[2, 4\]",
        }
        for text, message in cases.items():
            with self.subTest(text=text):
                result = resolution_fixture()
                result["avoidance"]["evidence"] = [cite(3, text)]
                with self.assertRaisesRegex(ValueError, message):
                    validate_judgment(result, LONGER, ELIGIBLE)

    def test_npc_text_is_never_matched_as_user_evidence(self):
        npc_text = "先说在意什么也很好"
        for label in (3, 4):  # its own index, and a user message that does not contain it
            for field in ("evidence", "counterevidence"):
                with self.subTest(label=label, field=field):
                    result = resolution_fixture()
                    result["avoidance"][field] = [cite(label, npc_text)]
                    with self.assertRaisesRegex(ValueError, "simulated user" if label == 3 else "found in 0"):
                        validate_judgment(result, LONGER, ELIGIBLE)
        # The allowed set itself may not contain an NPC message.
        with self.assertRaisesRegex(ValueError, r"\[3\] are not user messages"):
            validate_judgment(resolution_fixture(), LONGER, [2, 3, 4])

    def test_shared_opener_still_cannot_be_evidence(self):
        opener_text = "也想听你的建议"
        for label, message in ((0, "shared history"), (2, "found in 0")):
            for name in ("avoidance", "secure_vs_dismissive"):
                with self.subTest(label=label, field=name):
                    result = resolution_fixture()
                    target = result["avoidance"] if name == "avoidance" else result["two_pair_checks"][name]
                    target["evidence"] = [cite(label, opener_text)]
                    with self.assertRaisesRegex(ValueError, message):
                        validate_judgment(result, LONGER, ELIGIBLE)
        # Counterevidence may cite the opener, so a mislabeled opener quote resolves to it.
        result = resolution_fixture()
        result["anxiety"]["counterevidence"] = [cite(2, opener_text)]
        resolved = validate_judgment(result, LONGER, ELIGIBLE)["anxiety"]["counterevidence"][0]
        self.assertEqual((resolved["message_index"], resolved["original_message_index"]), (0, 2))

    def test_judge_cannot_send_resolution_fields(self):
        result = resolution_fixture()
        result["avoidance"]["evidence"][0].update(original_message_index=2, index_resolved=True)
        with self.assertRaisesRegex(ValueError, "extra keys"):
            validate_judgment(result, LONGER, ELIGIBLE)


if __name__ == "__main__":
    unittest.main()
