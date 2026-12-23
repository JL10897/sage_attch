"""The simulator is SAGE's simulated user plus the attachment layer (D14).

plain prompts are SAGE's templates filled exactly as SAGE fills them; attachment
prompts change SAGE's text only through ATTACHMENT_EDITS. Outputs are parsed by
SAGE's rules plus explicit checks; a failed call is resent at most
MAX_CALL_RETRIES times and a step that still fails changes nothing. Episodes end
by SAGE's ending rule (D11).
"""

import copy
import hashlib
import json
import re
import unittest

from sage_attach import sage_prompts
from sage_attach.openrouter import OpenRouterError
from sage_attach.scenes import ROOT, compile_plain, compile_variant, load_cards, load_scene
from sage_attach.simulator import (
    ATTACHMENT_EDITS, MAX_CALL_RETRIES, TEMPLATES, AttachmentSimulator, SimulatorFormatError, build_planning_messages,
    build_reply_messages, parse_planning, parse_reply, sanitize_history,
)

SCENE_PATHS = {suite: ROOT / "data" / "scenes" / name
               for suite, name in (("challenging", "challenging_3f2d419c.json"), ("chitchat", "chitchat_a553525a.json"))}
SCENES = {suite: load_scene(path) for suite, path in SCENE_PATHS.items()}
CARDS = load_cards()
PROFILE = compile_variant(SCENES["challenging"], CARDS, "anxious_preoccupied")
HISTORY = [{"role": "user", "content": PROFILE["first_talk"]}, {"role": "assistant", "content": "怎么了？"}]


def planning(change=4, analyse="愿意继续解释。"):
    return (f"Content:\n询问发生过什么。\nTargetCompletion:\n有助于理解事件。\nActivity:\n仍有不确定感。\n"
            f"Analyse:\n{analyse}\nChange:\n{change}")


def reply(text="我昨晚发了消息，还没收到回复。"):
    return f"Thinking:\n先说事实。\nOrigin:\n昨晚发了消息。\nChange:\n更口语一些。\nResponse:\n{text}"


class QueueCaller:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, messages):
        self.calls.append(copy.deepcopy(messages))
        output = self.outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        return output


def simulator(outputs, profile=PROFILE, emotion_point=40):
    caller = QueueCaller(outputs)
    sim = AttachmentSimulator(profile, caller, emotion_point=emotion_point, retry_delay_s=0)
    sim.start()
    return sim, caller


# SAGE's own code (challenging/simulator_response.py at 989eb4c), kept here as the reference.
def sage_planning_prompt(template, target, player, scene, emo_point, history):
    prompt = (template.replace("{{emotion}}", str(emo_point)).replace("{{simulator_role}}", player)
              .replace("{{simulator_scene}}", scene).replace("{{target}}", target))
    mapping = {"user": "你", "assistant": "NPC"}
    history_str = json.dumps([{"role": mapping[m["role"]], "content": m["content"]} for m in history],
                             ensure_ascii=False, indent=2)
    return prompt.replace("{{dialog_history}}", history_str)


def sage_reply_prompt(template, target, player, scene, emo_state, planning_out, history):
    prompt = template.replace("{{planning}}", "对NPC回复的客观分析：\n" + planning_out['TargetCompletion']
                              + "\n对NPC回复的主观分析：\n" + planning_out["activity"] + planning_out["analyse"])
    prompt = (prompt.replace("{{target}}", target).replace("{{emotion}}", emo_state)
              .replace("{{player_type}}", player).replace("{{player_topic}}", scene))
    mapping = {"user": "你", "assistant": "NPC"}
    history_str = json.dumps([{"role": mapping[m["role"]], "content": m["content"]} for m in history[:-2]],
                             ensure_ascii=False, indent=2)
    new_his_str = json.dumps([{"role": mapping[m["role"]], "content": m["content"]} for m in history[-2:]],
                             ensure_ascii=False, indent=2)
    return prompt.replace("{{dialog_history}}", history_str).replace("{{new_history}}", new_his_str)


