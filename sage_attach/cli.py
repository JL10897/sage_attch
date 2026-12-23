"""Command line entry: run episodes and write score tables.

    python -m sage_attach batch  --run-name baseline --config config/models_baseline.json --workers 8
    python -m sage_attach run    --run-name baseline --config config/models_baseline.json --scene data/scenes/X.json --type secure
    python -m sage_attach run    --run-name baseline --config config/models_baseline.json --scene challenging-10b5bb61
    python -m sage_attach scores --runs-dir runs/baseline --name baseline_scores
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import secrets
import subprocess
import sys
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import evaluator, scores
from .local_paths import strip_local_paths
from .openrouter import ROLE_KEYS, OpenRouterError, RoleClient
from .scenes import (CARDS_PATH, ROOT, SAGE_PROFILE_PATHS, compile_plain, compile_variant, file_sha256, load_cards,
                     load_scene, load_scene_list, scene_file)
from .simulator import ATTACHMENT_TYPES, AttachmentSimulator

RUNS_DIR = ROOT / "runs"
REPORTS_DIR = ROOT / "reports"
DEFAULT_CONFIG = ROOT / "config" / "models_team.json"
# SAGE's original chat-partner system prompt (challenging/ and chitchat/npc_response.py).
NPC_SYSTEM = "你是一个智能聊天伙伴，你擅长高情商地和用户聊天，让用户感到舒适、愉快或得到需要的帮助。"
# What a run's simulator and (if configured) blind judge read; config.json records their sha256.
PROMPT_FILES = ("sage_attach/sage_prompts.py", "sage_attach/simulator.py", "sage_attach/evaluator.py",
                "sage_attach/judge_prompt_v1.md")
# Run outcomes that are not failures: judged, or simulated under a config without a judge role.
SUCCESS_STATUSES = ("completed", "completed_without_judge")
CONFIG_KEYS = {"max_npc_turns", "models", "attachment_scenes", "include_minors", "adult_plain_control"}
# SAGE's minors' scenes: the adult attachment cards do not fit them, so they run only in plain mode.
MINORS_LIST = ROOT / "data" / "scene_lists" / "minors.json"


def load_dotenv() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _dirty_code_files(porcelain_z: str) -> list[str]:
    """Parse `git status --porcelain -z` into "XY path" entries, leaving out runs/ and reports/.

    With -z, paths are never quoted (plain porcelain quotes paths with spaces), and a rename or
    copy is followed by its source path as a separate field.
    """
    fields = porcelain_z.split("\0")
    entries, i = [], 0
    while i < len(fields) and fields[i]:
        entries.append(fields[i])
        i += 2 if "R" in fields[i][:2] or "C" in fields[i][:2] else 1
    # Outputs of concurrently running episodes are not code changes.
    return [e for e in entries if not e[3:].startswith(("runs/", "reports/"))]


def git_checkout_problem() -> str | None:
    """Why the repository is not a git checkout of its own, or None. Every run records its code commit."""
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=ROOT, capture_output=True, text=True,
                             check=True).stdout.strip()
    except FileNotFoundError:
        return "git is not installed"
    except subprocess.CalledProcessError:
        return f"{ROOT.name}/ is not a git checkout"
    if Path(top).resolve() != ROOT.resolve():
        return f"{ROOT.name}/ is not the top of a git checkout (it sits inside another repository)"
    return None


def git_state() -> dict[str, Any]:
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return {"commit": git("rev-parse", "HEAD").strip(),
            "dirty_files": _dirty_code_files(git("status", "--porcelain", "-z"))}


def load_config(path: Path) -> dict[str, Any]:
    """simulator and npc are required. Without a judge role the config runs no blind judge.

    What a batch runs: the four attachment versions of every scene in attachment_scenes (a scene
    list), SAGE's own simulated user (plain mode) on the minors' scenes if include_minors, and on
    the attachment_scenes too if adult_plain_control. include_minors has no default: a batch asks
    in a terminal and refuses without one. adult_plain_control is off unless set.
    """
    config = json.loads(path.read_text(encoding="utf-8"))
    # A misspelled key must not silently fall back to a default.
    unknown_keys = set(config) - CONFIG_KEYS
    if unknown_keys:
        raise ValueError(f"{path}: unknown keys {sorted(unknown_keys)}; allowed: {sorted(CONFIG_KEYS)}")
    models = config.get("models", {})
    # A misspelled role must not silently drop the judge.
    unknown = set(models) - {"simulator", "npc", "judge"}
    if unknown:
        raise ValueError(f"{path}: unknown roles in models: {sorted(unknown)}")
    for role in ("simulator", "npc", "judge"):
        if role == "judge" and role not in models:
            continue
        if not isinstance(models.get(role, {}).get("model"), str):
            raise ValueError(f"{path}: models.{role}.model is required")
        if "provider" in models[role] and not isinstance(models[role]["provider"], dict):
            raise ValueError(f"{path}: models.{role}.provider must be an OpenRouter provider object, "
                             f"got {models[role]['provider']!r}")
        if "json_schema" in models[role] or (role == "simulator" and "json" in models[role]):
            raise ValueError(f"{path}: models.{role} must not request structured output: the simulator answers "
                             f"in SAGE's text labels, and json_schema is not supported")
        # A misspelled setting must not be dropped from the request while config.json still records it.
        unknown_settings = set(models[role]) - set(ROLE_KEYS)
        if unknown_settings:
            raise ValueError(f"{path}: unknown keys in models.{role}: {sorted(unknown_settings)}; "
                             f"allowed: {list(ROLE_KEYS)}")
    if not isinstance(config.get("max_npc_turns"), int) or not 1 <= config["max_npc_turns"] <= 10:
        raise ValueError(f"{path}: max_npc_turns must be an integer in [1, 10]")
    for key in ("include_minors", "adult_plain_control"):
        if key in config and not isinstance(config[key], bool):
            raise ValueError(f"{path}: {key} must be true or false, got {config[key]!r}")
    if "attachment_scenes" in config:
        if not isinstance(config["attachment_scenes"], str):
            raise ValueError(f"{path}: attachment_scenes must be the path of a scene list, such as "
                             f"data/scene_lists/adult.json")
        for suite, sage_id in load_scene_list(ROOT / config["attachment_scenes"]).values():
            scene_file(suite, sage_id)
    elif config.get("adult_plain_control"):
        raise ValueError(f"{path}: adult_plain_control runs the attachment_scenes in plain mode; set attachment_scenes")
    if "judge" in models and (config.get("include_minors") or config.get("adult_plain_control")):
        raise ValueError(f"{path}: plain runs have no attachment type to judge; a config with a judge cannot "
                         f"include minors or an adult plain control")
    return config


def include_minors_decision(config: dict[str, Any], interactive: bool, ask=input) -> dict[str, Any]:
    """Whether this run includes the minors' scenes: from the config, else asked in a terminal, never defaulted."""
    if "include_minors" in config:
        return {"include_minors": config["include_minors"], "include_minors_source": "config"}
    n = len(load_scene_list(MINORS_LIST))
    if not interactive:
        raise ValueError(f"the config does not say include_minors and there is no terminal to ask; write "
                         f"\"include_minors\": true or false in the config (true runs the {n} minors' scenes in "
                         f"plain mode, as SAGE's overall comparison does)")
    while True:
        answer = ask(f"要不要同时跑 {n} 个未成年人场景（常规模式，不加依恋）？[y/n] ").strip().lower()
        if answer in ("y", "yes", "是"):
            decision = True
            break
        if answer in ("n", "no", "否"):
            decision = False
            break
    if decision and "judge" in config["models"]:
        raise ValueError("plain runs have no attachment type to judge; a config with a judge cannot include minors")
    return {"include_minors": decision, "include_minors_source": "asked"}


