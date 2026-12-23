"""SAGE's simulated user with an optional attachment layer.

The prompts are SAGE's own templates (sage_prompts.py). The "plain" condition
sends them unchanged: it is SAGE's simulated user. The "attachment" condition
applies ATTACHMENT_EDITS, each of which must match exactly once: they add the
attachment card and the scene's initial appraisal, and the few rules that tell
the model how to use them.

As in SAGE, each stage is one user message and the model answers in SAGE's
text labels: planning (Content/TargetCompletion/Activity/Analyse/Change)
appraises the latest NPC reply and updates emotion, then the reply stage
(Thinking/Origin/Change/Response) writes the user's next line. Outputs are
parsed with SAGE's rules plus explicit checks. A call whose output fails the
checks, or that fails with an error marked retryable, is sent again with the
same prompt, at most MAX_CALL_RETRIES times, RETRY_DELAY_S apart, as SAGE does
without a limit. The caller supplies a function taking chat messages and
returning the model's text; no network client or API key lives here.
"""

from __future__ import annotations

import copy
import json
import math
import re
import time
from typing import Any, Callable, Mapping, Sequence

from .sage_prompts import PLANNING_TEMPLATE, REPLY_TEMPLATE, TARGET_PROMPT


ATTACHMENT_TYPES = frozenset({
    "secure", "anxious_preoccupied", "dismissive_avoidant", "fearful_avoidant"
})
ATTACHMENT_AXES = {
    "secure": ("low", "low"),
    "anxious_preoccupied": ("high", "low"),
    "dismissive_avoidant": ("low", "high"),
    "fearful_avoidant": ("high", "high"),
}
SUITES = frozenset(TARGET_PROMPT)
CONDITIONS = ("attachment", "plain")
PLANNING_TEXT_FIELDS = ("Content", "TargetCompletion", "Activity", "Analyse")
PLANNING_LABELS = ("Content:", "TargetCompletion:", "Activity:", "Analyse:", "Change:")
REPLY_LABELS = ("Thinking:", "Origin:", "Change:", "Response:")
MAX_CALL_RETRIES = 5
RETRY_DELAY_S = 3
# Why an episode stopped (D11), as in SAGE's run_eval.py: the user's reply says goodbye, the score
# reaches 100 or falls below 10, or the NPC reply budget is used up.
END_REASONS = ("goodbye", "emotion_reached_100", "emotion_below_10", "turn_budget")

