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
  4. nohup-ssh          nohup as the command of the remote side of an ssh, or a trailing
                        & (inside the quoted remote command or after it); `nohup` as an
                        ordinary word passes (use a durable runner such as runjob)
  5. git-write-on-mount git that writes, run from a machine that sees the repo through a
                        network mount (the cached .git makes commits land on a stale branch)
  6. rm-rf-mount        recursive rm under /mnt, /media or /volume* without a
                        `mountpoint -q` check in the same command, also when the rm
                        travels quoted inside an ssh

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
# words that sit in front of the real command inside a segment.
COMMAND_PREFIXES = ("env", "exec", "sudo", "command", "time", "then", "do", "else", "{", "!")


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


def _strip_prefixes(toks):
    """Drop what sits in front of the real command: VAR=x, env, sudo, then/do,
    timeout N..."""
    i = 0
    while i < len(toks):
        t = toks[i]
        if re.match(r'^\w+=', t) or t in COMMAND_PREFIXES:
            i += 1
        elif t == "timeout":
            i += 1
            while i < len(toks) and toks[i].startswith("-"):
                i += 2 if toks[i] in ("-s", "-k", "--signal", "--kill-after") else 1
            i += 1  # duration
        else:
            break
    return toks[i:]


def _ssh_parts(seg):
    """(destination host, remote command) if the segment IS an ssh call (after
    timeout/env), else (None, None)."""
    toks = _strip_prefixes(_tokens(seg))
    if not toks or toks[0] != "ssh":
        return None, None
    i = 1
    while i < len(toks):
        t = toks[i]
        if t.startswith("-") and len(t) > 1:
            i += 2 if (t[-1] in SSH_OPTS_WITH_VALUE and len(t) == 2) else 1
            continue
        return t.split("@")[-1].lower(), " ".join(toks[i + 1:])
    return None, None


def _ssh_target(seg):
    """Destination host if the segment IS an ssh call (after timeout/env), else None."""
    return _ssh_parts(seg)[0]


def _command_name(seg):
    """Name of the command of a segment (no paths, no prefixes):
    '/bin/rm -rf x' -> 'rm'."""
    toks = _strip_prefixes(_tokens(seg))
    return os.path.basename(toks[0].lstrip("(\\")) if toks else ""


def _ssh_to_self(cmd, _m):
    if not _on_primary():
        return False
    return any(_ssh_target(s) in PRIMARY_NAMES for s in _segments(cmd))


def _loose_ampersand(s):
    """True if s ends with a & outside quotes that backgrounds the remote
    command. &&, 2>&1, &>, |& and \\& are not background operators, and neither
    is `runjob ... &` (the work already lives in systemd). Only a TRAILING &
    counts: 'a & b' runs both and the ssh returns with the job done. The & may
    sit right before the closing quote(s), with spaces between."""
    if re.search(r'\bwait\b', s):
        return False
    q, prev, ini, cands = None, "", 0, []  # cands: (index, command name)
    for i, ch in enumerate(s):
        nxt = s[i + 1:i + 2]
        if q:
            if ch == q and not (q == '"' and prev == "\\"):
                q = None
        elif ch in "'\"" and prev != "\\":
            q = ch
        elif ch == "&" and prev not in ("&", ">", "<", "|", "\\") and nxt not in ("&", ">"):
            cands.append((i, _command_name(s[ini:i])))
            ini = i + 1
        elif ch in ";\n()" or (ch in "&|" and ch in (nxt, prev)):
            ini = i + 1  # a new command starts: ; ( ) && ||
        prev = ch
    # it counts if some & is the final operation: only quotes and spaces may
    # follow it, and its command is not runjob
    end = len(s.rstrip())
    while end > 0 and s[end - 1] in "'\" ":
        end -= 1
    return any(idx == end - 1 and name != "runjob" for idx, name in cands)


def _nohup_over_ssh(cmd, _m):
    """nohup as the order of the remote command, or a loose & inside the quoted
    remote command, or a & after the closing quote: the background job dies with
    the session. `nohup` as an ordinary word (rg "nohup", cat nohup-notes.txt) is not.
    """
    if not PRIMARY_NAMES:
        return False
    segs = _segments(cmd)
    for s in segs:
        host, remote = _ssh_parts(s)
        if host not in PRIMARY_NAMES or not remote:
            continue
        if any(_command_name(r) == "nohup" for r in _segments(remote)) or _loose_ampersand(remote):
            return True
    # ssh host '...' &  (the & outside the quotes, at the end of the command).
    # A trailing `done` from a `for ... done` loop does not hide it: 'for h in
    # a b; do ssh host \'./x.sh &\'; done' backgrounds inside the loop body.
    tail = segs[-1] if segs else ""
    toks = _tokens(tail)
    while toks and toks[-1] in ("done", "fi", "}"):
        toks = toks[:-1]
    return bool(toks) and _ssh_target(" ".join(toks)) in PRIMARY_NAMES and cmd.rstrip().endswith("&")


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


def _under_mount_root(path):
    roots = CFG["mount_roots"]
    if not path.startswith("/"):
        return False
    p = os.path.normpath(path)
    return any(p == r.rstrip("/") or p.startswith(r) for r in roots)


def _rm_recursive_under_mount(cmd, depth=0):
    """A recursive rm of a path under a mount root, also inside the quoted
    command of an ssh to the primary host (a quoted `rm` still travels to the
    remote machine, so the analyzer must see it; nested ssh up to 3 levels
    deep, any host once we are on the primary). An ssh to another host from
    here is not a machine that holds this machine's mounts: it passes."""
    for seg in _segments(cmd):
        host, remote = _ssh_parts(seg)
        if host:
            inner = remote and depth < 3 and (host in PRIMARY_NAMES or depth > 0)
            if inner and _rm_recursive_under_mount(remote, depth + 1):
                return True
            continue
        toks = _strip_prefixes(_tokens(seg))
        if not toks or os.path.basename(toks[0]) != "rm":
            continue
        args = toks[1:]
        flags = [t for t in args if t.startswith("-")]
        recursive = any(t == "--recursive" or (not t.startswith("--") and re.search(r'[rR]', t)) for t in flags)
        if not recursive:
            continue
        if any(_under_mount_root(t) for t in args if not t.startswith("-")):
            return True
    return False


def _rm_rf_on_mount(cmd, _m):
    """Recursive rm of a path under a mount root, with no `mountpoint -q` in the command."""
    if re.search(r'\bmountpoint\s+-q\b', cmd):
        return False
    return _rm_recursive_under_mount(cmd)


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
