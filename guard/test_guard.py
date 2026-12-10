#!/usr/bin/env python3
"""Tests for guard-bash.py. Runs under pytest or plain `python3 test_guard.py`.

The guard is invoked as a subprocess, exactly like the real hook: JSON on stdin,
exit code as verdict (2 = blocked, 0 = allowed). The machine identity is faked with
GUARD_HOSTNAME and the config with the example file, so the tests need no setup
and pass in any clean folder.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD = os.path.join(HERE, "guard-bash.py")
CONFIG = os.path.join(HERE, "guard.config.example.json")  # primary_host = buildbox

REPO = "/Volumes/work-share/repo"

# (description, command, expected exit, extra kwargs)
CASES = [
    # ssh-to-self (we are ON the primary host)
    ("ssh to own hostname", "ssh buildbox 'ls -la'", 2, {"host": "buildbox"}),
    ("ssh to own alias", "ssh buildbox.example uptime", 2, {"host": "buildbox"}),
    ("ssh to another host passes", "ssh otherbox 'ls -la'", 0, {"host": "buildbox"}),
    ("ssh to primary from a laptop passes", "ssh buildbox 'ls -la'", 0, {"host": "laptop"}),
    ("here-string is not ssh", 'grep foo <<< "barfoo"', 0, {"host": "buildbox"}),

    # sleep
    ("sleep 60", "sleep 60", 2, {}),
    ("sleep after a command", "docker restart x && sleep 45", 2, {}),
    ("sleep 2m", "sleep 2m", 2, {}),
    ("long sleep inside ssh", "ssh otherbox 'sleep 20; nvidia-smi'", 2, {}),
    ("sleep 5 passes", "sleep 5", 0, {}),
    ("sleep 0.5 passes", "sleep 0.5", 0, {}),
    ("sleep 2 in a poll loop passes", "until systemctl is-active x; do sleep 2; done", 0, {}),
    ("long sleep in background passes", "sleep 60; echo done", 0, {"background": True}),

    # du on network shares
    ("du share root", "du -sh /mnt/nas", 2, {}),
    ("du volume root piped", "du -h /volume1 | sort", 2, {}),
    ("du with depth passes", "du -d1 /mnt/nas/Docs", 0, {}),
    ("du deep subpath passes", "du -sh /volume1/data/projects/app", 0, {}),
    ("df passes", "df -h /mnt/nas", 0, {}),

    # nohup / trailing & over ssh to the primary host
    ("nohup over ssh", "ssh buildbox 'nohup ./run.sh'", 2, {"host": "laptop"}),
    ("trailing & over ssh", "ssh buildbox './long-task.sh &'", 2, {"host": "laptop"}),
    ("local runner passes", 'runjob build "make all"', 0, {"host": "buildbox"}),
    ("local nohup passes", "nohup ./local.sh &", 0, {"host": "buildbox"}),

    # rm -rf on mount roots
    ("rm -rf under /mnt", "rm -rf /mnt/nas-data", 2, {}),
    ("umount then rm -rf", "umount /mnt/share && rm -rf /mnt/share", 2, {}),
    ("rm -r under /media", "rm -r /media/usb/old", 2, {}),
    ("rm -rf volume share", "rm -rf /volume1/data", 2, {}),
    ("rm -rf with the guard passes",
     "mountpoint -q /mnt/share && { echo MOUNTED-ABORT; exit 1; }; rm -rf /mnt/share", 0, {}),
    ("rmdir passes", "rmdir /mnt/share", 0, {}),
    ("rm -rf in /tmp passes", "rm -rf /tmp/build", 0, {}),
    ("rm -rf relative passes", "rm -rf ./build", 0, {}),
    ("plain rm of a file on a mount passes", "rm /mnt/share/file.txt", 0, {}),

    # clean commands
    ("git status local", "git status --short", 0, {}),
    ("find with delete", "find . -name '._*' -delete", 0, {}),
]

# git writes from a machine that only sees the repo through a network mount
GIT_CASES = [
    ("commit on the mounted repo", "git add -- a.md && git commit -m x -- a.md", REPO, 2),
    ("push on the mounted repo", "git push origin HEAD:main", REPO + "/sub", 2),
    ("git -C into the mounted repo", "git -C /Volumes/work-share/repo commit -m x", "/Users/me", 2),
    ("cd then merge", "cd /Volumes/work-share/repo && git merge origin/main", "/tmp", 2),
    ("status is read-only", "git status --short -- a.md", REPO, 0),
    ("log and diff are read-only", "git log -n 3 -- a.md; git diff -- a.md", REPO, 0),
    ("commit over ssh on the primary host",
     "ssh buildbox 'cd /srv/repo && git commit -m x -- a.md && git push origin HEAD:main'", REPO, 0),
    ("commit in an unrelated repo", "git commit -m x", "/Users/me/other-repo", 0),
]


def write_config(**overrides):
    """A throwaway config file whose primary host is set from the overrides, so the
    tests never depend on a machine-specific guard.config.json."""
    cfg = {
        "primary_host": "buildbox",
        "primary_aliases": ["buildbox.lan"],
        "network_repo_markers": [],
    }
    cfg.update(overrides)
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(cfg, f)
    f.close()
    return f.name


def run_guard(command, background=False, cwd=None, host="laptop", config=CONFIG, tool="Bash",
              extra_env=None):
    ti = {"command": command}
    if background:
        ti["run_in_background"] = True
    data = {"tool_name": tool, "tool_input": ti}
    if cwd:
        data["cwd"] = cwd
    env = dict(os.environ, GUARD_CONFIG=config, GUARD_HOSTNAME=host)
    for k in ("GUARD_PRIMARY_HOST", "GUARD_PRIMARY_ALIASES", "GUARD_NETWORK_REPO_MARKERS"):
        env.pop(k, None)
    env.update(extra_env or {})
    p = subprocess.run([sys.executable, GUARD], input=json.dumps(data), capture_output=True, text=True, env=env)
    return p.returncode, p.stderr


class GuardTests(unittest.TestCase):
    def test_commands(self):
        for desc, cmd, want, kw in CASES:
            with self.subTest(desc):
                code, err = run_guard(cmd, **kw)
                self.assertEqual(code, want, "%s | %s" % (cmd, err.strip()))

    def test_git_writes_on_network_mount(self):
        for desc, cmd, cwd, want in GIT_CASES:
            with self.subTest(desc):
                code, err = run_guard(cmd, cwd=cwd, host="laptop")
                self.assertEqual(code, want, "%s | %s" % (cmd, err.strip()))

    def test_git_writes_on_the_primary_host_pass(self):
        code, _ = run_guard("git commit -m x -- a.md", cwd=REPO, host="buildbox")
        self.assertEqual(code, 0)

    def test_block_message_names_the_rule(self):
        code, err = run_guard("sleep 60")
        self.assertEqual(code, 2)
        self.assertIn("sleep-long", err)

    def test_other_tools_pass(self):
        code, _ = run_guard("sleep 60", tool="Read")
        self.assertEqual(code, 0)

    def test_fails_open(self):
        for junk in ("", "{not-json"):
            with self.subTest(junk):
                p = subprocess.run([sys.executable, GUARD], input=junk, capture_output=True, text=True)
                self.assertEqual(p.returncode, 0)

    def test_nohup_or_trailing_ampersand_over_ssh(self):
        """nohup / trailing & over ssh to the primary host is blocked, elsewhere it passes."""
        cases = [
            ("ssh buildbox 'nohup ./run.sh'", 2),
            ("ssh buildbox './long-task.sh &'", 2),
            ("ssh buildbox.lan 'nohup ./run.sh'", 2),          # alias counts as primary
            ("ssh otherbox 'nohup ./run.sh'", 0),              # another host
            ("ssh otherbox './long-task.sh &'", 0),            # another host
            ("ssh buildbox 'cd /x && ls'", 0),                 # no backgrounding at all
        ]
        for cmd, want in cases:
            with self.subTest(cmd):
                code, err = run_guard(cmd, host="laptop")
                self.assertEqual(code, want, "%s | %s" % (cmd, err.strip()))
                if want == 2:
                    self.assertIn("nohup-ssh", err)

    def test_ampersand_inside_the_quoted_remote_command(self):
        """A trailing & inside the remote command's quotes is seen (it is not treated
        as ordinary text that hides the backgrounding) and blocked. Shapes where the
        & is not trailing, or goes to another host, pass."""
        cases = [
            # blocked: the remote command ends in & (inside the quotes)
            ("ssh buildbox 'cd /x && ./x.sh > /tmp/log 2>&1 &'", 2),
            ("ssh buildbox './long-task.sh &'", 2),
            ("ssh buildbox 'cd /x && sudo nohup ./a.sh > log 2>&1'", 2),  # nohup as the order, behind prefixes
            # passed: the & is not a trailing background operator, or is not the primary
            ("ssh buildbox 'a.sh & b.sh & wait'", 0),
            ("ssh buildbox './x.sh & echo launched'", 0),
            # the home version blocks the & even inside a for loop: every
            # iteration's background job dies with its ssh
            ("for h in a b; do ssh buildbox './x.sh &'; done", 2),
            ("ssh buildbox 'grep \"a & b\" f.txt'", 0),
            ("ssh buildbox 'curl -s \"http://x/?a=1&b=2\"'", 0),
            ("ssh otherbox './x.sh &'", 0),
        ]
        for cmd, want in cases:
            with self.subTest(cmd):
                code, err = run_guard(cmd, host="laptop")
                self.assertEqual(code, want, "%s | %s" % (cmd, err.strip()))

    def test_rm_rf_under_mount_roots(self):
        """Recursive rm under /mnt, /media or /volume* is blocked without a
        mountpoint check in the same command and passes with one."""
        cases = [
            ("rm -rf /mnt/data", 2),
            ("rm -r /media/usb/old", 2),
            ("sudo rm -rf /volume1/data", 2),
            ("rm -rf -- /mnt/share/", 2),
            ("mountpoint -q /mnt/share && rm -rf /mnt/share", 0),
            ("ssh buildbox 'mountpoint -q /mnt/data || rm -rf /mnt/data'", 0),
            ("rmdir /mnt/share", 0),
            ("rm -rf /srv/data", 0),
            # the quoted rm travels inside an ssh: it must still reach the analyzer
            ("ssh buildbox 'rm -rf /mnt/x'", 2),
            ("ssh otherbox 'rm -rf /mnt/x'", 0),  # not an ssh to a mount here
            ("ssh buildbox 'ssh nas \"rm -rf /volume1/x\"'", 2),  # nested
        ]
        for cmd, want in cases:
            with self.subTest(cmd):
                code, err = run_guard(cmd, host="laptop")
                self.assertEqual(code, want, "%s | %s" % (cmd, err.strip()))

    def test_ssh_nohup_amp_rm_divergences(self):
        """Three shapes the home version resolves and a naive port gets wrong:
        nohup as a word (not the order) must pass, a trailing & INSIDE the quoted
        remote command must be seen (even with redirections), and a recursive rm
        under a mount root inside an ssh must reach the analyzer."""
        cases = [
            # nohup as a word, not as the order: searching for the text is fine
            ('ssh buildbox \'rg -n "nohup" .\'', 0),
            ("ssh buildbox 'grep -l nohup /srv/scripts/*.sh'", 0),
            ("ssh buildbox 'cat nohup-notes.txt'", 0),
            # nohup still fires as an order (with the usual prefixes)
            ("ssh buildbox 'nohup ./run.sh'", 2),
            ("ssh buildbox 'cd /x && sudo nohup ./a.sh > log 2>&1'", 2),
            # a trailing & inside the quotes, with or without redirections
            ("ssh buildbox './long.sh &'", 2),
            ("ssh buildbox './long.sh > log 2>&1 &'", 2),
            ("ssh buildbox 'cd /x && ./x.sh > /tmp/log 2>&1 &'", 2),
            # the & is ordinary text or not trailing: passes
            ("ssh buildbox 'grep \"a & b\" f.txt'", 0),
            ("ssh buildbox './x.sh & echo launched'", 0),
            # recursive rm under a mount root, inside the ssh
            ("ssh buildbox 'rm -rf /mnt/x'", 2),
            ("ssh buildbox 'mountpoint -q /mnt/x && rm -rf /mnt/x'", 0),
            ("ssh otherbox 'rm -rf /mnt/x'", 0),
        ]
        for cmd, want in cases:
            with self.subTest(cmd):
                code, err = run_guard(cmd, host="laptop")
                self.assertEqual(code, want, "%s | %s" % (cmd, err.strip()))

    def test_primary_host_comes_from_config_not_from_the_code(self):
        """With a throwaway config or env vars naming a different primary host, the
        guard blocks ssh-to-self there and treats the built-in name as an ordinary
        host. Machine state must not leak in."""
        cfg = write_config(primary_host="tower", primary_aliases=["tower.lan"])
        try:
            code, _ = run_guard("ssh tower ls", host="tower", config=cfg)
            self.assertEqual(code, 2, "ssh-to-self must fire on the configured primary host")
            code, err = run_guard("ssh tower 'nohup ./x.sh'", host="laptop", config=cfg)
            self.assertEqual(code, 2, "nohup-ssh must follow the configured primary host")
            self.assertIn("nohup-ssh", err)
            code, _ = run_guard("ssh buildbox ls", host="laptop", config=cfg)
            self.assertEqual(code, 0, "a host absent from the config is just a host")
        finally:
            os.unlink(cfg)
        # the same via environment variables, no config file at all
        code, err = run_guard("ssh tower 'nohup ./x.sh'", host="laptop",
                              config="/nonexistent.json",
                              extra_env={"GUARD_PRIMARY_HOST": "tower",
                                         "GUARD_PRIMARY_ALIASES": "tower.lan"})
        self.assertEqual(code, 2, "GUARD_PRIMARY_HOST must configure the rule")
        self.assertIn("nohup-ssh", err)

    def test_broken_config_falls_back_to_defaults(self):
        code, _ = run_guard("sleep 60", config="/nonexistent.json")
        self.assertEqual(code, 2)  # rules that need no config still work
        code, _ = run_guard("ssh buildbox ls", config="/nonexistent.json", host="buildbox")
        self.assertEqual(code, 0)  # host-aware rules are off without a primary host


if __name__ == "__main__":
    unittest.main(verbosity=2)