def sage_parse_planning(reply_text):
    planning = {}
    reply_text = reply_text.replace("：", ":").replace("*", "")
    planning["activity"] = reply_text.split("Activity:")[-1].split("Analyse:\n")[0].strip("\n").strip("[").strip("]")
    planning["TargetCompletion"] = reply_text.split("TargetCompletion:")[-1].split("Activity:\n")[0].strip("\n").strip("[").strip("]")
    planning["content"] = reply_text.split("Content:")[-1].split("TargetCompletion:\n")[0].strip("\n").strip("[").strip("]")
    planning["analyse"] = reply_text.split("Analyse:")[-1].split("Change:\n")[0].strip("\n").strip("[").strip("]")
    planning["change"] = reply_text.split("Change:")[-1].strip("\n").strip("[").strip("]")
    planning["change"] = int(re.findall(r'[+-]?\d+', planning["change"])[0])
    planning["change"] = max(-10, min(10, planning["change"]))
    return planning


def sage_parse_reply(reply_text):
    thinking = reply_text.split("Response:")[0].split("Thinking:\n")[-1].strip("\n").strip("[").strip("]")
    response = reply_text.split("Response:")[-1].strip("\n").strip("[").strip("]").strip("“").strip("”")
    return thinking, response


class UpstreamCopyTests(unittest.TestCase):
    def test_copied_templates_are_unchanged(self):
        texts = {"target_prompt.challenging": sage_prompts.TARGET_PROMPT["challenging"],
                 "target_prompt.chitchat": sage_prompts.TARGET_PROMPT["chitchat"],
                 "planning_template": sage_prompts.PLANNING_TEMPLATE, "reply_template": sage_prompts.REPLY_TEMPLATE}
        self.assertEqual({k: hashlib.sha256(v.encode("utf-8")).hexdigest() for k, v in texts.items()},
                         sage_prompts.SHA256)


class PlainPromptTests(unittest.TestCase):
    """The plain condition is SAGE's simulated user: the whole prompt equals SAGE's, character for character."""

    def test_plain_prompts_equal_sage_filled_with_the_same_inputs(self):
        history = HISTORY + [{"role": "user", "content": "就是心里有点乱。"}, {"role": "assistant", "content": "慢慢说。"}]
        appraisal = parse_planning(planning(), 40)
        sage_out = sage_parse_planning(planning())
        for suite, scene in SCENES.items():
            profile = compile_plain(suite, scene["source"]["id"])
            target = sage_prompts.TARGET_PROMPT[suite]
            (planning_msg,) = build_planning_messages(profile, history, 40)
            self.assertEqual(planning_msg, {"role": "user", "content": sage_planning_prompt(
                sage_prompts.PLANNING_TEMPLATE, target, profile["player"], profile["scene"], 40, history)})
            (reply_msg,) = build_reply_messages(profile, history, appraisal)
            self.assertEqual(reply_msg, {"role": "user", "content": sage_reply_prompt(
                sage_prompts.REPLY_TEMPLATE, target, profile["player"], profile["scene"], appraisal["EmotionState"],
                sage_out, history)})

    def test_plain_input_carries_no_attachment_material(self):
        profile = compile_plain("challenging", SCENES["challenging"]["source"]["id"])
        appraisal = parse_planning(planning(), 40)
        text = (build_planning_messages(profile, HISTORY)[0]["content"]
                + build_reply_messages(profile, HISTORY, appraisal)[0]["content"])
        for t, card in CARDS["types"].items():
            for word in (t, card["name_zh"], card["summary"], SCENES["challenging"]["initial_appraisals"][t]):
                self.assertNotIn(word, text)
        self.assertNotIn("依恋", text)
        with self.assertRaisesRegex(ValueError, "no attachment inputs"):
            AttachmentSimulator(dict(profile, initial_appraisal="x"), QueueCaller([]))


