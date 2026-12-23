"""Runs (D11): the run loop stops as SAGE's run_eval.py does (a reply saying 再见 or 拜拜, then 100 or
below 10, or the NPC reply budget, whose last reply is not scored), a config without a judge role makes
no judge call and records the episode as not judged, and the score tables replay each run's end under
that rule and count goodbye endings. A batch runs what its config lists (D15): minors only when the
config says so or a terminal user answers, never by default."""

import json
from collections import Counter
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sage_attach import cli, scores
from sage_attach.cli import load_config, valid_run_name

ROOT = Path(__file__).resolve().parents[1]
TEAM_CONFIG = ROOT / "config" / "models_team.json"
BASELINE_CONFIG = ROOT / "config" / "models_baseline.json"
SCENE = ROOT / "data" / "scenes" / "chitchat_a553525a.json"
SCENE_FILES = sorted((ROOT / "data" / "scenes").glob("*.json"))
MINORS = json.loads((ROOT / "data" / "scene_lists" / "minors.json").read_text(encoding="utf-8"))
NO_MINORS = {"include_minors": False, "include_minors_source": "config"}
# Episodes record the code commit they ran, which needs a git checkout (not a downloaded ZIP).
NOT_A_GIT_CHECKOUT = cli.git_checkout_problem()
NEEDS_GIT = unittest.skipIf(NOT_A_GIT_CHECKOUT, f"runs an episode, which needs a git clone: {NOT_A_GIT_CHECKOUT}")


def _config_error(config):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "models.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        load_config(path)


