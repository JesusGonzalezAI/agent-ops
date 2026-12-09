#!/usr/bin/env python3
"""
guard-bash.py - a PreToolUse hook for Claude Code that blocks risky shell commands.

It turns rules that live in prose (CLAUDE.md, runbooks) into a mechanism the agent
cannot forget. Claude Code sends the tool call as JSON on stdin; if the Bash command
matches a forbidden pattern the hook exits 2 and writes the reason to stderr, which
blocks the call and shows the reason to the agent. Anything else exits 0.

CRITICAL RULE: it fails OPEN. A bug in the guard must never block legitimate work,
so the whole body is wrapped in try/except with exit 0 as the default.

Rules
  1. ssh-to-self        ssh to the machine you are already on (needs primary_host)
  2. sleep-long         foreground sleep longer than N seconds (default 5)
  3. du-global-nas      du over a network share root without bounding the depth
  4. nohup-ssh          nohup or trailing & over ssh (use a durable runner such as runjob)
  5. git-write-on-mount git that writes, run from a machine that sees the repo through a
                        network mount (the cached .git makes commits land on a stale branch)
  6. rm-rf-mount        recursive rm under /mnt, /media or /volume* without a
                        `mountpoint -q` check in the same command

Configuration (no machine names, paths or IPs live in this file)
  JSON file: $GUARD_CONFIG, else guard.config.json next to this script, else defaults.
  See guard.config.example.json. Environment overrides:
    GUARD_PRIMARY_HOST             hostname of the machine where work should run
    GUARD_PRIMARY_ALIASES          comma list of other names or IPs of that machine
    GUARD_NETWORK_REPO_MARKERS     comma list of path fragments that mean "repo seen through a network mount"
    GUARD_HOSTNAME                 pretend this is the local hostname (used by the tests)
Rules 1, 4 and 5 are disabled while primary_host is empty; rule 5 also needs markers.
"""
import json
import os
import re
import shlex
import socket
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

DEFAULTS = {
    "primary_host": "",
    "primary_aliases": [],
    "network_repo_markers": [],
    "network_share_regex": r"/mnt/[\w.-]+|/media/[\w.-]+|/volume\d+",
    "sleep_max_seconds": 5,
    "mount_roots": ["/mnt/", "/media/", "/volume"],
}


def load_config():
    cfg = dict(DEFAULTS)
    path = os.environ.get("GUARD_CONFIG") or os.path.join(HERE, "guard.config.json")
    try:
        if os.path.isfile(path):
            with open(path) as f:
                cfg.update(json.load(f))
    except Exception:
        pass  # fail open: a broken config means defaults
    env_lists = {
        "GUARD_PRIMARY_ALIASES": "primary_aliases",
        "GUARD_NETWORK_REPO_MARKERS": "network_repo_markers",
    }
    if os.environ.get("GUARD_PRIMARY_HOST") is not None:
        cfg["primary_host"] = os.environ["GUARD_PRIMARY_HOST"]
    for env, key in env_lists.items():
        if os.environ.get(env) is not None:
            cfg[key] = [x.strip() for x in os.environ[env].split(",") if x.strip()]
    return cfg


CFG = load_config()
PRIMARY = (CFG["primary_host"] or "").strip().lower()
PRIMARY_NAMES = ({PRIMARY} | {a.lower() for a in CFG["primary_aliases"]}) if PRIMARY else set()
SLEEP_MAX_S = float(CFG["sleep_max_seconds"])
SHARE_RX = CFG["network_share_regex"]

# ssh options that consume the next argument (man ssh).
SSH_OPTS_WITH_VALUE = set("bcDEeFIiJLlmOopQRSWw")


def _hostname():
    return (os.environ.get("GUARD_HOSTNAME") or socket.gethostname()).strip().lower()


def _on_primary():
    return bool(PRIMARY) and _hostname() == PRIMARY