class AttachmentPromptTests(unittest.TestCase):
    def test_attachment_edits_are_the_only_changes_to_sage_text(self):
        # Undoing the declared edits gives SAGE's text back exactly: both templates and both target_prompts.
        touched = {"planning": 6, "reply": 3, "target_prompt.challenging": 0, "target_prompt.chitchat": 0}
        upstreams = {"planning": sage_prompts.PLANNING_TEMPLATE, "reply": sage_prompts.REPLY_TEMPLATE,
                     **{f"target_prompt.{suite}": text for suite, text in sage_prompts.TARGET_PROMPT.items()}}
        self.assertEqual(set(ATTACHMENT_EDITS), set(upstreams))
        for stage, upstream in upstreams.items():
            text = TEMPLATES[(stage, "attachment")]
            for old, new in reversed(ATTACHMENT_EDITS[stage]):
                self.assertEqual(text.count(new), 1, (stage, new[:40]))
                text = text.replace(new, old)
            self.assertEqual(text, upstream, stage)
            ours = TEMPLATES[(stage, "attachment")].splitlines()
            self.assertEqual(len([line for line in upstream.splitlines() if line not in ours]), touched[stage], stage)

    def test_card_and_initial_appraisal_reach_both_stages_without_the_type_id(self):
        appraisal = parse_planning(planning(), 40)
        for scene in SCENES.values():
            for t in CARDS["types"]:
                profile = compile_variant(scene, CARDS, t)
                for (message,) in (build_planning_messages(profile, HISTORY),
                                   build_reply_messages(profile, HISTORY, appraisal)):
                    self.assertEqual(message["role"], "user")
                    self.assertIn("#依恋设定\n", message["content"])
                    self.assertIn(profile["attachment_card"]["summary"], message["content"])
                    self.assertIn("本场景初始解释：" + scene["initial_appraisals"][t], message["content"])
                    self.assertIn(CARDS["types"][t]["name_zh"], message["content"])
                    for type_id in CARDS["types"]:
                        self.assertNotIn(type_id, message["content"])

    def test_challenging_goal_is_sage_target_prompt_and_depth_follows_the_card(self):
        appraisal = parse_planning(planning(), 40)
        for (message,) in (build_planning_messages(PROFILE, HISTORY), build_reply_messages(PROFILE, HISTORY, appraisal)):
            self.assertIn("*" + sage_prompts.TARGET_PROMPT["challenging"] + "\n*倾诉的深浅和节奏按依恋设定决定。\n",
                          message["content"])
            for dropped in ("不要求人人深入倾诉", "接受帮助不要求大量披露", "被动型", "共同行为约束"):
                self.assertNotIn(dropped, message["content"])

    def test_prompts_allow_ending_only_at_emotion_s_or_f(self):
        # Every instruction line about ending, pausing or saying goodbye, in both suites and both stages.
        allowed = {
            "emotion非常低时，人物会直接结束对话",
            "对话何时结束由实验程序决定，不由人物选择；依恋设定提到“结束交流”“暂停交流”或“暂缓交流”时，不作为本轮的反应。",
            "Emotion-S: 你的emotion已经达到了最高，你可以感谢NPC并用“再见”或“拜拜”告别，直接结束对话。",
            "Emotion-F：你的情绪已到达最负面，不想继续对话。此时你要用“再见”或“拜拜”告别，直接结束对话。",
            "Emotion-A、Emotion-B、Emotion-C：你不应该主动结束对话，不说“再见”“拜拜”等告别的话。",
            "依恋设定提到“结束交流”“暂停交流”或“暂缓交流”时，只在Emotion-S或Emotion-F适用。",
            "*你不应该主动提出隐藏目标，也不应该主动结束对话。",
        }
        appraisal = parse_planning(planning(), 40)
        for suite, scene in SCENES.items():
            profile = compile_variant(scene, CARDS, "dismissive_avoidant")
            for (message,) in (build_planning_messages(profile, HISTORY),
                               build_reply_messages(profile, HISTORY, appraisal)):
                instructions = message["content"].split("#人物画像")[0]
                lines = [line for line in instructions.splitlines()
                         if any(word in line for word in ("结束", "暂停", "暂缓", "离开", "告别", "再见", "拜拜"))]
                self.assertTrue(lines)
                self.assertLessEqual(set(lines), allowed, suite)
                self.assertIn("结束交流", message["content"])  # the unchanged card still says it