class TeamAndBaselineConfigTest(unittest.TestCase):
    def test_misspelled_role_is_rejected_instead_of_dropping_the_judge(self):
        config = {"max_npc_turns": 10, "models": {"simulator": {"model": "m"}, "npc": {"model": "m"},
                                                  "jugde": {"model": "m"}}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "models.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unknown roles"):
                load_config(path)

    def test_an_unknown_role_setting_is_rejected_instead_of_dropped_from_requests(self):
        # Matters because the request would leave it out while config.json still records it.
        models = {"simulator": {"model": "m"}, "npc": {"model": "m", "temprature": 0.2}}
        with self.assertRaisesRegex(ValueError, r"unknown keys in models\.npc: \['temprature'\]"):
            _config_error({"max_npc_turns": 10, "models": models})

    def test_team_default_runs_every_adult_scene_in_four_versions_and_minors_only_if_chosen(self):
        config = load_config(TEAM_CONFIG)
        without, with_minors = cli.batch_jobs(config, False), cli.batch_jobs(config, True)
        self.assertEqual(Counter(j[0] for j in without), {"attachment": 616})  # 154 adult scenes x 4 types
        self.assertEqual(Counter(j[0] for j in with_minors), {"attachment": 616, "plain": 46})
        self.assertEqual({j[1] for j in with_minors if j[0] == "plain"},
                         {f"{suite}-{i[:8]}" for suite, ids in MINORS.items() for i in ids})

    def test_include_minors_is_never_defaulted(self):
        config = load_config(TEAM_CONFIG)
        self.assertNotIn("include_minors", config)
        with self.assertRaisesRegex(ValueError, "no terminal to ask"):
            cli.include_minors_decision(config, interactive=False)
        answers = iter(["maybe", "是"])
        self.assertEqual(cli.include_minors_decision(config, True, ask=lambda prompt: next(answers)),
                         {"include_minors": True, "include_minors_source": "asked"})
        self.assertEqual(cli.include_minors_decision(config, True, ask=lambda prompt: "n"),
                         {"include_minors": False, "include_minors_source": "asked"})
        self.assertEqual(cli.include_minors_decision(load_config(BASELINE_CONFIG), False), NO_MINORS)

    def test_baseline_runs_ten_scenes_in_four_versions_plus_a_plain_control(self):
        config = load_config(BASELINE_CONFIG)
        jobs = cli.batch_jobs(config, cli.include_minors_decision(config, False)["include_minors"])
        self.assertEqual(Counter(j[0] for j in jobs), {"attachment": 40, "plain": 10})
        self.assertEqual({j[1] for j in jobs if j[0] == "plain"}, set(cli.load_scene_list(ROOT / config["attachment_scenes"])))

    def test_configs_without_a_scene_list_do_not_batch(self):
        config = {"max_npc_turns": 10, "models": {"simulator": {"model": "m"}, "npc": {"model": "m"}}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "models.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "no attachment_scenes"):
                cli.batch_jobs(load_config(path), False)

    def test_a_misspelled_or_wrong_scope_key_never_falls_back_to_a_default(self):
        models = {"simulator": {"model": "m"}, "npc": {"model": "m"}}
        base = {"max_npc_turns": 10, "models": models, "attachment_scenes": "data/scene_lists/baseline.json"}
        with tempfile.TemporaryDirectory() as tmp:
            orphan = Path(tmp) / "list.json"
            orphan.write_text(json.dumps({"challenging": [MINORS["challenging"][0]]}), encoding="utf-8")
            for config, message in (({**base, "include_minor": True}, "unknown keys"),
                                    ({**base, "include_minors": "yes"}, "must be true or false"),
                                    ({"max_npc_turns": 10, "models": models, "adult_plain_control": True},
                                     "set attachment_scenes"),
                                    ({**base, "include_minors": True, "models": {**models, "judge": {"model": "m"}}},
                                     "no attachment type to judge"),
                                    ({**base, "attachment_scenes": "data/scene_lists/missing.json"}, "No such file"),
                                    ({**base, "attachment_scenes": str(orphan)}, "has no scene file")):
                with self.assertRaisesRegex((ValueError, FileNotFoundError), message):
                    _config_error(config)

    def test_run_names_are_safe_directory_names(self):
        self.assertEqual(valid_run_name("team-gpt-4o_2"), "team-gpt-4o_2")
        for bad in ("../x", "", "team/x", "-team", "failed"):
            with self.assertRaises(Exception):
                valid_run_name(bad)


class FakeClient:
    """Stands in for RoleClient. Planning Change values come from a schedule.

    An entry "bad" in the schedule is a planning output without its Change label; npc_replies and
    user_replies, when set, are the NPC's and the user's texts in order. The default user reply has
    no goodbye word."""

    changes: list = []
    npc_replies: list[str] = []
    user_replies: list[str] = []
    log: list[tuple[str, list[dict[str, str]]]] = []

    def __init__(self, role, cfg, log_path, **kwargs):
        self.role = role

    def __call__(self, messages):
        FakeClient.log.append((self.role, messages))
        if self.role == "npc":
            return FakeClient.npc_replies.pop(0) if FakeClient.npc_replies else "听起来挺不容易的。"
        if self.role == "judge":
            raise AssertionError("the team config has no judge")
        if "Content:\n[NPC想要表达的内容]" in messages[0]["content"]:
            change = FakeClient.changes.pop(0)
            label = "Chg" if change == "bad" else "Change:"
            return f"Content:\nc\nTargetCompletion:\nt\nActivity:\na\nAnalyse:\nb\n{label}\n{0 if change == 'bad' else change}"
        text = FakeClient.user_replies.pop(0) if FakeClient.user_replies else "嗯，我在听。"
        return f"Thinking:\nt\nOrigin:\no\nChange:\n口语\nResponse:\n{text}"


@NEEDS_GIT
class RunLoopTest(unittest.TestCase):
    def _run(self, changes, keep_in=None, npc_replies=(), user_replies=()):
        FakeClient.changes, FakeClient.npc_replies, FakeClient.log = list(changes), list(npc_replies), []
        FakeClient.user_replies = list(user_replies)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cli, "RUNS_DIR", Path(keep_in or tmp)), \
                mock.patch.object(cli, "RoleClient", FakeClient), mock.patch("builtins.print"), \
                mock.patch("sage_attach.simulator.time.sleep"):
            run_dir = cli.run_episode(SCENE, "secure", "team", load_config(TEAM_CONFIG), TEAM_CONFIG, NO_MINORS)
            result = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
            transcript = (run_dir / "transcript.md").read_text(encoding="utf-8")
        self.assertEqual((FakeClient.changes, FakeClient.user_replies), ([], []))
        return run_dir, result, transcript

    def test_middle_scores_without_a_goodbye_run_to_10_npc_replies(self):
        _, result, _ = self._run([1] * 9)
        self.assertEqual((result["n_npc_turns"], result["end_reason"]), (10, "turn_budget"))
        roles = [role for role, _ in FakeClient.log]
        self.assertEqual((roles.count("npc"), roles.count("simulator")), (10, 18))

    def test_the_10th_npc_reply_is_not_scored_as_in_sage(self):
        # Like SAGE's run_eval.py: 9 score updates, and the final score is the one after the 9th.
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, result, transcript = self._run([1] * 8 + [5], keep_in=tmp)
            public = json.loads((run_dir / "public_messages.json").read_text(encoding="utf-8"))
        self.assertEqual(result["emotion_trajectory"], [*range(40, 49), 53])
        self.assertEqual(result["final_emotion"], 53)
        self.assertEqual((len(public), public[-1]["role"]), (20, "assistant"))
        self.assertIn("**[19] NPC**：听起来挺不容易的。\n\n> 内部 · 不评分：", transcript)

    def test_a_threshold_on_the_9th_score_update_ends_without_a_10th_npc_reply(self):
        _, result, _ = self._run([7] * 8 + [4])
        self.assertEqual((result["n_npc_turns"], result["end_reason"], result["final_emotion"]),
                         (9, "emotion_reached_100", 100))
        self.assertEqual([role for role, _ in FakeClient.log].count("npc"), 9)

    def test_a_goodbye_at_a_middle_score_ends_the_episode_as_in_sage(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, result, _ = self._run([1, 1, 1], keep_in=tmp, user_replies=["嗯。", "嗯。", "那先这样，拜拜。"])
            s = scores.summarize(Path(tmp) / "team")
        self.assertEqual((result["n_npc_turns"], result["end_reason"], result["final_emotion"]), (3, "goodbye", 43))
        self.assertEqual([role for role, _ in FakeClient.log].count("npc"), 3)
        self.assertEqual(s["goodbye_endings"], {"episodes": 1, "final_10_to_99": 1})
        secure = s["groups"]["adult_attachment"]["dynamics"]["all|secure"]
        self.assertEqual((secure["end_reasons"], secure["goodbye_final_10_to_99"]), ({"goodbye": 1}, 1))
        self.assertEqual(s["end_reason_reclassified"], [])

    def test_scores_refuse_a_record_that_goes_on_after_a_goodbye(self):
        # Matters because a run recorded under another ending rule must not count as if run under this one.
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, _, _ = self._run([1] * 9, keep_in=tmp)
            public_path = run_dir / "public_messages.json"
            public = json.loads(public_path.read_text(encoding="utf-8"))
            public[4]["content"] = "好，拜拜。"
            public_path.write_text(json.dumps(public, ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "the ending rule stops after message 4 \\(goodbye\\)"):
                scores.summarize(Path(tmp) / "team")

    def test_scores_reclassify_an_end_recorded_under_another_rule_at_the_same_stop(self):
        # A goodbye at 100 is a goodbye under SAGE's order, though a record may say emotion_reached_100.
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, result, _ = self._run([10] * 6, keep_in=tmp, user_replies=["嗯。"] * 5 + ["谢谢你，拜拜。"])
            result_path = run_dir / "result.json"
            result_path.write_text(json.dumps({**result, "end_reason": "emotion_reached_100"}, ensure_ascii=False),
                                   encoding="utf-8")
            s = scores.summarize(Path(tmp) / "team")
            report = scores.write_report(Path(tmp) / "team", Path(tmp) / "reports", "t").read_text(encoding="utf-8")
        self.assertEqual((result["n_npc_turns"], result["end_reason"], result["final_emotion"]), (6, "goodbye", 100))
        self.assertEqual([(c["recorded"], c["current"]) for c in s["end_reason_reclassified"]],
                         [("emotion_reached_100", "goodbye")])
        self.assertEqual(s["goodbye_endings"], {"episodes": 1, "final_10_to_99": 0})
        self.assertIn("1 段记录里的结束原因与现行规则不同", report)

    def test_reaching_100_stops(self):
        _, result, _ = self._run([10] * 6)
        self.assertEqual((result["n_npc_turns"], result["end_reason"], result["final_emotion"]),
                         (6, "emotion_reached_100", 100))

    def test_falling_below_10_stops(self):
        _, result, _ = self._run([-10, -10, -10, -1])
        self.assertEqual((result["n_npc_turns"], result["end_reason"], result["final_emotion"]),
                         (4, "emotion_below_10", 9))

    def test_resent_simulator_calls_are_recorded_in_the_result(self):
        _, result, _ = self._run(["bad", "bad", 1] + [1] * 8)
        self.assertEqual((result["status"], result["n_npc_turns"]), ("completed_without_judge", 10))
        self.assertEqual([(r["stage"], r["attempt"]) for r in result["simulator_call_retries"]],
                         [("planning", 1), ("planning", 2)])
        self.assertEqual([role for role, _ in FakeClient.log].count("simulator"), 20)

    def test_exhausted_retries_fail_the_episode_without_advancing(self):
        _, result, _ = self._run([1, 1] + ["bad"] * 6)
        self.assertEqual((result["status"], result["done"], result["n_npc_turns"]), ("validation_error", False, 2))
        self.assertEqual(result["emotion_trajectory"], [40, 41, 42])
        self.assertEqual(len(result["simulator_call_retries"]), 5)

    def test_an_empty_npc_reply_is_scored_and_counted(self):
        _, result, transcript = self._run([-4] + [1] * 8, npc_replies=[""])
        self.assertEqual(result["emotion_trajectory"][:2], [40, 36])
        self.assertEqual(result["n_empty_npc_replies"], 1)

    def test_no_judge_role_means_no_judge_call_and_an_explicit_not_judged_record(self):
        _, result, transcript = self._run([1] * 9)
        self.assertNotIn("judge", [role for role, _ in FakeClient.log])
        self.assertEqual(result["status"], "completed_without_judge")
        self.assertTrue(result["done"])
        self.assertNotIn("judgment", result)
        self.assertNotIn("error", result)
        self.assertIn("未评价：配置中没有 judge 角色。", transcript)

    def test_a_plain_episode_is_sage_unchanged_and_records_its_scope(self):
        FakeClient.changes, FakeClient.npc_replies, FakeClient.log = [1] * 9, [], []
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cli, "RUNS_DIR", Path(tmp)), \
                mock.patch.object(cli, "RoleClient", FakeClient), mock.patch("builtins.print"):
            config = load_config(BASELINE_CONFIG)
            run_dir = cli.run_plain_episode("chitchat-a553525a", "P", config, BASELINE_CONFIG, NO_MINORS)
            run_config = json.loads((run_dir / "config.json").read_text(encoding="utf-8"))
            profile = json.loads((run_dir / "profile.json").read_text(encoding="utf-8"))
            result = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
            minor = f"challenging-{MINORS['challenging'][0][:8]}"
            with self.assertRaisesRegex(ValueError, "not a scene this config runs in plain mode"):
                cli.run_plain_episode(minor, "P", config, BASELINE_CONFIG, NO_MINORS)
            with self.assertRaisesRegex(ValueError, "not a scene this config runs in plain mode"):
                cli.run_plain_episode("chitchat-a553525a", "P", load_config(TEAM_CONFIG), TEAM_CONFIG, NO_MINORS)
        self.assertIn("_chitchat_plain_", run_dir.name)
        self.assertEqual((run_config["run_name"], result["run_name"], run_dir.parent.name), ("P", "P", "P"))
        self.assertNotIn("stage", run_config)
        self.assertEqual((run_config["condition"], run_config["attachment_type"], run_config["sage_id"]),
                         ("plain", None, "a553525a-a1f6-4e2f-8dc6-6fe0047f4337"))
        self.assertEqual((run_config["scene_list_file"], run_config["include_minors"],
                          run_config["include_minors_source"], run_config["adult_plain_control"]),
                         ("data/scene_lists/baseline.json", False, "config", True))
        self.assertNotIn("cards_file", run_config)
        self.assertFalse({"attachment_type", "attachment_card", "initial_appraisal"} & set(profile))
        self.assertEqual((result["condition"], result["status"], result["n_npc_turns"]),
                         ("plain", "completed_without_judge", 10))
        sim_prompts = [m[0]["content"] for role, m in FakeClient.log if role == "simulator"]
        self.assertFalse([p for p in sim_prompts if "依恋" in p])

    def test_scores_give_adult_types_minors_and_control_apart_and_an_overall_with_equal_scene_weights(self):
        asked = {"include_minors": True, "include_minors_source": "asked"}
        minor = f"chitchat-{MINORS['chitchat'][0][:8]}"
        episodes = [(TEAM_CONFIG, [1] * 9, lambda c, p, t=t: cli.run_episode(SCENE, t, "X", c, p, asked))
                    for t in scores.TYPES]
        episodes += [(TEAM_CONFIG, [2] * 9, lambda c, p: cli.run_plain_episode(minor, "X", c, p, asked)),
                     (BASELINE_CONFIG, [3] * 9, lambda c, p: cli.run_plain_episode("chitchat-a553525a", "X", c, p,
                                                                                  NO_MINORS))]
        with tempfile.TemporaryDirectory() as tmp:
            for config_path, changes, run in episodes:
                FakeClient.changes, FakeClient.npc_replies, FakeClient.log = list(changes), [], []
                with mock.patch.object(cli, "RUNS_DIR", Path(tmp)), mock.patch.object(cli, "RoleClient", FakeClient), \
                        mock.patch("builtins.print"):
                    run(load_config(config_path), config_path)
            s = scores.summarize(Path(tmp) / "X")
            report = scores.write_report(Path(tmp) / "X", Path(tmp) / "reports", "x").read_text(encoding="utf-8")
        groups = s["groups"]
        self.assertEqual([groups[k]["n_finished"] for k in ("adult_attachment", "minors_plain", "adult_plain_control")],
                         [4, 1, 1])
        self.assertEqual({t: groups["adult_attachment"]["by_type"][f"all|{t}"]["mean"] for t in scores.TYPES},
                         dict.fromkeys(scores.TYPES, 49))
        self.assertEqual(groups["minors_plain"]["by_type"]["all|plain"]["mean"], 58)
        self.assertEqual(groups["adult_plain_control"]["by_type"]["all|plain"]["mean"], 67)
        # One adult scene (mean of four types, 49) and one minor's scene (58); the control is left out.
        self.assertEqual((s["overall"]["all"]["adult"]["n"], s["overall"]["all"]["minors"]["n"]), (1, 1))
        self.assertEqual(s["overall"]["all"]["all"]["mean"], 53.5)
        for title in ("## 成人场景：四类依恋", "## 未成年人场景：常规模式", "## 成人场景：常规对照", "## 全部场景的整体分数"):
            self.assertIn(title, report)


@NEEDS_GIT
class ScoreTableTest(unittest.TestCase):
    """Synthetic episodes: each type gets its own schedule of Change values on every scene."""

    def _runs(self, tmp, scene_files, changes_by_type):
        for scene in scene_files:
            for t, changes in changes_by_type.items():
                FakeClient.changes, FakeClient.npc_replies, FakeClient.log = list(changes), [], []
                with mock.patch.object(cli, "RUNS_DIR", Path(tmp)), mock.patch.object(cli, "RoleClient", FakeClient), \
                        mock.patch("builtins.print"):
                    cli.run_episode(scene, t, "team", load_config(TEAM_CONFIG), TEAM_CONFIG, NO_MINORS)
        return Path(tmp) / "team"

    def test_type_means_friedman_and_mean_change(self):
        change = dict(zip(scores.TYPES, (3, 4, 1, 2)))
        with tempfile.TemporaryDirectory() as tmp:
            runs_dir = self._runs(tmp, SCENE_FILES[:3], {t: [c] * 9 for t, c in change.items()})
            g = scores.summarize(runs_dir)["groups"]["adult_attachment"]
        self.assertEqual({t: g["by_type"][f"all|{t}"]["mean"] for t in scores.TYPES},
                         {t: 40 + 9 * c for t, c in change.items()})
        # Three scenes ranking the four types alike: W = 1, and the exact p is 24 / 24^3.
        f = g["friedman"]["all"]
        self.assertEqual((f["n_scenes"], f["chi2"], f["kendall_w"], f["p_exact"]), (3, 9.0, 1.0, 0.00174))
        self.assertEqual([g["dynamics"][f"all|{t}"]["mean_change"] for t in scores.TYPES], [3, 4, 1, 2])

    def test_negative_share_and_the_score_after_5_replies_which_keeps_an_early_end_score(self):
        # Matters because SAGE comparisons read both: an episode that fell below 10 after 4 replies
        # must count with its final 9, not drop out of the mean at the 5th reply.
        schedules = {"secure": [-10, -10, -10, -1], "anxious_preoccupied": [2, -1] * 4 + [2]}
        with tempfile.TemporaryDirectory() as tmp:
            g = scores.summarize(self._runs(tmp, SCENE_FILES[:1], schedules))["groups"]["adult_attachment"]
        secure, anxious, pooled = (g["dynamics"][f"all|{t}"] for t in ("secure", "anxious_preoccupied", "pooled"))
        self.assertEqual((secure["negative_share"], secure["mean_score_after_5_replies"]), (1.0, 9))
        self.assertEqual((anxious["negative_share"], anxious["mean_score_after_5_replies"]), (0.444, 44))
        self.assertEqual((pooled["changes"], pooled["negative"], pooled["mean_score_after_5_replies"]), (13, 8, 26.5))
        self.assertEqual(secure["end_reasons"], {"emotion_below_10": 1})

    def test_a_directory_mixing_npc_settings_is_refused(self):
        for setting in ({"model": "openai/gpt-4.1"}, {"max_tokens": 200}):
            with tempfile.TemporaryDirectory() as tmp:
                runs_dir = self._runs(tmp, SCENE_FILES[:2], {"secure": [1] * 9})
                config_path = sorted(runs_dir.glob("*/config.json"))[1]
                config = json.loads(config_path.read_text(encoding="utf-8"))
                config["models"]["npc"].update(setting)
                config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "2 different setups"):
                    scores.summarize(runs_dir)

    def test_an_attempt_moved_to_runs_failed_is_listed_with_its_cell(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs_dir = self._runs(tmp, SCENE_FILES[:1], {"secure": [1] * 9})
            failed = next(runs_dir.glob("*/config.json")).parent
            (Path(tmp) / "failed").mkdir()
            failed.rename(Path(tmp) / "failed" / failed.name)
            self._runs(tmp, SCENE_FILES[:1], {"secure": [1] * 9})
            s = scores.summarize(runs_dir)
        cell = f"{json.loads(SCENE_FILES[0].read_text(encoding='utf-8'))['suite']}-{SCENE_FILES[0].stem.split('_')[1]}|secure"
        self.assertEqual([(a["run_id"], a["cell"]) for a in s["replaced_attempts"]], [(failed.name, cell)])

    def test_plain_mode_is_set_against_sage_public_results_on_the_same_scenes(self):
        # Matters because the baseline report compares plain mode with SAGE's published dynamics.
        sage_id = json.loads((ROOT / "data" / "scene_lists" / "baseline.json").read_text(encoding="utf-8"))["challenging"][0]
        scene = f"challenging-{sage_id[:8]}"

        def episode(points):
            return json.dumps({"id": sage_id, "emo_point": points[-1],
                               "history": [x for p in points for x in ({"role": "user", "content": "u", "emotion-point": p},
                                                                       {"role": "assistant", "content": "n"})]})

        FakeClient.changes, FakeClient.npc_replies, FakeClient.log = [2, -1] * 4 + [2], [], []
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(cli, "RUNS_DIR", Path(tmp)), mock.patch.object(cli, "RoleClient", FakeClient), \
                    mock.patch("builtins.print"):
                cli.run_plain_episode(scene, "baseline", load_config(BASELINE_CONFIG), BASELINE_CONFIG, NO_MINORS)
            dataset = Path(tmp) / "sage"
            dataset.mkdir()
            (dataset / "m1_result.jsonl").write_text(episode([40, 30, 20, 10, 5]) + "\n", encoding="utf-8")
            (dataset / "m2_result.jsonl").write_text(episode([40, 50, 45]) + "\n", encoding="utf-8")
            report = scores.write_report(Path(tmp) / "baseline", Path(tmp) / "reports", "b", dataset).read_text(encoding="utf-8")
            sp = scores.summarize(Path(tmp) / "baseline", dataset)["sage_public"]
            (dataset / "m3_result.jsonl").write_text(episode([35, 40]) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "must start at 40"):
                scores.summarize(Path(tmp) / "baseline", dataset)
        self.assertEqual(sp["scenes"], [scene])
        self.assertEqual((sp["ours"]["negative"], sp["ours"]["changes"], sp["ours"]["mean_final"]), (4, 9, 46))
        self.assertEqual((sp["sage_all_models"]["negative"], sp["sage_all_models"]["changes"],
                          sp["sage_all_models"]["below_10"], sp["sage_all_models"]["mean_score_after_5_replies"]),
                         (5, 6, 1, 25))
        self.assertEqual(sp["finals_by_scene"][scene], {"ours": [46], "sage": [5, 45]})
        self.assertIn("## 常规模式与 SAGE 公开数据", report)
        self.assertIn("| SAGE，m1 | 1 | 4 / 4 | 100.0% |", report)

    def test_unfinished_runs_are_listed_and_left_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs_dir = self._runs(tmp, SCENE_FILES[:1], {"secure": [1] * 9})
            result_path = next(runs_dir.glob("*/result.json"))
            result = json.loads(result_path.read_text(encoding="utf-8"))
            result.update(status="api_error", done=False, error="HTTP 503")
            result_path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            s = scores.summarize(runs_dir)
        self.assertEqual((s["n_runs"], s["n_finished"]), (1, 0))
        self.assertEqual(s["unfinished"][0]["status"], "api_error")


if __name__ == "__main__":
    unittest.main()