def _strip_heredoc_bodies(cmd):
    """Drop heredoc bodies: a script written with 'cat > f <<EOF' may mention
    'ssh host' without being a real ssh. The '<<EOF' line itself is kept."""
    out, lines, i = [], cmd.split("\n"), 0
    while i < len(lines):
        out.append(lines[i])
        m = re.search(r'<<-?\s*[\'"]?(\w+)[\'"]?', lines[i])
        i += 1
        if m:
            end = m.group(1)
            j = i
            while j < len(lines) and lines[j].strip() != end:
                j += 1
            if j < len(lines):
                i = j + 1
    return "\n".join(out)


def _segments(cmd):
    """Split on ; && || | & and newlines outside quotes."""
    segs, cur, q = [], [], None
    for ch in _strip_heredoc_bodies(cmd):
        if q:
            cur.append(ch)
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
            cur.append(ch)
        elif ch in ";|&\n":
            segs.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    segs.append("".join(cur))
    return [s.strip() for s in segs if s.strip()]


def _tokens(seg):
    try:
        return shlex.split(seg, posix=True)
    except ValueError:
        return seg.split()


def _ssh_target(seg):
    """Destination host if the segment IS an ssh call (after timeout/env), else None."""
    toks = _tokens(seg)
    i = 0
    while i < len(toks) and (re.match(r'^\w+=', toks[i]) or toks[i] in ("env", "exec")):
        i += 1
    if i < len(toks) and toks[i] == "timeout":
        i += 1
        while i < len(toks) and toks[i].startswith("-"):
            i += 2 if toks[i] in ("-s", "-k", "--signal", "--kill-after") else 1
        i += 1  # duration
    if i >= len(toks) or toks[i] != "ssh":
        return None
    i += 1
    while i < len(toks):
        t = toks[i]
        if t.startswith("-") and len(t) > 1:
            if t[-1] in SSH_OPTS_WITH_VALUE and len(t) == 2:
                i += 2
            else:
                i += 1
            continue
        return t.split("@")[-1].lower()
    return None


def _ssh_to_self(cmd, _m):
    if not _on_primary():
        return False
    return any(_ssh_target(s) in PRIMARY_NAMES for s in _segments(cmd))


def _nohup_over_ssh(cmd, _m):
    if not PRIMARY_NAMES:
        return False
    segs = _segments(cmd)
    return any(_ssh_target(s) in PRIMARY_NAMES and re.search(r'\bnohup\b', s) for s in segs) \
        or (bool(segs) and _ssh_target(segs[-1]) in PRIMARY_NAMES
            and re.search(r'&\s*[\'"]?\s*$', cmd.rstrip()) is not None)


_SLEEP_RX = re.compile(r'\bsleep\s+(\d+(?:\.\d+)?)([smhd]?)\b')
_SLEEP_MULT = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}


def _long_sleep(cmd, _m, background=False):
    if background:
        return False
    return any(float(n) * _SLEEP_MULT[u] > SLEEP_MAX_S for n, u in _SLEEP_RX.findall(cmd))


def _du_unbounded(cmd, _m):
    # Bounded if -d N / --max-depth is present, or the path goes at least two
    # levels below the share root (du -s on a concrete subpath).
    if re.search(r'-d\s*\d|--max-depth', cmd):
        return False
    if re.search(r'(?:%s)/\S+/\S' % SHARE_RX, cmd):
        return False
    return True


_GIT_WRITES = re.compile(
    r'^(?:\w+=\S*\s+)*git\s+(?:(?:-C|-c)\s+\S+\s+)*'
    r'(add|commit|merge|rebase|reset|cherry-pick|revert|am|pull|push|stash|switch|checkout|restore|rm|mv|tag'
    r'|branch\s+-[dDmMf])\b')


def _git_write_on_mount(cmd, cwd):
    """git that writes, run locally (not inside an ssh) against a repo that this
    machine only sees through a network mount. Reading (status, diff, log, show) passes."""
    markers = CFG["network_repo_markers"]
    if not PRIMARY or not markers or _on_primary():
        return False
    if not any(m in (cwd or "") or m in cmd for m in markers):
        return False
    return any(_ssh_target(seg) is None and _GIT_WRITES.search(seg) for seg in _segments(cmd))


