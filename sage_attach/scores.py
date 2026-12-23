"""NPC score tables for one run directory: the final SAGE emotion score.

    python -m sage_attach scores --runs-dir runs/baseline --name baseline_scores

A directory holds one batch: the four attachment versions of the adult scenes, and SAGE's own
simulated user (plain mode) on the minors' scenes and, if run, on the adult scenes as a control.
All runs must share one setup (simulator and NPC settings other than provider, and
max_npc_turns); use one directory per NPC. Differing OpenRouter provider settings are allowed and
listed. Every finished simulation counts, judged or not; unfinished runs are listed and left out.
A cell (scene x type) with several finished runs is scored by their mean.

Tables come in groups: adult scenes by attachment type (four-type differences: scenes are
blocks, an exact Friedman test over within-scene permutations, and Kendall's W), minors' scenes in plain mode, the adult plain control, and an overall score over all scenes
in which every scene weighs the same: an adult scene counts the mean of its four types, a minor's
scene its plain score, and the adult plain control is left out. Each group also gives, per suite
and type, the share of score changes that are negative, the mean score after 5 scored NPC replies
(an episode that ended earlier keeps its final score) and how episodes ended. How each episode ended is
replayed from its transcript under the current ending rule (D11); a record that stops elsewhere is refused.
Offline; no model calls.

With --sage-dataset, the report also sets plain mode on the challenging scenes against SAGE's public
results for the same scenes, e.g.

    python -m sage_attach scores --runs-dir runs/baseline --name baseline_scores \
        --sage-dataset .references/digitalhuman/SAGE/dataset/deepseek-v3-2024-1227_based_simulator
"""

from __future__ import annotations

import itertools
import json
import math
import os
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .openrouter import ROLE_KEYS
from .scenes import ROOT, base_id, load_sage_profiles, sage_age, sage_record
from .simulator import end_reason_after_reply

TYPES = ("secure", "anxious_preoccupied", "dismissive_avoidant", "fearful_avoidant")
SHORT = {"secure": "S", "anxious_preoccupied": "AP", "dismissive_avoidant": "DA", "fearful_avoidant": "FA",
         "plain": "常规", "pooled": "四类合计"}
SUITES = ("chitchat", "challenging")
END_CODES = {"goodbye": "G", "emotion_reached_100": "S", "emotion_below_10": "F", "turn_budget": "B"}
# The score after this many NPC replies were scored; an episode that ended earlier keeps its final score.
SCORE_AFTER_REPLIES = 5
# Run groups: (key, title, columns).
GROUPS = (("adult_attachment", "成人场景：四类依恋", TYPES),
          ("minors_plain", "未成年人场景：常规模式", ("plain",)),
          ("adult_plain_control", "成人场景：常规对照", ("plain",)))


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def setup_key(config: dict[str, Any]) -> str:
    models = config["models"]
    # Every role setting but provider, whose differences are allowed and listed.
    keep = [k for k in ROLE_KEYS if k != "provider"]
    return json.dumps({"simulator": {k: models["simulator"].get(k) for k in keep},
                       "npc": {k: models["npc"].get(k) for k in keep},
                       "max_npc_turns": config["max_npc_turns"]}, ensure_ascii=False, sort_keys=True)


def is_plain(config: dict[str, Any]) -> bool:
    return config.get("condition") == "plain"


def cell_column(config: dict[str, Any]) -> str:
    """The attachment type of a run, or "plain" for SAGE's own simulated user."""
    return "plain" if is_plain(config) else config["attachment_type"]


def run_group(config: dict[str, Any]) -> str:
    """Which table a run belongs to; a minor is told by the SAGE record's age."""
    if not is_plain(config):
        return "adult_attachment"
    minor = sage_age(sage_record(config["suite"], config["sage_id"])) < 18
    return "minors_plain" if minor else "adult_plain_control"


