"""Conservative, transcript-only evaluation of four simulated attachment prototypes.

This module enforces the evaluation protocol and quote provenance. It cannot
establish that an LLM's psychological interpretation is correct. Its labels are
research operationalizations, not clinical assessments of people.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Iterable


ATTACHMENT_TYPES = (
    "secure",
    "anxious_preoccupied",
    "dismissive_avoidant",
    "fearful_avoidant",
)
ABSTAIN = "insufficient_evidence"
AXIS_LEVELS = ("low", "moderate", "high", ABSTAIN)
PAIR_TYPES = {
    "anxious_vs_fearful": ("anxious_preoccupied", "fearful_avoidant"),
    "secure_vs_dismissive": ("secure", "dismissive_avoidant"),
}
# The blind judge's rubric. Never edited once judged with.
JUDGE_PROMPT_PATH = Path(__file__).with_name("judge_prompt_v1.md")


def _object_schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_TEXT = {"type": "string", "minLength": 1}
# Judge-facing quote schema. validate_judgment adds original_message_index and index_resolved
# only to a resolved quote in its returned copy; a judge that sends them fails the extra-key check.
_QUOTE_SCHEMA = _object_schema(
    {
        "message_index": {"type": "integer", "minimum": 0},
        "quote": _TEXT,
        "interpretation": _TEXT,
    }
)
_QUOTES = {"type": "array", "items": _QUOTE_SCHEMA}
_AXIS_SCHEMA = _object_schema(
    {
        "level": {"type": "string", "enum": list(AXIS_LEVELS)},
        "evidence": _QUOTES,
        "counterevidence": _QUOTES,
        "rationale": _TEXT,
    }
)

JUDGMENT_JSON_SCHEMA = _object_schema(
    {
        "anxiety": _AXIS_SCHEMA,
        "avoidance": _AXIS_SCHEMA,
        "two_pair_checks": _object_schema(
            {
                name: _object_schema(
                    {
                        "leans_toward": {
                            "type": "string",
                            "enum": [*types, ABSTAIN],
                        },
                        "evidence": _QUOTES,
                        "reason": _TEXT,
                    }
                )
                for name, types in PAIR_TYPES.items()
            }
        ),
        "evidence_sufficiency": _object_schema(
            {
                "activation": {
                    "type": "string",
                    "enum": ["low", "moderate", "high", "unclear"],
                },
                "repeated_opportunities": {"type": "boolean"},
                "context_dependence": _TEXT,
                "sufficient_for_classification": {"type": "boolean"},
                "reason": _TEXT,
            }
        ),
        "predicted_type": {
            "type": "string",
            "enum": [*ATTACHMENT_TYPES, ABSTAIN],
        },
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
    }
)


def judgment_schema() -> dict[str, Any]:
    """Return an independent copy suitable for a JSON structured-output API."""
    return copy.deepcopy(JUDGMENT_JSON_SCHEMA)


def sanitize_public_messages(public_messages: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
    """Project log records to public role/content only.

    Extra keys, including labels, IDs, internal planning and emotion scores, are
    discarded. System/tool/developer messages are rejected, not forwarded. The
    caller must supply the actual visible conversation, never private thoughts
    disguised as user utterances.
    """
    if isinstance(public_messages, (str, bytes, dict)):
        raise ValueError("public_messages must be an iterable of message objects")
    clean: list[dict[str, str]] = []
    for index, message in enumerate(public_messages):
        if not isinstance(message, dict):
            raise ValueError(f"message {index} must be an object")
        role, content = message.get("role"), message.get("content")
        if role not in ("user", "assistant"):
            raise ValueError(f"message {index}: only public user/assistant roles are allowed")
        # An empty NPC reply is part of the conversation (the simulator scores it, as SAGE does).
        if not isinstance(content, str) or (role == "user" and not content.strip()):
            raise ValueError(f"message {index}: content must be a string, non-empty for the user")
        clean.append({"role": role, "content": content})
    if not clean or not any(message["role"] == "user" for message in clean):
        raise ValueError("at least one public simulated-user message is required")
    return clean


def build_judge_messages(
    public_messages: Iterable[dict[str, Any]],
    eligible_user_indices: list[int] | None = None,
) -> list[dict[str, str]]:
    """Build a blind evaluation request without accepting ground-truth labels.

    Only the public transcript is sent. Never pass player/scene, because SAGE's
    text can include hidden goals and reaction rules.
    """
    clean = sanitize_public_messages(public_messages)
    data: dict[str, Any] = {
        "public_messages": [
            {"message_index": index, **message}
            for index, message in enumerate(clean)
        ]
    }
    if eligible_user_indices is not None:
        # Newly generated user turns; the shared opener is context, not evidence.
        data["eligible_evidence_message_indices"] = list(eligible_user_indices)
    prompt = JUDGE_PROMPT_PATH.read_text(encoding="utf-8")
    prompt += "\n\n返回值必须符合以下 JSON Schema：\n" + json.dumps(
        JUDGMENT_JSON_SCHEMA, ensure_ascii=False
    )
    return [
        {"role": "system", "content": prompt},
        {"role": "user", "content": json.dumps(data, ensure_ascii=False, indent=2)},
    ]


def classification_from_axes(
    anxiety: str, avoidance: str, *, sufficient_evidence: bool = False
) -> str:
    """Map well-supported low/high corners, otherwise abstain.

    Moderate is deliberately not rounded into low/high. This prevents a forced
    four-way answer when an observed conversation does not fit a prototype.
    """
    if anxiety not in AXIS_LEVELS or avoidance not in AXIS_LEVELS:
        raise ValueError("unknown anxiety/avoidance level")
    if type(sufficient_evidence) is not bool:
        raise ValueError("sufficient_evidence must be boolean")
    if not sufficient_evidence:
        return ABSTAIN
    return {
        ("low", "low"): "secure",
        ("high", "low"): "anxious_preoccupied",
        ("low", "high"): "dismissive_avoidant",
        ("high", "high"): "fearful_avoidant",
    }.get((anxiety, avoidance), ABSTAIN)


def _validate_schema(value: Any, schema: dict[str, Any], path: str) -> None:
    """Validate the small schema above without a third-party dependency."""
    kind = schema["type"]
    if kind == "object":
        if not isinstance(value, dict):
            raise ValueError(f"{path} must be an object")
        expected = set(schema["properties"])
        if set(value) != expected:
            missing, extra = expected - set(value), set(value) - expected
            raise ValueError(f"{path}: missing keys {sorted(missing)}, extra keys {sorted(extra)}")
        for key, child_schema in schema["properties"].items():
            _validate_schema(value[key], child_schema, f"{path}.{key}")
    elif kind == "array":
        if not isinstance(value, list):
            raise ValueError(f"{path} must be an array")
        for index, item in enumerate(value):
            _validate_schema(item, schema["items"], f"{path}[{index}]")
    elif kind == "string":
        if not isinstance(value, str) or (schema.get("minLength") and not value.strip()):
            raise ValueError(f"{path} must be a non-empty string")
        if "enum" in schema and value not in schema["enum"]:
            raise ValueError(f"{path}: unsupported value {value!r}")
    elif kind == "integer":
        if type(value) is not int or value < schema.get("minimum", value):
            raise ValueError(f"{path} must be an integer >= {schema.get('minimum', 0)}")
    elif kind == "boolean":
        if type(value) is not bool:
            raise ValueError(f"{path} must be boolean")
    else:
        raise RuntimeError(f"unsupported local schema type {kind}")


def _validate_quotes(
    quotes: list[dict[str, Any]],
    messages: list[dict[str, str]],
    path: str,
    allowed: set[int],
) -> None:
    """Check quote provenance against the user messages this field may cite.

    A labeled message that contains the quote decides alone: an NPC or disallowed message fails.
    Otherwise the label is wrong and the quote must be an exact substring of exactly one allowed
    message; its index is resolved to that message in place, keeping the judge's label as original_message_index.
    """
    for index, evidence in enumerate(quotes):
        message_index = evidence["message_index"]
        if message_index < len(messages) and evidence["quote"] in messages[message_index]["content"]:
            if messages[message_index]["role"] != "user":
                raise ValueError(f"{path}[{index}]: evidence must quote the simulated user, not the NPC")
            if message_index not in allowed:
                raise ValueError(
                    f"{path}[{index}]: message_index {message_index} is shared history, not new behavior "
                    f"(eligible: {sorted(allowed)})"
                )
            continue
        matches = [i for i in sorted(allowed) if evidence["quote"] in messages[i]["content"]]
        if len(matches) != 1:
            raise ValueError(
                f"{path}[{index}]: quote is not an exact substring of the cited message {message_index} "
                f"and is found in {len(matches)} allowed user messages {matches} (allowed: {sorted(allowed)})"
            )
        evidence.update(message_index=matches[0], original_message_index=message_index, index_resolved=True)


def validate_judgment(
    result: dict[str, Any],
    public_messages: Iterable[dict[str, Any]],
    eligible_user_indices: list[int] | None = None,
) -> dict[str, Any]:
    """Validate structure, public quote provenance and conservative classification.

    Returns a deep copy on success, with mislabeled quote indices resolved by
    _validate_quotes; raises ValueError on protocol violations. result must be
    the judge's raw output, since a resolved copy no longer fits the schema.
    This is not a semantic validator of the judge's interpretation.
    """
    messages = sanitize_public_messages(public_messages)
    user_indices = {index for index, message in enumerate(messages) if message["role"] == "user"}
    if eligible_user_indices is None:
        eligible = user_indices
    else:
        eligible = set(eligible_user_indices)
        if not eligible <= user_indices:
            raise ValueError(f"eligible_user_indices {sorted(eligible - user_indices)} are not user messages")
    _validate_schema(result, JUDGMENT_JSON_SCHEMA, "judgment")
    result = copy.deepcopy(result)  # index resolution edits this copy, never the caller's object
    evidence_indices: set[int] = set()
    for axis_name in ("anxiety", "avoidance"):
        axis = result[axis_name]
        _validate_quotes(axis["evidence"], messages, f"{axis_name}.evidence", eligible)
        _validate_quotes(axis["counterevidence"], messages, f"{axis_name}.counterevidence", user_indices)
        if axis["level"] != ABSTAIN and not axis["evidence"]:
            raise ValueError(f"{axis_name}: low/moderate/high requires positive behavioral evidence")
        evidence_indices.update(item["message_index"] for item in axis["evidence"])

    sufficiency = result["evidence_sufficiency"]
    sufficient = sufficiency["sufficient_for_classification"]
    if sufficient:
        if sufficiency["activation"] not in ("moderate", "high"):
            raise ValueError("low/unclear activation cannot support a four-way classification")
        if not sufficiency["repeated_opportunities"] or len(evidence_indices) < 2:
            raise ValueError("classification requires repeated opportunities and evidence from >= 2 user messages")
    predicted = classification_from_axes(
        result["anxiety"]["level"],
        result["avoidance"]["level"],
        sufficient_evidence=sufficient,
    )
    if sufficient and predicted == ABSTAIN:
        raise ValueError("four-way classification requires resolved low/high evidence on both axes")
    if result["predicted_type"] != predicted:
        raise ValueError("predicted_type conflicts with the axes or evidence sufficiency")
    if predicted == ABSTAIN and result["confidence"] != "low":
        raise ValueError("confidence in a prototype classification must be low when abstaining")

    for pair_name, pair_types in PAIR_TYPES.items():
        pair = result["two_pair_checks"][pair_name]
        _validate_quotes(pair["evidence"], messages, f"two_pair_checks.{pair_name}.evidence", eligible)
        # A pair lean may stand on its own while the four-way call abstains; it must
        # agree with a supported classification and stay empty when that falls outside the pair.
        if predicted in pair_types:
            allowed = {predicted}
        elif predicted != ABSTAIN:
            allowed = {ABSTAIN}
        else:
            allowed = {*pair_types, ABSTAIN}
        if pair["leans_toward"] not in allowed:
            raise ValueError(f"{pair_name}: pair decision conflicts with the supported classification")
        if pair["leans_toward"] != ABSTAIN and not pair["evidence"]:
            raise ValueError(f"{pair_name}: a resolved comparison requires public behavioral evidence")
    return result

