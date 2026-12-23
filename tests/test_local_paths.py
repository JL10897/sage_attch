"""Run records go into a public repository (D13): a failure's error and traceback must not carry
absolute paths or the local user name. Repository files appear relative to its root, Python's own
files under <python>/."""

import getpass
import json
import sysconfig
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sage_attach import cli
from sage_attach.cli import load_config
from sage_attach.local_paths import strip_local_paths
from sage_attach.scenes import ROOT

CONFIG = ROOT / "config" / "models_team.json"
# Episodes record the code commit they ran, which needs a git checkout (not a downloaded ZIP).
NOT_A_GIT_CHECKOUT = cli.git_checkout_problem()
NEEDS_GIT = unittest.skipIf(NOT_A_GIT_CHECKOUT, f"runs an episode, which needs a git clone: {NOT_A_GIT_CHECKOUT}")


class StripLocalPathsTest(unittest.TestCase):
    def test_repository_python_and_home_prefixes(self):
        stdlib = sysconfig.get_paths()["stdlib"]
        text = (f'File "{ROOT}/sage_attach/cli.py", line 1\n'
                f'File "{stdlib}/json/decoder.py", line 2\n'
                f'File "{Path.home()}/elsewhere/x.py", line 3')
        self.assertEqual(strip_local_paths(text), 'File "sage_attach/cli.py", line 1\n'
                                                  'File "<python>/json/decoder.py", line 2\n'
                                                  'File "<home>/elsewhere/x.py", line 3')


class _MalformedSimulator:
    """The simulator's output fails inside the standard library's JSON decoder."""

    def __init__(self, role, cfg, log_path, **kwargs):
        self.role = role

    def __call__(self, messages):
        if self.role == "npc":
            return "嗯，我在听。"
        return json.loads("{not json")


@NEEDS_GIT
class FailureRecordTest(unittest.TestCase):
    def test_failed_episode_record_has_no_local_paths_or_user_name(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cli, "RUNS_DIR", Path(tmp)), \
                mock.patch.object(cli, "RoleClient", _MalformedSimulator), mock.patch("builtins.print"):
            run_dir = cli.run_episode(ROOT / "data" / "scenes" / "chitchat_a553525a.json", "secure", "dev",
                                      load_config(CONFIG), CONFIG, {"include_minors": None, "include_minors_source": None})
            saved = {p.name: p.read_text(encoding="utf-8") for p in run_dir.iterdir()}
        result = json.loads(saved["result.json"])
        self.assertEqual(result["status"], "parse_error")
        self.assertIn('File "sage_attach/cli.py"', result["traceback"])
        self.assertIn('File "<python>/json/', result["traceback"])
        for name, text in saved.items():
            for local in (str(ROOT), str(Path.home()), getpass.getuser(), tmp):
                self.assertNotIn(local, text, (name, local))


if __name__ == "__main__":
    unittest.main()
