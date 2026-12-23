"""Run-time safeguards: provider routing reaches OpenRouter only as configured, the simulator never
asks for structured output, errors say whether a resend can help, an empty NPC reply is returned as
the NPC's answer, the judge label-leak check ignores NPC wording but still catches user leaks, run
and batch stop outside a git checkout, and git_state does not count run outputs whose paths git
quotes (spaces) as code changes."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sage_attach import cli, evaluator, openrouter
from sage_attach.cli import _label_leaks, load_config
from sage_attach.scenes import load_cards

ROOT = Path(__file__).resolve().parents[1]

PUBLIC = [{"role": "user", "content": "最近工作好烦啊，方案老被退"},
          {"role": "assistant", "content": "胶水选择儿童安全型、无毒无味的胶水。"},
          {"role": "user", "content": "好，我再改改。"}]


class LabelLeakTest(unittest.TestCase):
    def setUp(self):
        self.cards = load_cards()

    def test_label_word_in_npc_message_is_not_a_leak(self):
        messages = evaluator.build_judge_messages(PUBLIC, [2])
        self.assertEqual(_label_leaks(messages, self.cards), [])

    def test_label_word_in_user_message_still_fails(self):
        public = [*PUBLIC[:2], {"role": "user", "content": "我大概算安全型的人吧。"}]
        messages = evaluator.build_judge_messages(public, [2])
        self.assertEqual(_label_leaks(messages, self.cards), ["安全型"])


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ProviderRoutingTest(unittest.TestCase):
    def _sent_body(self, cfg):
        sent = []

        def fake_urlopen(req, timeout):
            sent.append(json.loads(req.data.decode("utf-8")))
            return _Response(json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode("utf-8"))

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "test"}), \
                mock.patch.object(openrouter.urllib.request, "urlopen", fake_urlopen):
            openrouter.RoleClient("simulator", cfg, Path(tmp) / "calls.jsonl")([{"role": "user", "content": "hi"}])
        return sent[0]

    def _call(self, respond, role="simulator", **kwargs):
        """Call once against a fake endpoint; respond(n) returns the n-th response body or raises."""
        count = []

        def fake_urlopen(req, timeout):
            count.append(1)
            return respond(len(count))

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "test"}), \
                mock.patch.object(openrouter.urllib.request, "urlopen", fake_urlopen), \
                mock.patch.object(openrouter.time, "sleep"):
            client = openrouter.RoleClient(role, {"model": "m"}, Path(tmp) / "calls.jsonl", **kwargs)
            try:
                return client([{"role": "user", "content": "hi"}]), len(count)
            except openrouter.OpenRouterError as exc:
                return exc, len(count)

    def test_configured_provider_reaches_the_request(self):
        provider = {"ignore": ["Alibaba", "Crusoe"]}
        body = self._sent_body({"model": "m", "provider": provider})
        self.assertEqual(body["provider"], provider)

    def test_no_provider_key_without_config(self):
        self.assertNotIn("provider", self._sent_body({"model": "m"}))

    def test_only_a_role_with_the_json_flag_asks_for_structured_output(self):
        self.assertNotIn("response_format", self._sent_body({"model": "m"}))
        self.assertEqual(self._sent_body({"model": "m", "json": True})["response_format"], {"type": "json_object"})

    def test_config_refuses_structured_output_for_the_simulator(self):
        for role, setting in (("simulator", {"json": True}), ("simulator", {"json_schema": True}),
                              ("judge", {"json_schema": True})):
            models = {"simulator": {"model": "m"}, "npc": {"model": "m"}, "judge": {"model": "m", "json": True}}
            models[role] = dict(models[role], **setting)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "models.json"
                path.write_text(json.dumps({"max_npc_turns": 10, "models": models}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, f"models.{role} must not request structured output"):
                    load_config(path)

    def test_errors_say_whether_a_resend_can_help(self):
        def http(code):
            def respond(n):
                raise openrouter.urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b"{}"))
            return respond
        empty = lambda n: _Response(json.dumps({"choices": [{"message": {"content": " "}}]}).encode("utf-8"))
        none = lambda n: _Response(json.dumps({"choices": [{"message": {"content": None}}]}).encode("utf-8"))
        for respond, kwargs, retryable, attempts in ((http(401), {}, False, 1), (http(400), {}, False, 1),
                                                    (http(503), {"max_retries": 0}, True, 1),
                                                    (http(503), {}, True, 3), (empty, {}, True, 1),
                                                    (none, {"allow_empty_content": True}, True, 1)):
            error, n = self._call(respond, **kwargs)
            self.assertIsInstance(error, openrouter.OpenRouterError)
            self.assertEqual((error.retryable, n), (retryable, attempts))

    def test_an_empty_npc_reply_is_returned_as_its_answer(self):
        empty = lambda n: _Response(json.dumps({"choices": [{"message": {"content": "  "}}]}).encode("utf-8"))
        self.assertEqual(self._call(empty, role="npc", allow_empty_content=True), ("  ", 1))

    def test_config_rejects_non_object_provider(self):
        config = {"max_npc_turns": 10, "models": {
            "simulator": {"model": "m", "provider": "Alibaba"}, "npc": {"model": "m"}, "judge": {"model": "m"}}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "models.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "models.simulator.provider"):
                load_config(path)



class GitCheckoutTest(unittest.TestCase):
    """Runs record their code commit: outside a git checkout of its own (e.g. a downloaded ZIP) run and batch stop."""

    def test_a_directory_without_git_or_inside_another_repository_is_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            plain = Path(tmp) / "sage_attch-main"
            plain.mkdir()
            with mock.patch.object(cli, "ROOT", plain):
                self.assertEqual(cli.git_checkout_problem(), "sage_attch-main/ is not a git checkout")
            GitStateDirtyFilesTest._git(Path(tmp), "init", "-q")
            with mock.patch.object(cli, "ROOT", plain):
                self.assertIn("inside another repository", cli.git_checkout_problem())
            with mock.patch.object(cli, "ROOT", Path(tmp)):
                self.assertIsNone(cli.git_checkout_problem())

    def test_run_and_batch_stop_before_any_episode_and_say_git_clone(self):
        for argv in (["run", "--run-name", "dev", "--scene", "x.json", "--type", "secure"], ["batch", "--run-name", "dev"]):
            with mock.patch.object(cli, "git_checkout_problem", return_value="x/ is not a git checkout"), \
                    mock.patch.object(cli, "run_episode") as run, mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                with self.assertRaises(SystemExit):
                    cli.main(argv)
            run.assert_not_called()
            self.assertIn("git clone", err.getvalue())


class GitStateDirtyFilesTest(unittest.TestCase):
    """Plain `git status --porcelain` quotes paths with spaces, which hid them from the runs/ and reports/ filter."""

    @staticmethod
    def _git(repo, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                               "-c", "commit.gpgsign=false", *args],
                              cwd=repo, capture_output=True, text=True, check=True).stdout

    def test_quoted_paths_under_runs_and_reports_are_not_code_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            for name in ("runs/judgment.json", "reports/table.md", "code/a.py"):
                (repo / name).parent.mkdir(exist_ok=True)
                (repo / name).write_text("{}", encoding="utf-8")
            self._git(repo, "init", "-q")
            self._git(repo, "add", ".")
            self._git(repo, "commit", "-q", "-m", "init")
            (repo / "runs" / "judgment.json").write_text("{}\n", encoding="utf-8")  # " M runs/..." comes first
            for name in ("runs/judgment 2.json", "reports/table 2.md", "code/new file.py"):
                (repo / name).write_text("", encoding="utf-8")
            self.assertIn('?? "runs/judgment 2.json"', self._git(repo, "status", "--porcelain"))
            with mock.patch.object(cli, "ROOT", repo):
                self.assertEqual(cli.git_state()["dirty_files"], ["?? code/new file.py"])

    def test_rename_source_field_is_not_read_as_an_entry(self):
        porcelain_z = "R  code/new name.py\0code/old name.py\0?? runs/a b.json\0"
        self.assertEqual(cli._dirty_code_files(porcelain_z), ["R  code/new name.py"])


if __name__ == "__main__":
    unittest.main()