def _rm_rf_on_mount(cmd, _m):
    """Recursive rm of a path under a mount root, with no `mountpoint -q` in the command."""
    if re.search(r'\bmountpoint\s+-q\b', cmd):
        return False
    roots = CFG["mount_roots"]
    for seg in _segments(cmd):
        toks = _tokens(seg)
        while toks and (re.match(r'^\w+=', toks[0]) or toks[0] in ("sudo", "env", "command")):
            toks = toks[1:]
        if not toks or toks[0] != "rm":
            continue
        flags = [t for t in toks[1:] if t.startswith("-")]
        recursive = any(t in ("--recursive",) or (not t.startswith("--") and re.search(r'[rR]', t)) for t in flags)
        if not recursive:
            continue
        for t in toks[1:]:
            if t.startswith("-"):
                continue
            p = os.path.normpath(t) if t.startswith("/") else None
            if p and any(p == r.rstrip("/") or p.startswith(r) for r in roots):
                return True
    return False


RULES = [
    ("ssh-to-self",
     re.compile(r'\bssh\b'), _ssh_to_self,
     "You are already ON the primary host: do not ssh to yourself. Run the command directly."),
    ("sleep-long",
     _SLEEP_RX, _long_sleep,
     "A foreground sleep over %g s blocks the turn. If the command is long, run it in the "
     "background and keep working; if you are waiting for a condition (a service up, a file "
     "appearing), poll it with a monitor loop instead. sleep 1-%g is fine." % (SLEEP_MAX_S, SLEEP_MAX_S)),
    ("du-global-nas",
     re.compile(r'\bdu\b[^|]*(?:%s)' % SHARE_RX), _du_unbounded,
     "An unbounded du on a network share saturates the disk. Use df, or du -d1 / du -s on a "
     "concrete subpath."),
    ("nohup-ssh",
     re.compile(r'\bssh\b'), _nohup_over_ssh,
     "nohup or a trailing & over ssh dies when the session or its cgroup ends. Use a durable "
     "runner (systemd-run --user, see runjob in this repo)."),
    ("git-write-on-mount",
     re.compile(r'\bgit\b'), _git_write_on_mount,
     "git that writes (add/commit/merge/reset/pull/push...) from this machine on a repo seen "
     "through a network mount is blocked: the mount caches .git, the commit lands on top of a "
     "stale branch and drops commits made elsewhere. Run it on the primary host over ssh. "
     "Reading (status, diff, log, show) is fine."),
    ("rm-rf-mount",
     re.compile(r'\brm\b'), _rm_rf_on_mount,
     "Recursive rm under a mount root (/mnt, /media, /volume*) without a mountpoint check. If "
     "the path is mounted, rm -rf deletes the remote share. Use rmdir for an empty mountpoint, "
     "or put `mountpoint -q <path> && { echo MOUNTED-ABORT; exit 1; }` in the same command, "
     "right before the rm."),
]


def find_violation(command, background=False, cwd=None):
    """Return (name, message) of the first violated rule, or None."""
    for name, rx, extra, msg in RULES:
        m = rx.search(command)
        if not m:
            continue
        if extra is _long_sleep:
            if not extra(command, m, background):
                continue
        elif extra is _git_write_on_mount:
            if not extra(command, cwd):
                continue
        elif extra is not None and not extra(command, m):
            continue
        return name, msg
    return None


def main():
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            sys.exit(0)
        data = json.loads(raw)

        tool = data.get("tool_name") or data.get("tool") or ""
        if tool != "Bash":
            sys.exit(0)

        tool_input = data.get("tool_input") or data.get("input") or {}
        command = tool_input.get("command", "")
        if not isinstance(command, str) or not command.strip():
            sys.exit(0)

        hit = find_violation(command, bool(tool_input.get("run_in_background")), data.get("cwd"))
        if hit is None:
            sys.exit(0)

        name, msg = hit
        sys.stderr.write("[guard-bash BLOCKED: %s]\n%s\n" % (name, msg))
        sys.exit(2)
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)  # fail OPEN


if __name__ == "__main__":
    main()