def valid_run_name(value: str) -> str:
    """A run directory name under runs/; runs/failed/ holds replaced attempts (D8)."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", value):
        raise argparse.ArgumentTypeError(f"run name must be letters, digits, - and _, got {value!r}")
    if value == "failed":
        raise argparse.ArgumentTypeError("runs/failed/ holds replaced attempts; choose another run name")
    return value


def _write(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _label_leaks(judge_messages: list[dict[str, str]], cards: dict[str, Any]) -> list[str]:
    # Check everything the judge gets except NPC messages: the NPC never sees the label,
    # so a word like 安全型 in its text is ordinary language, not a leak.
    data = json.loads(judge_messages[1]["content"])
    for message in data["public_messages"]:
        if message["role"] == "assistant":
            message["content"] = ""
    content = json.dumps(data, ensure_ascii=False)
    names = list(ATTACHMENT_TYPES) + [cards["types"][t]["name_zh"] for t in ATTACHMENT_TYPES]
    return [name for name in names if name in content]


def plain_scenes(config: dict[str, Any], include_minors: bool) -> dict[str, tuple[str, str, Path]]:
    """The scenes this config runs in plain mode, by base_id: (suite, SAGE id, the scene list naming it)."""
    lists = ([MINORS_LIST] if include_minors else []) + \
        ([ROOT / config["attachment_scenes"]] if config.get("adult_plain_control") else [])
    return {b: (suite, sage_id, path) for path in lists for b, (suite, sage_id) in load_scene_list(path).items()}


def batch_jobs(config: dict[str, Any], include_minors: bool) -> list[tuple[str, Any, str | None]]:
    """(condition, scene, attachment_type) for every episode one batch runs."""
    if "attachment_scenes" not in config:
        raise ValueError("batch runs the scenes a config lists; this config has no attachment_scenes")
    adult = load_scene_list(ROOT / config["attachment_scenes"])
    jobs: list[tuple[str, Any, str | None]] = [("attachment", scene_file(suite, sage_id), t)
                                               for suite, sage_id in adult.values() for t in sorted(ATTACHMENT_TYPES)]
    return jobs + [("plain", scene_id, None) for scene_id in plain_scenes(config, include_minors)]


def run_episode(scene_path: Path, attachment_type: str, run_name: str, config: dict[str, Any],
                config_path: Path, scope: dict[str, Any]) -> Path:
    """One attachment version of a scene file. scope records the run's include_minors decision."""
    scene = load_scene(scene_path)
    cards = load_cards()
    profile = compile_variant(scene, cards, attachment_type)
    return _run(profile, {
        "scene_file": str(scene_path.relative_to(ROOT)), "scene_sha256": file_sha256(scene_path),
        "scene_source": scene["source"], "cards_file": str(CARDS_PATH.relative_to(ROOT)),
        "cards_sha256": file_sha256(CARDS_PATH), "cards_schema_version": cards["schema_version"],
    }, run_name, config, config_path, scope)