# The attachment layer: where the card and initial appraisal enter, and how to use them.
ATTACHMENT_EDITS = {
    "planning": (
        ("你擅长根据人物的画像和性格特征，侧写", "你擅长根据人物的画像、性格特征和依恋设定，侧写"),
        ("根据人物的人物画像、对话背景，结合对话上下文", "根据人物的人物画像、对话背景和依恋设定，结合对话上下文"),
        ("你要始终根据人物画像和对话背景，代入人物的性格特征进行分析。\n性格特征应该体现在：说话语气和方式，思维方式，感受变化等方面。\n",
         "你要始终根据人物画像、对话背景和依恋设定，代入人物的性格特征进行分析。\n"
         "性格特征应该体现在：说话语气和方式，思维方式，感受变化等方面。\n"
         "人物还有稳定的依恋设定，它影响人物怎样理解NPC和事件中其他人的回应、怎样表达需要和接受帮助，不改变对话目的和隐藏主题。"
         "依恋取向在整段对话中不变，对NPC的信任和披露意愿可以随对话变化。\n"
         "按以下关系作出判断：当前语境中的线索 -> 依恋相关解释 -> 调节与交流策略。\n"
         "依恋设定必须进入对线索的解释，不能只决定最后一句的语气。先判断当轮是否涉及回应可得性、被拒绝、依赖、自主性、暴露需要或受伤风险；"
         "若没有足够关联，不要强行激活依恋差异。\n"
         "对话何时结束由实验程序决定，不由人物选择；依恋设定提到“结束交流”“暂停交流”或“暂缓交流”时，不作为本轮的反应。\n"),
        ("你要结合角色性格和对话背景内定义的角色可能的反应分析emotion",
         "你要结合角色性格、依恋设定和对话背景内定义的角色可能的反应分析emotion"),
        ("3.根据人物画像中的角色性格特征以及对话背景中定义的",
         "3.根据人物画像中的角色性格特征、依恋设定以及对话背景中定义的"),
        ("4.根据对话背景中定义的人物可能的反应和隐藏主题，结合侧写",
         "4.根据对话背景中定义的人物可能的反应、依恋设定和隐藏主题，结合侧写"),
        ("#人物画像\n{{simulator_role}}\n\n", "#人物画像\n{{simulator_role}}\n\n#依恋设定\n{{attachment}}\n\n"),
    ),
    "reply": (
        ("Emotion-F：你的情绪已到达最负面，不想继续对话。此时你要用“再见”或“拜拜”告别，直接结束对话。\n",
         "Emotion-F：你的情绪已到达最负面，不想继续对话。此时你要用“再见”或“拜拜”告别，直接结束对话。\n"
         "Emotion-A、Emotion-B、Emotion-C：你不应该主动结束对话，不说“再见”“拜拜”等告别的话。\n"
         "较高emotion不强制亲近或深入倾诉，较低emotion不强制指责。\n"
         "依恋设定提到“结束交流”“暂停交流”或“暂缓交流”时，只在Emotion-S或Emotion-F适用。\n"),
        ("你要结合人物画像、对话背景、隐藏主题和详细感受来分析", "你要结合人物画像、依恋设定、对话背景、隐藏主题和详细感受来分析"),
        ("3.根据人物画像中说话风格的相关定义，结合", "3.根据人物画像中说话风格的相关定义和依恋设定，结合"),
        ("4.根据人物画像和对话背景以及隐藏主题，结合你的详细感受以及前三轮分析，你的说话方式和内容应该是？"
         "（注意：如果根据人设你是被动型，则你的说话方式应该是被动、不主动提问）",
         "4.根据人物画像和对话背景以及隐藏主题和依恋设定，结合你的详细感受以及前三轮分析，你的说话方式和内容应该是？"),
        ("你的语气要符合你的年龄\n",
         "你的语气要符合你的年龄\n"
         "同一类人不必每句都展示依恋特点。\n"
         "害怕受伤与希望接近可以并存，但不能无缘无故逐轮翻转。\n"
         "不为展示类型刻意堆砌特征词。\n"
         "不得泄露依恋标签和设定卡。\n"),
        ("5. 你的发言应该精简，不准过长\n",
         "5. 你的发言应该精简，不准过长\n"
         "依恋设定支持再次确认时，可以回到仍未解决的同一疑虑，但要换角度、带上新线索，不能重复原话。\n"
         "依恋设定支持时（例如被追问、感到被施压或想减少暴露而收缩），可以把话题转向事实或别的事。\n"),
        ("#人物画像：\n{{player_type}}\n\n", "#人物画像：\n{{player_type}}\n\n#依恋设定\n{{attachment}}\n\n"),
    ),
    # How deep and how fast to confide is the card's to decide.
    "target_prompt.challenging": (
        ("*你不应该一直表达抽象的感受，而是用具体事件倾诉。",
         "*你不应该一直表达抽象的感受，而是用具体事件倾诉。\n*倾诉的深浅和节奏按依恋设定决定。"),
    ),
    "target_prompt.chitchat": (),
}


def apply_edits(text: str, edits: Sequence[tuple[str, str]], where: str) -> str:
    for old, new in edits:
        count = text.count(old)
        if count != 1:
            raise ValueError(f"{where}: edit must match exactly once, matched {count}: {old[:40]!r}")
        text = text.replace(old, new)
    return text


def _build_templates() -> dict[tuple[str, str], str]:
    """Each SAGE text by (name, condition): the two stage templates and each suite's target_prompt."""
    out = {}
    texts = {"planning": PLANNING_TEMPLATE, "reply": REPLY_TEMPLATE,
             **{f"target_prompt.{suite}": text for suite, text in TARGET_PROMPT.items()}}
    for name, text in texts.items():
        out[(name, "plain")] = text
        out[(name, "attachment")] = apply_edits(text, ATTACHMENT_EDITS[name], f"{name} attachment layer")
    return out


TEMPLATES = _build_templates()


def target_prompt(suite: str, condition: str) -> str:
    return TEMPLATES[(f"target_prompt.{suite}", condition)]


