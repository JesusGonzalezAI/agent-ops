"""Tests for install.py using a throwaway HOME. Runs under pytest or `python3 test_install.py`."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
INSTALL = os.path.join(HERE, "install.py")


def run(home, *args):
    env = dict(os.environ, HOME=home)
    return subprocess.run([sys.executable, INSTALL, *args], capture_output=True, text=True, env=env)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        pi = os.path.join(self.home, ".pi", "agent")
        os.makedirs(pi)
        json.dump({"providers": {"other": {}}}, open(os.path.join(pi, "models.json"), "w"))
        json.dump({"enabledModels": ["other/*"]}, open(os.path.join(pi, "settings.json"), "w"))
        self.pi = pi

    def tearDown(self):
        self.tmp.cleanup()

    def test_dry_run_changes_nothing(self):
        p = run(self.home)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("DRY RUN", p.stdout)
        self.assertNotIn("llamacpp-tiny", open(os.path.join(self.pi, "models.json")).read())
        self.assertFalse(os.path.exists(os.path.join(self.pi, "extensions")))

    def test_apply_is_correct_and_idempotent(self):
        p = run(self.home, "--apply", "--base-url", "http://example.test:9000/v1")
        self.assertEqual(p.returncode, 0, p.stderr)
        models = json.load(open(os.path.join(self.pi, "models.json")))
        self.assertEqual(models["providers"]["llamacpp-tiny"]["baseUrl"], "http://example.test:9000/v1")
        self.assertIn("other", models["providers"])  # existing providers are kept
        settings = json.load(open(os.path.join(self.pi, "settings.json")))
        self.assertEqual(settings["enabledModels"], ["other/*", "llamacpp-tiny/*"])
        for name in ("fast-compaction.ts", "fast-triage.ts"):
            link = os.path.join(self.pi, "extensions", name)
            self.assertEqual(os.readlink(link), os.path.join(HERE, name))
        again = run(self.home, "--apply", "--base-url", "http://example.test:9000/v1")
        self.assertIn("already up to date", again.stdout)
        self.assertEqual(json.load(open(os.path.join(self.pi, "settings.json")))["enabledModels"].count("llamacpp-tiny/*"), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