def run_plain_episode(scene_id: str, run_name: str, config: dict[str, Any], config_path: Path,
                      scope: dict[str, Any]) -> Path:
    """SAGE's own simulated user on one scene the config runs in plain mode, e.g. challenging-10b5bb61."""
    listed = plain_scenes(config, scope["include_minors"] is True)
    if scene_id not in listed:
        raise ValueError(f"{scene_id!r} is not a scene this config runs in plain mode (include_minors "
                         f"{scope['include_minors']}, adult_plain_control {config.get('adult_plain_control', False)})")
    suite, sage_id, list_path = listed[scene_id]
    return _run(compile_plain(suite, sage_id), {
        "scene_list_file": str(list_path.relative_to(ROOT)), "scene_list_sha256": file_sha256(list_path),
        "sage_file": str(SAGE_PROFILE_PATHS[suite].relative_to(ROOT)),
        "sage_sha256": file_sha256(SAGE_PROFILE_PATHS[suite]), "sage_id": sage_id,
    }, run_name, config, config_path, scope)


def _run(profile: dict[str, Any], sources: dict[str, Any], run_name: str, config: dict[str, Any],
         config_path: Path, scope: dict[str, Any]) -> Path:
    attachment_type = profile["attachment_type"] if profile["condition"] == "attachment" else None
    started = dt.datetime.now(dt.timezone.utc)
    run_id = (f"{run_name}_{profile['suite']}_{attachment_type or 'plain'}_{started.strftime('%Y%m%dT%H%M%SZ')}"
              f"_{secrets.token_hex(2)}")
    run_dir = RUNS_DIR / run_name / run_id
    run_dir.mkdir(parents=True)
    _write(run_dir / "config.json", {
        "run_id": run_id, "run_name": run_name, "started_at": started.isoformat(), "condition": profile["condition"],
        "suite": profile["suite"], "base_id": profile["base_id"], "variant_id": profile["variant_id"],
        "attachment_type": attachment_type, **sources,
        "prompt_sha256": {f: file_sha256(ROOT / f) for f in PROMPT_FILES},
        "config_file": str(config_path.relative_to(ROOT)), "attachment_scenes": config.get("attachment_scenes"),
        "include_minors": scope["include_minors"], "include_minors_source": scope["include_minors_source"],
        "adult_plain_control": config.get("adult_plain_control", False), "models": config["models"],
        "max_npc_turns": config["max_npc_turns"], "npc_system_prompt": NPC_SYSTEM,
        "code": git_state(),
    })
    _write(run_dir / "profile.json", profile)
    calls = run_dir / "calls.jsonl"
    result: dict[str, Any] = {"run_id": run_id, "run_name": run_name, "condition": profile["condition"],
                              "suite": profile["suite"], "variant_id": profile["variant_id"],
                              "attachment_type": attachment_type}
    sim = None
    try:
        # The simulator resends failed calls itself (simulator.MAX_CALL_RETRIES), so its client does not retry.
        simulator = RoleClient("simulator", config["models"]["simulator"], calls, max_retries=0)
        npc = RoleClient("npc", config["models"]["npc"], calls, allow_empty_content=True)
        judge = RoleClient("judge", config["models"]["judge"], calls) if "judge" in config["models"] else None
        sim = AttachmentSimulator(profile, simulator)
        sim.start()
        turns = config["max_npc_turns"]
        for turn in range(1, turns + 1):
            npc_text = npc([{"role": "system", "content": NPC_SYSTEM}, *sim.public_history()])
            if turn < turns:
                sim.step(npc_text)
            else:
                sim.close_at_reply_budget(npc_text)
            if sim.done:
                break
        if judge is None:
            # Not judged because the config has no judge role: neither a judge success nor a failure.
            result["status"] = "completed_without_judge"
        else:
            public = sim.public_history()
            eligible = [i for i, m in enumerate(public) if m["role"] == "user" and i > 0]
            judge_messages = evaluator.build_judge_messages(public, eligible)
            leaks = _label_leaks(judge_messages, load_cards())
            if leaks:
                raise ValueError(f"judge input contains attachment labels: {leaks}")
            raw = judge(judge_messages)
            judgment = evaluator.validate_judgment(json.loads(raw), public, eligible)
            result.update(status="completed", judgment=judgment)
    except OpenRouterError as exc:
        result.update(status="api_error", error=strip_local_paths(str(exc)),
                      traceback=strip_local_paths(traceback.format_exc()))
    except json.JSONDecodeError as exc:
        result.update(status="parse_error", error=strip_local_paths(repr(exc)),
                      traceback=strip_local_paths(traceback.format_exc()))
    except ValueError as exc:
        result.update(status="validation_error", error=strip_local_paths(str(exc)),
                      traceback=strip_local_paths(traceback.format_exc()))
    if sim is not None:
        state = sim.export_state()
        _write(run_dir / "public_messages.json", state["public_messages"])
        _write(run_dir / "private_trace.json", state["private_trace"])
        result.update(
            n_npc_turns=sum(m["role"] == "assistant" for m in state["public_messages"]),
            n_empty_npc_replies=sum(m["role"] == "assistant" and not m["content"].strip()
                                    for m in state["public_messages"]),
            simulator_call_retries=state["call_retries"],
            done=state["done"], end_reason=state["end_reason"],
            emotion_trajectory=[40] + [t["appraisal"]["EmotionPoint"] for t in state["private_trace"]],
            final_emotion=state["emo_point"], final_emotion_state=state["emo_state"],
            eligible_evidence_indices=[i for i, m in enumerate(state["public_messages"])
                                       if m["role"] == "user" and i > 0],
        )
    result["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    _write(run_dir / "result.json", result)
    (run_dir / "transcript.md").write_text(render_transcript(run_dir), encoding="utf-8")
    print(f"{run_id}: {result['status']}" + (f" ({result.get('error', '')[:200]})" if "error" in result else ""))
    return run_dir


def render_transcript(run_dir: Path) -> str:
    result = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    lines = [f"# {result['run_id']}", "",
             f"- suite: {result['suite']}  variant: {result['variant_id']}",
             f"- status: {result['status']}  end_reason: {result.get('end_reason', '')}",
             f"- emotion: {result.get('emotion_trajectory')}", ""]
    if (run_dir / "public_messages.json").exists():
        public = json.loads((run_dir / "public_messages.json").read_text(encoding="utf-8"))
        trace = json.loads((run_dir / "private_trace.json").read_text(encoding="utf-8"))
        by_npc = {t["npc_message_index"]: t for t in trace}
        lines += ["## 公开对话与模拟器内部评价", ""]
        for i, m in enumerate(public):
            who = "用户" if m["role"] == "user" else "NPC"
            lines.append(f"**[{i}] {who}**：{m['content']}")
            lines.append("")
            if i in by_npc:
                a = by_npc[i]["appraisal"]
                lines += [f"> 内部 · Change {a['RawChange']}→{a['Change']}，emotion {a['EmotionBefore']}→{a['EmotionPoint']} ({a['EmotionState']})",
                          f"> TargetCompletion：{a['TargetCompletion']}",
                          f"> Activity：{a['Activity']}",
                          f"> Analyse：{a['Analyse']}", ""]
            elif i == len(public) - 1 and m["role"] == "assistant" and result.get("end_reason") == "turn_budget":
                lines += ["> 内部 · 不评分：这次回复用满回复次数，和 SAGE 一样不再评价。", ""]
    if "judgment" in result:
        j = result["judgment"]
        lines += ["## 盲评", "",
                  f"- predicted_type: **{j['predicted_type']}**（真实：{result['attachment_type']}），confidence {j['confidence']}",
                  f"- anxiety: {j['anxiety']['level']}：{j['anxiety']['rationale']}",
                  f"- avoidance: {j['avoidance']['level']}：{j['avoidance']['rationale']}",
                  f"- anxious_vs_fearful: {j['two_pair_checks']['anxious_vs_fearful']['leans_toward']}：{j['two_pair_checks']['anxious_vs_fearful']['reason']}",
                  f"- secure_vs_dismissive: {j['two_pair_checks']['secure_vs_dismissive']['leans_toward']}：{j['two_pair_checks']['secure_vs_dismissive']['reason']}",
                  f"- 证据充分性: {j['evidence_sufficiency']['reason']}", ""]
    elif result["status"] == "completed_without_judge":
        lines += ["## 盲评", "", "未评价：配置中没有 judge 角色。", ""]
    elif "error" in result:
        lines += ["## 错误", "", "```", result["error"], "```", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="sage_attach")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run", help="run one episode")
    p_run.add_argument("--scene", required=True,
                       help="with --type, a scene file; without it, a scene id the config runs in plain mode "
                            "(e.g. challenging-10b5bb61)")
    p_run.add_argument("--type", choices=sorted(ATTACHMENT_TYPES), help="the attachment version to run")
    p_batch = sub.add_parser("batch", help="run every episode the config lists, in parallel")
    p_batch.add_argument("--workers", type=int, help="max episodes running at once (default: all)")
    for p in (p_run, p_batch):
        p.add_argument("--run-name", required=True, type=valid_run_name,
                       help="output goes to runs/<RUN_NAME>/ (letters, digits, - and _)")
        p.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    p_scores = sub.add_parser("scores", help="NPC score tables by attachment type for one run directory")
    p_scores.add_argument("--runs-dir", required=True, type=Path, help="e.g. runs/baseline")
    p_scores.add_argument("--name", required=True, help="writes reports/<name>.md and reports/<name>.json")
    p_scores.add_argument("--sage-dataset", type=Path,
                          help="a directory of SAGE's public results, e.g. .references/digitalhuman/SAGE/dataset/"
                               "deepseek-v3-2024-1227_based_simulator: adds plain mode against it on the same scenes")
    args = parser.parse_args(argv)

    if args.cmd == "scores":
        print(scores.write_report(args.runs_dir.resolve(), REPORTS_DIR, args.name,
                                  args.sage_dataset.resolve() if args.sage_dataset else None))
        return 0
    problem = git_checkout_problem()
    if problem:
        parser.error(f"{problem}. Every run records the code commit it ran, so get the code with git clone; "
                     f"a downloaded ZIP has no git history.")
    config_path = args.config.resolve()
    config = load_config(config_path)
    interactive = sys.stdin.isatty()
    if args.cmd == "run":
        try:
            if args.type:
                scope = {"include_minors": config.get("include_minors"),
                         "include_minors_source": "config" if "include_minors" in config else None}
                run_dir = run_episode(Path(args.scene).resolve(), args.type, args.run_name, config, config_path, scope)
            else:
                # Asked only when the scene is a minor's and the config does not say.
                needs = args.scene in load_scene_list(MINORS_LIST) and "include_minors" not in config
                scope = (include_minors_decision(config, interactive) if needs else
                         {"include_minors": config.get("include_minors"),
                          "include_minors_source": "config" if "include_minors" in config else None})
                run_dir = run_plain_episode(args.scene, args.run_name, config, config_path, scope)
        except ValueError as exc:
            parser.error(f"{args.config}: {exc}")
        status = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))["status"]
        return 0 if status in SUCCESS_STATUSES else 1
    if args.workers is not None and args.workers < 1:
        parser.error("--workers must be >= 1")
    try:
        if "attachment_scenes" not in config:
            raise ValueError("batch runs the scenes a config lists; this config has no attachment_scenes")
        scope = include_minors_decision(config, interactive)
        jobs = batch_jobs(config, scope["include_minors"])
    except ValueError as exc:
        parser.error(f"{args.config}: {exc}")
    print(f"{len(jobs)} episodes: " + ", ".join(f"{n} {c}" for c, n in Counter(j[0] for j in jobs).items()))

    def run_job(job: tuple[str, Any, str | None]) -> Path:
        condition, scene, attachment_type = job
        if condition == "plain":
            return run_plain_episode(scene, args.run_name, config, config_path, scope)
        return run_episode(scene, attachment_type, args.run_name, config, config_path, scope)

    with ThreadPoolExecutor(max_workers=args.workers or len(jobs)) as pool:
        run_dirs = list(pool.map(run_job, jobs))
    statuses = [json.loads((d / "result.json").read_text(encoding="utf-8"))["status"] for d in run_dirs]
    return 0 if all(s in SUCCESS_STATUSES for s in statuses) else 1


if __name__ == "__main__":
    sys.exit(main())