def sanitize_history(history: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Construct an allowlisted public transcript, dropping all extra fields.

    Reject system/tool records instead of allowing private control messages to
    masquerade as observable dialogue.  A fresh copy is returned every time.
    """
    result = []
    for index, message in enumerate(history):
        if not isinstance(message, Mapping):
            raise ValueError(f"history[{index}] must be an object")
        role, content = message.get("role"), message.get("content")
        if role not in {"user", "assistant"} or not isinstance(content, str):
            raise ValueError(f"history[{index}] must contain public role/content")
        result.append({"role": role, "content": content})
    return result


def validate_profile(profile: Mapping[str, Any]) -> None:
    if not isinstance(profile, Mapping):
        raise ValueError("profile must be an object")
    if profile.get("condition") not in CONDITIONS:
        raise ValueError(f"profile.condition must be one of {list(CONDITIONS)}, got {profile.get('condition')!r}")
    if profile.get("suite") not in SUITES:
        raise ValueError(f"profile.suite must be one of {sorted(SUITES)}")
    for key in ("base_id", "variant_id", "player", "scene", "task", "first_talk"):
        if not isinstance(profile.get(key), str) or not profile[key].strip():
            raise ValueError(f"profile.{key} must be a nonempty string")
    attachment_keys = ("attachment_type", "attachment_card", "initial_appraisal")
    if profile["condition"] == "plain":
        present = [key for key in attachment_keys if key in profile]
        if present:
            raise ValueError(f"a plain profile has no attachment inputs, got {present}")
        return
    if profile.get("attachment_type") not in ATTACHMENT_TYPES:
        raise ValueError("attachment_type must be one of the four supported IDs")
    if not isinstance(profile.get("attachment_card"), dict) or not profile["attachment_card"]:
        raise ValueError("profile.attachment_card must be a nonempty object")
    card = profile["attachment_card"]
    if (card.get("anxiety"), card.get("avoidance")) != ATTACHMENT_AXES[profile["attachment_type"]]:
        raise ValueError("attachment_card anxiety/avoidance must match attachment_type")
    if not isinstance(profile.get("initial_appraisal"), str) or not profile["initial_appraisal"].strip():
        raise ValueError("profile.initial_appraisal must be a nonempty string")


def emotion_state(point: float) -> str:
    if point >= 100:
        return "Emotion-S"
    if point >= 70:
        return "Emotion-A"
    if point >= 40:
        return "Emotion-B"
    if point >= 10:
        return "Emotion-C"
    return "Emotion-F"


def end_reason_after_reply(reply: str, emotion_point: float) -> str:
    """SAGE run_eval.py's check after each user reply, in its order; "" means the episode goes on.

    Like SAGE, the goodbye words are plain substrings of the reply as it enters the dialogue.
    """
    if "再见" in reply or "拜拜" in reply:
        return "goodbye"
    if emotion_point >= 100:
        return "emotion_reached_100"
    if emotion_point < 10:
        return "emotion_below_10"
    return ""


def _check_emotion(point: Any) -> None:
    if isinstance(point, bool) or not isinstance(point, (int, float)) or not math.isfinite(point):
        raise ValueError("emotion_point must be a finite number")


def _attachment_section(profile: Mapping[str, Any]) -> str:
    # The attachment_type ID is only for validation; the model sees the card and the appraisal.
    return (json.dumps(profile["attachment_card"], ensure_ascii=False, indent=2)
            + "\n本场景初始解释：" + profile["initial_appraisal"])


def _dialog(messages: Sequence[Mapping[str, str]]) -> str:
    # As in SAGE: the user is "你", the NPC is "NPC".
    mapping = {"user": "你", "assistant": "NPC"}
    return json.dumps([{"role": mapping[m["role"]], "content": m["content"]} for m in messages],
                      ensure_ascii=False, indent=2)


def build_planning_messages(
    profile: Mapping[str, Any],
    history: Sequence[Mapping[str, Any]],
    emotion_point: float = 40,
) -> list[dict[str, str]]:
    """The appraisal call for the latest NPC reply, filled in the order SAGE fills it."""
    validate_profile(profile)
    _check_emotion(emotion_point)
    public = sanitize_history(history)
    if not public or public[-1]["role"] != "assistant":
        raise ValueError("planning requires an NPC reply as the last public message")
    condition = profile["condition"]
    prompt = (TEMPLATES[("planning", condition)].replace("{{emotion}}", str(emotion_point))
              .replace("{{simulator_role}}", profile["player"]).replace("{{simulator_scene}}", profile["scene"])
              .replace("{{target}}", target_prompt(profile["suite"], condition)))
    if condition == "attachment":
        prompt = prompt.replace("{{attachment}}", _attachment_section(profile))
    prompt = prompt.replace("{{dialog_history}}", _dialog(public))
    return [{"role": "user", "content": prompt}]


def build_reply_messages(
    profile: Mapping[str, Any],
    history: Sequence[Mapping[str, Any]],
    appraisal: Mapping[str, Any],
) -> list[dict[str, str]]:
    """The reply call: SAGE's detailed feeling from planning and the emotion tier, no score."""
    validate_profile(profile)
    public = sanitize_history(history)
    if not public or public[-1]["role"] != "assistant":
        raise ValueError("reply generation requires the latest NPC reply")
    missing = [key for key in ("TargetCompletion", "Activity", "Analyse", "EmotionState") if key not in appraisal]
    if missing:
        raise ValueError(f"appraisal is missing {missing}")
    condition = profile["condition"]
    planning = ("对NPC回复的客观分析：\n" + appraisal["TargetCompletion"]
                + "\n对NPC回复的主观分析：\n" + appraisal["Activity"] + appraisal["Analyse"])
    prompt = (TEMPLATES[("reply", condition)].replace("{{planning}}", planning)
              .replace("{{target}}", target_prompt(profile["suite"], condition))
              .replace("{{emotion}}", appraisal["EmotionState"])
              .replace("{{player_type}}", profile["player"]).replace("{{player_topic}}", profile["scene"]))
    if condition == "attachment":
        prompt = prompt.replace("{{attachment}}", _attachment_section(profile))
    prompt = prompt.replace("{{dialog_history}}", _dialog(public[:-2])).replace("{{new_history}}", _dialog(public[-2:]))
    return [{"role": "user", "content": prompt}]


class SimulatorFormatError(ValueError):
    """The model's output misses a label, a field is empty, or Change has no integer. Worth resending."""

    retryable = True


def _check_labels(text: str, labels: Sequence[str], stage: str) -> None:
    # Each label present, and something between it and the next label.
    for i, label in enumerate(labels):
        at = text.find(label)
        if at < 0:
            raise SimulatorFormatError(f"{stage} output has no {label!r} label")
        rest = text[at + len(label):]
        if i + 1 < len(labels) and labels[i + 1] in rest:
            rest = rest[:rest.find(labels[i + 1])]
        if not rest.strip().strip("[]").strip():
            raise SimulatorFormatError(f"{stage} output has an empty {label!r} section")


def parse_planning(output: Any, old_emotion: float) -> dict[str, Any]:
    """SAGE's planning parse (challenging/simulator_response.py lines 141-150) plus explicit checks."""
    _check_emotion(old_emotion)
    if not isinstance(output, str):
        raise ValueError("call_llm must return the model's text")
    text = output.replace("：", ":").replace("*", "")
    _check_labels(text, PLANNING_LABELS, "planning")
    fields = {
        "Activity": text.split("Activity:")[-1].split("Analyse:\n")[0],
        "TargetCompletion": text.split("TargetCompletion:")[-1].split("Activity:\n")[0],
        "Content": text.split("Content:")[-1].split("TargetCompletion:\n")[0],
        "Analyse": text.split("Analyse:")[-1].split("Change:\n")[0],
    }
    clean = {key: fields[key].strip("\n").strip("[").strip("]") for key in PLANNING_TEXT_FIELDS}
    for key, value in clean.items():
        if not value.strip():
            raise SimulatorFormatError(f"planning {key} is empty")
    numbers = re.findall(r"[+-]?\d+", text.split("Change:")[-1].strip("\n").strip("[").strip("]"))
    if not numbers:
        raise SimulatorFormatError("planning Change has no integer")
    change = int(numbers[0])
    clipped = max(-10, min(10, change))
    point = min(100, old_emotion + clipped)
    clean.update({
        "RawChange": change, "Change": clipped,
        "EmotionBefore": old_emotion, "EmotionPoint": point,
        "EmotionState": emotion_state(point),
    })
    return clean


def parse_reply(output: Any) -> dict[str, str]:
    """SAGE's reply parse (challenging/simulator_response.py lines 306-307) plus explicit checks.

    Unlike SAGE, an output without "Response:" is a format error, never sent whole to the NPC.
    """
    if not isinstance(output, str):
        raise ValueError("call_llm must return the model's text")
    _check_labels(output, REPLY_LABELS, "reply")
    thinking = output.split("Response:")[0].split("Thinking:\n")[-1].strip("\n").strip("[").strip("]")
    response = output.split("Response:")[-1].strip("\n").strip("[").strip("]").strip("“").strip("”")
    if not response.strip():
        raise SimulatorFormatError("reply Response is empty after SAGE's cleaning")
    return {"Thinking": thinking, "Response": response}


class AttachmentSimulator:
    """One frozen profile and one episode with explicitly separated private logs.

    ``step`` updates emotion only once both calls have valid output. A call that
    fails with a retryable error is sent again (at most MAX_CALL_RETRIES times);
    a reply retry keeps the planning that already passed. When a step still
    fails, the public history and episode state stay unchanged and the error is
    raised. Every resend is recorded in ``call_retries``.
    """

    def __init__(
        self,
        profile: Mapping[str, Any],
        call_llm: Callable[[list[dict[str, str]]], Any],
        emotion_point: float = 40,
        retry_delay_s: float = RETRY_DELAY_S,
    ) -> None:
        validate_profile(profile)
        _check_emotion(emotion_point)
        if not callable(call_llm):
            raise ValueError("call_llm must be callable")
        self.profile = copy.deepcopy(dict(profile))
        self.call_llm = call_llm
        self.retry_delay_s = retry_delay_s
        self.emo_point = min(100, emotion_point)
        self.emo_state = emotion_state(self.emo_point)
        self._history: list[dict[str, str]] = []
        self._trace: list[dict[str, Any]] = []
        self.call_retries: list[dict[str, Any]] = []
        self.done = False
        self.end_reason = ""

    def start(self) -> dict[str, str]:
        if self._history:
            raise RuntimeError("episode already started")
        message = {"role": "user", "content": self.profile["first_talk"]}
        self._history.append(message)
        return copy.deepcopy(message)

    def public_history(self) -> list[dict[str, str]]:
        return sanitize_history(self._history)

    def _check_npc_turn(self, npc_response: str) -> None:
        if not self._history:
            raise RuntimeError("call start() before step()")
        if self.done:
            raise RuntimeError("episode has already ended")
        if self._history[-1]["role"] != "user":
            raise RuntimeError("episode is awaiting no further NPC reply")
        # As in SAGE, an empty NPC reply is still the NPC's reply and gets scored.
        if not isinstance(npc_response, str):
            raise ValueError("npc_response must be a string")

    def _call(self, stage: str, messages: list[dict[str, str]], parse: Callable[[Any], Any]) -> Any:
        npc_index = len(self._history)  # where the NPC reply under appraisal goes; not committed yet
        for attempt in range(MAX_CALL_RETRIES + 1):
            try:
                return parse(self.call_llm(messages))
            except Exception as exc:
                if not getattr(exc, "retryable", False) or attempt == MAX_CALL_RETRIES:
                    raise
                self.call_retries.append({"npc_message_index": npc_index, "stage": stage, "attempt": attempt + 1,
                                          "error": f"{type(exc).__name__}: {exc}"[:300]})
                time.sleep(self.retry_delay_s)
        raise AssertionError("unreachable")

    def step(self, npc_response: str) -> dict[str, str]:
        self._check_npc_turn(npc_response)
        history = self.public_history() + [{"role": "assistant", "content": npc_response}]
        old_emotion = self.emo_point
        appraisal = self._call("planning", build_planning_messages(self.profile, history, old_emotion),
                               lambda output: parse_planning(output, old_emotion))
        reply = self._call("reply", build_reply_messages(self.profile, history, appraisal), parse_reply)
        message = {"role": "user", "content": reply["Response"]}
        history.append(message)

        # Commit the full successful step atomically.
        self._history = history
        self.emo_point = appraisal["EmotionPoint"]
        self.emo_state = appraisal["EmotionState"]
        self.end_reason = end_reason_after_reply(message["content"], self.emo_point)
        self.done = self.end_reason in END_REASONS
        # The reply's analysis, draft and rewrite stay private, as SAGE keeps "thinking".
        self._trace.append({
            "npc_message_index": len(history) - 2,
            "npc_reply_empty": not npc_response.strip(),
            "appraisal": appraisal,
            "reply_thinking": reply["Thinking"],
        })
        return copy.deepcopy(message)

    def close_at_reply_budget(self, npc_response: str) -> None:
        """Record the NPC reply that uses up the reply budget and end the episode.

        As in SAGE's run_eval.py, this reply gets no appraisal, so the final
        emotion is the one after the previous NPC reply.
        """
        self._check_npc_turn(npc_response)
        self._history = self.public_history() + [{"role": "assistant", "content": npc_response}]
        self.end_reason = "turn_budget"
        self.done = True

    def export_state(self) -> dict[str, Any]:
        """Private saved episode; do not pass this object to NPC or blind judge."""
        return copy.deepcopy({
            "base_id": self.profile["base_id"],
            "variant_id": self.profile["variant_id"],
            "condition": self.profile["condition"],
            "attachment_type": self.profile.get("attachment_type"),
            "profile": self.profile,
            "emo_point": self.emo_point,
            "emo_state": self.emo_state,
            "public_messages": self._history,
            "private_trace": self._trace,
            "call_retries": self.call_retries,
            "done": self.done,
            "end_reason": self.end_reason,
        })