def load_runs(runs_dir: Path) -> list[dict[str, Any]]:
    runs = []
    for config_path in sorted(runs_dir.glob("*/config.json")):
        run_dir = config_path.parent
        result_path = run_dir / "result.json"
        result = _json(result_path) if result_path.exists() else {"status": "interrupted"}
        trace_path, public_path = run_dir / "private_trace.json", run_dir / "public_messages.json"
        calls_path = run_dir / "calls.jsonl"
        runs.append({"run_dir": run_dir, "config": _json(config_path), "result": result,
                     "trace": _json(trace_path) if trace_path.exists() else [],
                     "public": _json(public_path) if public_path.exists() else [],
                     "calls": [json.loads(x) for x in calls_path.read_text(encoding="utf-8").splitlines()]
                     if calls_path.exists() else []})
    if not runs:
        raise ValueError(f"{runs_dir}: no runs (expected <run_id>/config.json)")
    setups = Counter(setup_key(r["config"]) for r in runs)
    if len(setups) > 1:
        raise ValueError(f"{runs_dir}: runs use {len(setups)} different setups; keep one NPC and simulator setup "
                         f"per directory: " + "; ".join(f"{n} runs: {k}" for k, n in setups.items()))
    return runs


def midranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for m in range(i, j + 1):
            ranks[order[m]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def friedman(blocks: list[list[float]]) -> dict[str, Any]:
    """Friedman test over scenes (blocks) x four types, with tie correction.

    The exact p-value enumerates every within-scene permutation of the observed ranks (types
    are exchangeable within a scene under H0), so it is conditional on the observed ties.
    """
    n, k = len(blocks), len(TYPES)
    if n == 0:
        return {"n_scenes": 0}
    ranks = [midranks(b) for b in blocks]
    rank_sums = [sum(r[j] for r in ranks) for j in range(k)]
    mean_rank = {t: round(s / n, 2) for t, s in zip(TYPES, rank_sums)}
    ties = sum(t ** 3 - t for r in ranks for t in Counter(r).values())
    correction = 1 - ties / (n * (k ** 3 - k))
    if correction == 0:  # every scene tied across all four types
        return {"n_scenes": n, "mean_rank": mean_rank, "chi2": 0.0, "p_exact": 1.0, "kendall_w": 0.0}
    chi2 = (12 / (n * k * (k + 1)) * sum(s * s for s in rank_sums) - 3 * n * (k + 1)) / correction
    # Exact distribution of the rank-sum vector, in half-rank units to stay integral.
    dist: dict[tuple[int, ...], float] = {(0,) * k: 1.0}
    for r in ranks:
        perms = set(itertools.permutations(int(2 * x) for x in r))
        weight = 1 / len(perms)
        nxt: dict[tuple[int, ...], float] = {}
        for state, p in dist.items():
            for perm in perms:
                key = tuple(a + b for a, b in zip(state, perm))
                nxt[key] = nxt.get(key, 0.0) + p * weight
        dist = nxt
    observed = sum(int(2 * s) ** 2 for s in rank_sums)
    p_exact = sum(p for state, p in dist.items() if sum(v * v for v in state) >= observed - 1e-9)
    return {"n_scenes": n, "mean_rank": mean_rank, "chi2": round(chi2, 3),
            "p_exact": float(f"{min(1.0, p_exact):.3g}"), "kendall_w": round(chi2 / (n * (k - 1)), 3)}


def _describe(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "mean": None, "sd": None, "min": None, "max": None}
    return {"n": len(values), "mean": round(statistics.fmean(values), 2),
            "sd": round(statistics.stdev(values), 2) if len(values) > 1 else None,
            "min": min(values), "max": max(values)}


def _cell(d: dict[str, Any]) -> str:
    if not d["n"]:
        return ""
    spread = f" ± {d['sd']:.1f}" if d["sd"] is not None else ""
    return f"{d['mean']:.1f}{spread}（{d['min']:g} 到 {d['max']:g}，n = {d['n']}）"


def replay_end(run: dict[str, Any]) -> str:
    """How a finished run ended under the current ending rule (D11), replayed from its transcript.

    The record must stop where the rule stops; its final score is then the rule's too. Its recorded
    end_reason may differ only if it was recorded under another rule.
    """
    public, result, name = run["public"], run["result"], run["run_dir"].name
    for t in run["trace"]:
        i = t["npc_message_index"] + 1
        reason = end_reason_after_reply(public[i]["content"], t["appraisal"]["EmotionPoint"])
        if reason:
            if len(public) != i + 1:
                raise ValueError(f"{name}: the ending rule stops after message {i} ({reason}), "
                                 f"but the record goes on to message {len(public) - 1}")
            return reason
    if result["n_npc_turns"] != run["config"]["max_npc_turns"] or public[-1]["role"] != "assistant":
        raise ValueError(f"{name}: the ending rule finds no stop before the NPC reply budget, but the record ends "
                         f"after {result['n_npc_turns']} NPC replies ({result['end_reason']})")
    return "turn_budget"


def _scene_order(base_ids: set[str]) -> list[str]:
    return sorted(base_ids, key=lambda b: (SUITES.index(b.split("-")[0]), b))


def summarize_group(finished: list[dict[str, Any]], columns: tuple[str, ...]) -> dict[str, Any]:
    """Score tables for one group of finished runs."""
    cells: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in finished:
        cells[(r["config"]["base_id"], cell_column(r["config"]))].append(r)
    scenes = _scene_order({b for b, _ in cells})
    value = {k: statistics.fmean(x["result"]["final_emotion"] for x in v) for k, v in cells.items()}
    by_type: dict[str, Any] = {}
    for suite in (*SUITES, "all"):
        for t in columns:
            vals = [value[(b, t)] for b in scenes if (b, t) in value and (suite == "all" or b.startswith(suite))]
            by_type[f"{suite}|{t}"] = _describe(vals)
    tests = {}
    for suite in (*SUITES, "all") if columns == TYPES else ():
        blocks = [[value[(b, t)] for t in TYPES] for b in scenes
                  if all((b, t) in value for t in TYPES) and (suite == "all" or b.startswith(suite))]
        tests[suite] = friedman(blocks)
    # Per suite and column; "pooled" puts the four types together.
    dynamics = {}
    for suite in (*SUITES, "all"):
        for t in (*columns, "pooled") if columns == TYPES else columns:
            eps = [r for r in finished if (t == "pooled" or cell_column(r["config"]) == t)
                   and (suite == "all" or r["config"]["suite"] == suite)]
            changes = [s["appraisal"]["Change"] for r in eps for s in r["trace"]]
            negative = sum(c < 0 for c in changes)
            after = [r["result"]["emotion_trajectory"][min(SCORE_AFTER_REPLIES, len(r["result"]["emotion_trajectory"]) - 1)]
                     for r in eps]
            ends = Counter(r["end_reason"] for r in eps)
            dynamics[f"{suite}|{t}"] = {
                "episodes": len(eps), "changes": len(changes), "negative": negative,
                "negative_share": round(negative / len(changes), 3) if changes else None,
                "mean_change": round(statistics.fmean(changes), 2) if changes else None,
                f"mean_score_after_{SCORE_AFTER_REPLIES}_replies": round(statistics.fmean(after), 2) if after else None,
                "mean_npc_turns": round(statistics.fmean(r["result"]["n_npc_turns"] for r in eps), 2) if eps else None,
                "end_reasons": dict(ends), "goodbye_final_10_to_99": goodbye_mid_score(eps)}
    return {"columns": columns, "n_finished": len(finished), "scenes": scenes, "cells": cells, "value": value,
            "multi_run_cells": {f"{b}|{t}": len(v) for (b, t), v in cells.items() if len(v) > 1},
            "missing_cells": [f"{b}|{t}" for b in scenes for t in columns if (b, t) not in cells],
            "by_type": by_type, "friedman": tests, "dynamics": dynamics}


def goodbye_mid_score(runs: list[dict[str, Any]]) -> int:
    """Episodes that ended on a goodbye with a final score from 10 to 99, outside Emotion-S and Emotion-F."""
    return sum(r["end_reason"] == "goodbye" and 10 <= r["result"]["final_emotion"] < 100 for r in runs)


def overall(groups: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Every scene weighs the same: an adult scene counts the mean of its four types, a minor's scene its plain
    score. Adult scenes missing a type are left out and listed; the adult plain control is not part of it."""
    adult, minors = groups["adult_attachment"], groups["minors_plain"]
    scene_scores = {b: statistics.fmean(adult["value"][(b, t)] for t in TYPES) for b in adult["scenes"]
                    if all((b, t) in adult["value"] for t in TYPES)}
    minor_scores = {b: minors["value"][(b, "plain")] for b in minors["scenes"]}
    out: dict[str, Any] = {"incomplete_adult_scenes": [b for b in adult["scenes"] if b not in scene_scores]}
    for suite in (*SUITES, "all"):
        a = [v for b, v in scene_scores.items() if suite == "all" or b.startswith(suite)]
        m = [v for b, v in minor_scores.items() if suite == "all" or b.startswith(suite)]
        out[suite] = {"adult": _describe(a), "minors": _describe(m), "all": _describe(a + m)}
    return out


def trajectory_stats(trajectories: list[list[int]]) -> dict[str, Any]:
    """Score dynamics from emotion trajectories (40 first, then the score after each scored NPC reply)."""
    steps = [b - a for t in trajectories for a, b in zip(t, t[1:])]
    negative = sum(step < 0 for step in steps)
    finals = [t[-1] for t in trajectories]
    after = [t[min(SCORE_AFTER_REPLIES, len(t) - 1)] for t in trajectories]
    return {"episodes": len(trajectories), "changes": len(steps), "negative": negative,
            "negative_share": round(negative / len(steps), 3) if steps else None,
            "reached_100": sum(f >= 100 for f in finals), "below_10": sum(f < 10 for f in finals),
            "mean_final": round(statistics.fmean(finals), 2) if finals else None,
            f"mean_score_after_{SCORE_AFTER_REPLIES}_replies": round(statistics.fmean(after), 2) if after else None}


def sage_public_episodes(dataset: Path) -> list[dict[str, Any]]:
    """SAGE's public results: one <model>_result.jsonl per NPC model, one episode per challenging scene.

    Each user message carries the emotion score it was written at, from 40 to the episode's emo_point,
    which is the same trajectory our runs record.
    """
    challenging = load_sage_profiles("challenging")
    episodes = []
    for path in sorted(dataset.glob("*_result.jsonl")):
        model = path.name.removesuffix("_result.jsonl")
        # Split on newlines only: some texts hold U+2028, which str.splitlines also splits on.
        for number, line in enumerate(filter(None, path.read_text(encoding="utf-8").split("\n")), start=1):
            record = json.loads(line)
            if record["id"] not in challenging:
                raise ValueError(f"{path.name}:{number}: {record['id']} is not a challenging SAGE record")
            points = [m["emotion-point"] for m in record["history"] if m["role"] == "user"]
            if not points or points[0] != 40 or points[-1] != record["emo_point"]:
                raise ValueError(f"{path.name}:{number}: user scores must start at 40 and end at emo_point, "
                                 f"got {points} and {record['emo_point']}")
            episodes.append({"model": model, "base_id": base_id("challenging", record["id"]), "trajectory": points})
    if not episodes:
        raise ValueError(f"{dataset}: no <model>_result.jsonl files")
    return episodes


def sage_public_comparison(finished: list[dict[str, Any]], dataset: Path) -> dict[str, Any]:
    """Plain mode on its challenging scenes next to SAGE's public results on the same scenes."""
    plain = [r for r in finished if is_plain(r["config"]) and r["config"]["suite"] == "challenging"]
    if not plain:
        raise ValueError("no finished plain-mode challenging runs to set against SAGE's public results")
    scenes = sorted({r["config"]["base_id"] for r in plain})
    sage = [e for e in sage_public_episodes(dataset) if e["base_id"] in scenes]
    missing = sorted(set(scenes) - {e["base_id"] for e in sage})
    if missing:
        raise ValueError(f"{dataset.name}: no episodes for {missing}")
    models = sorted({e["model"] for e in sage})
    return {
        "dataset": dataset.name, "scenes": scenes,
        "ours": trajectory_stats([r["result"]["emotion_trajectory"] for r in plain]),
        "sage_all_models": trajectory_stats([e["trajectory"] for e in sage]),
        "sage_by_model": {m: trajectory_stats([e["trajectory"] for e in sage if e["model"] == m]) for m in models},
        "finals_by_scene": {b: {"ours": [r["result"]["final_emotion"] for r in plain if r["config"]["base_id"] == b],
                                "sage": [e["trajectory"][-1] for e in sage if e["base_id"] == b]} for b in scenes},
    }


def summarize(runs_dir: Path, sage_dataset: Path | None = None) -> dict[str, Any]:
    runs = load_runs(runs_dir)
    finished = [r for r in runs if r["result"].get("done") is True]
    for r in finished:
        r["end_reason"] = replay_end(r)
    groups = {key: summarize_group([r for r in finished if run_group(r["config"]) == key], columns)
              for key, _, columns in GROUPS}

    roles: dict[str, Counter] = defaultdict(Counter)
    cost: dict[str, float] = defaultdict(float)
    for r in runs:
        for c in r["calls"]:
            roles[c["role"]][c["status"]] += 1
            cost[c["role"]] += (c.get("usage") or {}).get("cost") or 0.0
    retries = [x for r in runs for x in r["result"].get("simulator_call_retries", [])]
    first = runs[0]["config"]
    return {
        "runs_dir": runs_dir, "setup": json.loads(setup_key(first)),
        "providers": dict(Counter(json.dumps(r["config"]["models"]["simulator"].get("provider"), sort_keys=True)
                                  for r in runs)),
        "n_runs": len(runs), "n_finished": len(finished),
        "code_commits": dict(Counter(r["config"]["code"]["commit"][:7] for r in runs)),
        "status_counts": dict(Counter(r["result"]["status"] for r in runs)),
        "unfinished": [{"run_id": r["run_dir"].name, "status": r["result"]["status"],
                        "error": r["result"].get("error", "")[:300]} for r in runs if r["result"].get("done") is not True],
        "groups": groups, "overall": overall(groups),
        "goodbye_endings": {"episodes": sum(r["end_reason"] == "goodbye" for r in finished),
                            "final_10_to_99": goodbye_mid_score(finished)},
        "end_reason_reclassified": [{"run_id": r["run_dir"].name, "run_dir": r["run_dir"],
                                     "recorded": r["result"]["end_reason"], "current": r["end_reason"],
                                     "final_emotion": r["result"]["final_emotion"]}
                                    for r in finished if r["result"]["end_reason"] != r["end_reason"]],
        "calls": {k: dict(v) for k, v in roles.items()}, "cost_usd": {k: round(v, 4) for k, v in cost.items()},
        "simulator_call_retries": {"total": len(retries), "by_stage": dict(Counter(x["stage"] for x in retries)),
                                   "episodes": sum(1 for r in runs if r["result"].get("simulator_call_retries"))},
        "empty_npc_replies": sum(r["result"].get("n_empty_npc_replies", 0) for r in runs),
        "replaced_attempts": replaced_attempts(runs_dir),
        "sage_public": sage_public_comparison(finished, sage_dataset) if sage_dataset else None,
    }


def replaced_attempts(runs_dir: Path) -> list[dict[str, Any]]:
    """Failed attempts of this run (runs/<run_name>/) that were moved to runs/failed/ and run again."""
    run_name = runs_dir.name
    out = []
    for config_path in sorted((runs_dir.parent / "failed").glob("*/config.json")):
        config = _json(config_path)
        if config.get("run_name") != run_name:
            continue
        result_path = config_path.parent / "result.json"
        status = _json(result_path)["status"] if result_path.exists() else "interrupted"
        out.append({"run_id": config_path.parent.name, "cell": f"{config['base_id']}|{cell_column(config)}",
                    "status": status})
    return out


def _group_lines(title: str, g: dict[str, Any], reports_dir: Path) -> list[str]:
    columns = g["columns"]
    header, rule = "| " + " | ".join(SHORT[t] for t in columns) + " |", "|---" * len(columns) + "|"
    lines = [f"## {title}", "", f"{g['n_finished']} 段模拟完成，{len(g['scenes'])} 个场景。", ""]
    if g["multi_run_cells"]:
        lines += [f"以下格有多段完成，取均值：{g['multi_run_cells']}", ""]
    if g["missing_cells"]:
        lines += [f"缺少的格：{g['missing_cells']}", ""]
    lines += ["最终分，均值 ± 标准差（最小 到 最大，n = 场景数）：", "", "| suite " + header, "|---" + rule]
    for suite in (*SUITES, "all"):
        lines.append(f"| {suite if suite != 'all' else '合并'} | "
                     + " | ".join(_cell(g["by_type"][f"{suite}|{t}"]) for t in columns) + " |")
    if g["friedman"]:
        lines += ["", "以场景配对的 Friedman 检验（精确 p，Kendall's W；只用四类都有的场景）：", "",
                  "| 范围 | 场景数 | 平均秩 S / AP / DA / FA（4 最高） | 精确 p | Kendall's W |", "|---|---|---|---|---|"]
        for suite, f in g["friedman"].items():
            if f["n_scenes"]:
                lines.append(f"| {suite if suite != 'all' else '合并'} | {f['n_scenes']} | "
                             + " / ".join(f"{f['mean_rank'][t]:g}" for t in TYPES)
                             + f" | {f['p_exact']:.2g} | {f['kendall_w']} |")
    lines += ["", f"每次回复的变化与结束原因（第 {SCORE_AFTER_REPLIES} 次回复后的分数：前 {SCORE_AFTER_REPLIES} 次 NPC 回复"
              f"评分之后的分数，更早结束的段取最终分）：", "",
              f"| suite | 类型 | 段数 | 变化次数 | 扣分次数 | 扣分占比 | 每次回复平均变化 | 第 {SCORE_AFTER_REPLIES} 次回复后平均分 | "
              "平均 NPC 回复数 | 说再见 | 其中 10 到 99 分 | 到 100 | 跌破 10 | 满回复次数 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for key, d in g["dynamics"].items():
        if not d["episodes"]:
            continue
        suite, t = key.split("|")
        e = d["end_reasons"]
        lines.append(f"| {suite if suite != 'all' else '合并'} | {SHORT[t]} | {d['episodes']} | {d['changes']} | "
                     f"{d['negative']} | {d['negative_share']:.1%} | {d['mean_change']} | "
                     f"{d[f'mean_score_after_{SCORE_AFTER_REPLIES}_replies']} | {d['mean_npc_turns']} | "
                     f"{e.get('goodbye', 0)} | {d['goodbye_final_10_to_99']} | {e.get('emotion_reached_100', 0)} | "
                     f"{e.get('emotion_below_10', 0)} | {e.get('turn_budget', 0)} |")
    lines += ["", "按场景，每格：最终分（NPC 回复数 + 结束原因：G 说再见，S 到 100，F 跌破 10，B 用满回复次数）：", "",
              "| 场景 " + header, "|---" + rule]
    for b in g["scenes"]:
        row = [" ".join(f"{r['result']['final_emotion']}（{r['result']['n_npc_turns']}"
                        f"{END_CODES[r['end_reason']]}）" for r in g["cells"].get((b, t), []))
               for t in columns]
        lines.append(f"| {b} | " + " | ".join(row) + " |")
    return lines + [""]


def write_report(runs_dir: Path, reports_dir: Path, name: str, sage_dataset: Path | None = None) -> Path:
    s = summarize(runs_dir, sage_dataset)

    def link(run_dir: Path) -> str:
        return f"[{run_dir.name}]({os.path.relpath(run_dir / 'transcript.md', reports_dir)})"

    setup = s["setup"]
    lines = [f"# 分数汇总：{runs_dir.name}", "",
             f"- 模拟器 `{setup['simulator']['model']}`（temperature {setup['simulator']['temperature']}），"
             f"NPC `{setup['npc']['model']}`（temperature {setup['npc']['temperature']}），每段最多 {setup['max_npc_turns']} 次 NPC 回复",
             f"- {s['n_runs']} 段，模拟完成 {s['n_finished']} 段；状态 {s['status_counts']}",
             "- 代码提交：" + "，".join(f"`{c}` {n} 段" for c, n in s["code_commits"].items()),
             f"- 模拟器 provider 设置：{s['providers']}",
             "- 分数是最终情绪分（初值 40）。类型缩写：S 安全型，AP 焦虑专注型，DA 疏离回避型，FA 恐惧回避型；"
             "常规是不加依恋的 SAGE 模拟用户：提示词、解析和结束规则照原版。", ""]
    if s["unfinished"]:
        lines += ["未完成、不计入的段：", ""] + [f"- {u['run_id']}：{u['status']} {u['error']}" for u in s["unfinished"]] + [""]
    for key, title, _ in GROUPS:
        if s["groups"][key]["n_finished"]:
            lines += _group_lines(title, s["groups"][key], reports_dir)

    o = s["overall"]
    lines += ["## 全部场景的整体分数", "",
              "每个场景权重相同：成人场景取四类最终分的平均，未成年人场景取常规模式的最终分，整体是这些场景分数的平均"
              "（等于成人部分与未成年人部分按场景数加权）。成人常规对照不计入。四类不全的成人场景不计入"
              + (f"：{o['incomplete_adult_scenes']}" if o["incomplete_adult_scenes"] else "") + "。", "",
              "| 范围 | 成人（四类平均） | 未成年人（常规） | 整体 |", "|---|---|---|---|"]
    for suite in (*SUITES, "all"):
        lines.append(f"| {suite if suite != 'all' else '合并'} | {_cell(o[suite]['adult'])} | "
                     f"{_cell(o[suite]['minors'])} | {_cell(o[suite]['all'])} |")

    sp = s["sage_public"]
    if sp:
        after_key = f"mean_score_after_{SCORE_AFTER_REPLIES}_replies"

        def row(label: str, d: dict[str, Any]) -> str:
            return (f"| {label} | {d['episodes']} | {d['negative']} / {d['changes']} | {d['negative_share']:.1%} | "
                    f"{d['reached_100']} | {d['below_10']} | {d['mean_final']:.1f} | {d[after_key]:.1f} |")

        lines += ["", "## 常规模式与 SAGE 公开数据", "",
                  f"同样 {len(sp['scenes'])} 个 challenging 场景：{'、'.join(sp['scenes'])}。SAGE 公开数据是 "
                  f"`{sp['dataset']}`（目录名标出 SAGE 用的模拟器），每个 NPC 模型每个场景 1 段；本目录的模拟器是 "
                  f"`{setup['simulator']['model']}`（temperature {setup['simulator']['temperature']}），NPC 是 "
                  f"`{setup['npc']['model']}`（temperature {setup['npc']['temperature']}）。常规模式的提示词、解析和结束规则照 SAGE 原版，"
                  "模型设置不同，所以分数尺度不能直接对照。两边的变化都按相邻两次分数之差计。", "",
                  f"| | 段数 | 扣分 / 变化 | 扣分占比 | 到 100 | 跌破 10 | 平均最终分 | 第 {SCORE_AFTER_REPLIES} 次回复后平均分 |",
                  "|---|---|---|---|---|---|---|---|",
                  row("本目录常规模式", sp["ours"]), row(f"SAGE，{len(sp['sage_by_model'])} 个模型合计", sp["sage_all_models"]),
                  *(row(f"SAGE，{m}", d) for m, d in sp["sage_by_model"].items()),
                  "", "按场景的最终分：", "", "| 场景 | 本目录常规模式 | SAGE 各模型：均值（最小 到 最大） |", "|---|---|---|"]
        for b, f in sp["finals_by_scene"].items():
            lines.append(f"| {b} | {' '.join(str(x) for x in f['ours'])} | "
                         f"{statistics.fmean(f['sage']):.1f}（{min(f['sage'])} 到 {max(f['sage'])}） |")

    ge, rc = s["goodbye_endings"], s["end_reason_reclassified"]
    lines += ["", "## 结束原因", "",
              "结束原因由本报告从对话记录按现行结束规则（D11，照 SAGE `run_eval.py`）重新判定：每次用户发言后，先看发言是否含"
              "“再见”或“拜拜”，再看分数是否到 100 或跌破 10，都不是才请求下一次 NPC 回复；用满回复次数时最后一次回复不评分。"
              f"按现行规则，{s['n_finished']} 段模拟完成的段的结束位置和终分都与记录一致。说再见结束 {ge['episodes']} 段，"
              f"其中终分在 10 到 99 之间的 {ge['final_10_to_99']} 段。", ""]
    if rc:
        lines += [f"{len(rc)} 段记录里的结束原因与现行规则不同（记录时用的是之前的结束规则），这里按现行规则改记：", "",
                  "| 段 | 记录的结束原因 | 现行规则 | 终分 |", "|---|---|---|---|"]
        lines += [f"| {link(c['run_dir'])} | {c['recorded']} | {c['current']} | {c['final_emotion']} |" for c in rc]
    else:
        lines.append("每段记录里的结束原因都与现行规则相同。")

    rt = s["simulator_call_retries"]
    lines += ["", "## 重试、重跑与 NPC 空回复", "",
              f"- 模拟器调用重发（格式不合格或暂时性错误，同一提示最多重发 5 次）：{rt['total']} 次，"
              f"按阶段 {rt['by_stage']}，涉及 {rt['episodes']} 段。",
              f"- 被替代、移到 runs/failed/ 的失败尝试：{len(s['replaced_attempts'])} 段"
              + (f"，按格 {dict(Counter(a['cell'] for a in s['replaced_attempts']))}" if s["replaced_attempts"] else "") + "。",
              f"- NPC 空回复（照常打分）：{s['empty_npc_replies']} 次。"]

    lines += ["", "## 调用与费用", "", "| 角色 | 调用（按状态） | 费用（美元） |", "|---|---|---|"]
    lines += [f"| {role} | {calls} | {s['cost_usd'].get(role, 0):.4f} |" for role, calls in s["calls"].items()]
    lines += ["", f"合计 {sum(s['cost_usd'].values()):.4f} 美元（只计 OpenRouter 返回了费用的调用）。"]

    reports_dir.mkdir(exist_ok=True)
    out = reports_dir / f"{name}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    plain = {k: v for k, v in s.items() if k not in ("groups", "runs_dir")}
    plain["runs_dir"] = os.path.relpath(runs_dir, ROOT)
    plain["groups"] = {key: {**{k: v for k, v in g.items() if k not in ("cells", "value")},
                             "cells": {f"{b}|{t}": [r["run_dir"].name for r in v] for (b, t), v in g["cells"].items()}}
                       for key, g in s["groups"].items()}
    for c in plain["end_reason_reclassified"]:
        c.pop("run_dir")
    (reports_dir / f"{name}.json").write_text(json.dumps(plain, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out