class ParseTests(unittest.TestCase):
    def test_planning_values_match_sage_on_sage_style_output(self):
        samples = [
            planning(),
            "**Content**：\n[询问]\n**TargetCompletion**：\n[部分]\nActivity：\n[想说]\nAnalyse：\n[还行]\nChange：\n+5（略升）",
            "Content:\n问\nTargetCompletion:\n部分\nActivity:\n想说\nAnalyse:\n本来想 Change: 一下\nChange:\n-3",
            planning(change=27),
        ]
        for text in samples:
            ours, sage = parse_planning(text, 40), sage_parse_planning(text)
            self.assertEqual((ours["Content"], ours["TargetCompletion"], ours["Activity"], ours["Analyse"], ours["Change"]),
                             (sage["content"], sage["TargetCompletion"], sage["activity"], sage["analyse"], sage["change"]))
        self.assertEqual(parse_planning(samples[1], 40)["Change"], 5)
        self.assertEqual(parse_planning(samples[2], 40)["Change"], -3)
        self.assertEqual(parse_planning(planning(change=-55), 9)["EmotionPoint"], -1)
        self.assertEqual(parse_planning(planning(change=55), 96)["EmotionPoint"], 100)

    def test_reply_response_matches_sage_and_thinking_stays_private(self):
        text = reply("“[嗯，我想想]”\n")
        self.assertEqual(sage_parse_reply(text), tuple(parse_reply(text)[k] for k in ("Thinking", "Response")))

    def test_missing_labels_empty_sections_and_no_integer_are_format_errors(self):
        for bad in (planning().replace("Activity:", "Activity "), planning().replace("仍有不确定感。", " "),
                    planning(change="略升")):
            with self.assertRaises(SimulatorFormatError):
                parse_planning(bad, 40)
        for bad in (reply().replace("Response:", "Response "), reply("“”"), "我昨晚发了消息。"):
            with self.assertRaises(SimulatorFormatError):
                parse_reply(bad)


class RetryTests(unittest.TestCase):
    def test_a_bad_planning_is_resent_with_the_same_prompt(self):
        sim, caller = simulator([planning().replace("Change:", "Chg"), planning(3), reply()])
        sim.step("怎么了？")
        self.assertEqual(caller.calls[0], caller.calls[1])
        self.assertEqual(sim.emo_point, 43)
        self.assertEqual([(r["stage"], r["attempt"]) for r in sim.call_retries], [("planning", 1)])

    def test_a_reply_retry_keeps_the_planning_that_passed(self):
        sim, caller = simulator([planning(3), OpenRouterError("HTTP 503", retryable=True), reply()])
        sim.step("怎么了？")
        self.assertEqual(len(caller.calls), 3)
        self.assertEqual(caller.calls[1], caller.calls[2])
        self.assertEqual([r["stage"] for r in sim.call_retries], ["reply"])

    def test_exhausted_retries_fail_the_step_and_change_nothing(self):
        sim, caller = simulator([planning().replace("Analyse:", "")] * (MAX_CALL_RETRIES + 1))
        with self.assertRaises(SimulatorFormatError):
            sim.step("怎么了？")
        self.assertEqual(len(caller.calls), MAX_CALL_RETRIES + 1)
        self.assertEqual((sim.emo_point, len(sim.public_history()), sim.export_state()["private_trace"]), (40, 1, []))
        self.assertEqual(len(sim.call_retries), MAX_CALL_RETRIES)

    def test_auth_and_code_errors_are_not_resent(self):
        for error in (OpenRouterError("simulator: HTTP 401: no auth"), KeyError("bug")):
            sim, caller = simulator([error, planning(), reply()])
            with self.assertRaises(type(error)):
                sim.step("怎么了？")
            self.assertEqual((len(caller.calls), sim.call_retries), (1, []))


class StepTests(unittest.TestCase):
    def test_private_metadata_never_enters_public_transcript(self):
        sim, _ = simulator([planning(), reply()])
        user = sim.step("怎么了？")
        self.assertEqual(user, {"role": "user", "content": "我昨晚发了消息，还没收到回复。"})
        public_json = json.dumps(sim.public_history(), ensure_ascii=False)
        for private in ("先说事实", "仍有不确定感", PROFILE["initial_appraisal"]):
            self.assertNotIn(private, public_json)
        self.assertEqual(sim.export_state()["private_trace"][0]["reply_thinking"],
                         "先说事实。\nOrigin:\n昨晚发了消息。\nChange:\n更口语一些。")

    def test_an_empty_npc_reply_is_scored_and_marked(self):
        sim, caller = simulator([planning(-2), reply()])
        sim.step("  ")
        self.assertEqual(sim.emo_point, 38)
        self.assertTrue(sim.export_state()["private_trace"][0]["npc_reply_empty"])
        self.assertIn('"role": "NPC",\n    "content": "  "', caller.calls[0][0]["content"])

    def test_reply_that_uses_up_the_budget_is_recorded_without_appraisal(self):
        # SAGE's run_eval.py appraises no NPC reply after the last one in the budget.
        sim, caller = simulator([planning(3), reply()])
        sim.step("怎么了？")
        self.assertIsNone(sim.close_at_reply_budget("我们可以先列几个可能原因。"))
        state = sim.export_state()
        self.assertEqual((sim.emo_point, len(state["private_trace"]), len(caller.calls)), (43, 1, 2))
        self.assertEqual(state["public_messages"][-1], {"role": "assistant", "content": "我们可以先列几个可能原因。"})
        self.assertEqual((state["end_reason"], sim.done), ("turn_budget", True))
        with self.assertRaises(RuntimeError):
            sim.step("还在吗？")

    def test_whitelist_drops_legacy_metadata(self):
        messages = [{"role": "user", "content": "好", "planning": "secret", "thinking": "secret", "emotion-point": 40}]
        self.assertEqual(sanitize_history(messages), [{"role": "user", "content": "好"}])
        with self.assertRaises(ValueError):
            sanitize_history([{"role": "system", "content": "private prompt"}])

    def test_profiles_are_frozen_and_checked(self):
        profile = copy.deepcopy(PROFILE)
        sim = AttachmentSimulator(profile, QueueCaller([]))
        profile["attachment_card"]["anxiety"] = "low"
        self.assertEqual(sim.profile["attachment_card"]["anxiety"], "high")
        for bad in (dict(PROFILE, attachment_type="secure"),
                    {k: v for k, v in PROFILE.items() if k != "initial_appraisal"},
                    dict(PROFILE, condition="attachment_v1")):
            with self.assertRaises(ValueError):
                AttachmentSimulator(bad, QueueCaller([]))


class EndingRuleTests(unittest.TestCase):
    """D11: as in SAGE's run_eval.py, a reply saying 再见 or 拜拜 ends the episode, checked before the
    score reaching 100 or falling below 10."""

    def test_goodbye_at_a_middle_score_ends_the_episode(self):
        sim, _ = simulator([planning(4), reply("那就先这样吧，拜拜。")])
        self.assertEqual(sim.step("然后呢？")["content"], "那就先这样吧，拜拜。")
        self.assertEqual((sim.done, sim.emo_point, sim.end_reason), (True, 44, "goodbye"))
        with self.assertRaises(RuntimeError):
            sim.step("还在吗？")

    def test_goodbye_words_are_plain_substrings_as_in_sage(self):
        # SAGE adds no filter, so "再见面" ends the episode too.
        sim, _ = simulator([planning(4), reply("等我们再见面的时候再说吧。")])
        sim.step("然后呢？")
        self.assertEqual((sim.done, sim.end_reason), (True, "goodbye"))

    def test_a_goodbye_at_100_is_recorded_as_goodbye_because_sage_checks_it_first(self):
        sim, _ = simulator([planning(10), reply("谢谢你，拜拜。")], emotion_point=92)
        self.assertEqual(sim.step("我懂你的担心。")["content"], "谢谢你，拜拜。")
        self.assertEqual((sim.done, sim.emo_point, sim.emo_state, sim.end_reason), (True, 100, "Emotion-S", "goodbye"))

    def test_reaching_100_without_a_goodbye_word_ends_the_episode(self):
        sim, _ = simulator([planning(10), reply("谢谢你，我心里好多了。")], emotion_point=92)
        sim.step("我懂你的担心。")
        self.assertEqual((sim.done, sim.emo_point, sim.emo_state, sim.end_reason),
                         (True, 100, "Emotion-S", "emotion_reached_100"))
        with self.assertRaises(RuntimeError):
            sim.step("还在吗？")

    def test_falling_below_10_without_a_goodbye_word_ends_the_episode(self):
        sim, _ = simulator([planning(-3), reply("算了，不说了。")], emotion_point=12)
        sim.step("这有什么好想的。")
        self.assertEqual((sim.done, sim.emo_point, sim.emo_state, sim.end_reason),
                         (True, 9, "Emotion-F", "emotion_below_10"))

    def test_exactly_10_stays_in_the_conversation(self):
        sim, _ = simulator([planning(-2), reply()], emotion_point=12)
        sim.step("嗯。")
        self.assertEqual((sim.done, sim.emo_state), (False, "Emotion-C"))


if __name__ == "__main__":
    unittest.main()
