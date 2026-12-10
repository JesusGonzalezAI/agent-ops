# guard

A `PreToolUse` hook for [Claude Code](https://claude.com/claude-code) that blocks risky shell commands before they run.

## If you decide

An agent that can run shell commands will sooner or later run one that deletes the wrong folder, rewrites shared history or freezes the session. This hook refuses those commands and tells the agent what to do instead, so you do not rely on it remembering a rule.

Cost: one Python file, no dependencies, no daemon. It fails open: if the hook crashes, the command runs. What I would do: install it and turn on only the rules that match your setup (the config does that).

## If you build

Claude Code sends the tool call as JSON on stdin. The hook exits `2` with the reason on stderr to block, `0` to allow.

| Rule | Blocks | Passes |
|---|---|---|
| `rm-rf-mount` | recursive `rm` of a path under `/mnt/`, `/media/` or `/volume*` | the same command with `mountpoint -q <path> && { ...; exit 1; }` in it; `rmdir`; `rm -rf` elsewhere |
| `git-write-on-mount` | `git add/commit/merge/reset/pull/push/...` run locally against a repo seen over a network mount | `git status/diff/log/show`; the same writes inside `ssh <primary host> '...'` |
| `sleep-long` | foreground `sleep` over N seconds (default 5) | short sleeps; any sleep with `run_in_background` |
| `du-global-nas` | `du` on a share root with no `-d N` and no concrete subpath | `du -d1 ...`, `du -sh <share>/a/b`, `df` |
| `nohup-ssh` | `nohup` or a trailing `&` inside an ssh to the primary host | `runjob` (see [`../runjob`](../runjob)) |
| `ssh-to-self` | `ssh <this machine>` when you are on the primary host | ssh to any other host |

### Configure

No names, paths or addresses live in the code. Copy `guard.config.example.json` to `guard.config.json` next to the script (or point `GUARD_CONFIG` at any file):

| Key | Env override | Meaning |
|---|---|---|
| `primary_host` | `GUARD_PRIMARY_HOST` | hostname of the machine where work should run. Empty disables `ssh-to-self`, `nohup-ssh` and `git-write-on-mount` |
| `primary_aliases` | `GUARD_PRIMARY_ALIASES` (comma list) | other names or IPs of that machine |
| `network_repo_markers` | `GUARD_NETWORK_REPO_MARKERS` (comma list) | path fragments that mean "this repo is a network mount here" |
| `network_share_regex` | | share roots for `du-global-nas` |
| `sleep_max_seconds` | | threshold for `sleep-long` |
| `mount_roots` | | prefixes guarded by `rm-rf-mount` |

Register it in `~/.claude/settings.json` under `hooks.PreToolUse` with matcher `Bash` and command `python3 /path/to/guard-bash.py`.

### Test

```bash
python3 -m pytest        # or: python3 test_guard.py
```

The tests call the guard as a subprocess, like the real hook, and fake the machine name with `GUARD_HOSTNAME`, so they pass in any clean folder.

The suite covers `nohup`-as-order/trailing `&` over ssh to the primary host, recursive `rm` on a mount (including inside an ssh) without a `mountpoint` check, and ssh from a laptop to a network-mounted folder, and it verifies that the primary host comes from the config, not from the code. Last dry run: 12 tests, all OK (`python3 guard/test_guard.py`).

### Limits

- It is a parser of command strings, not a sandbox. A determined or creative command can get around it; it stops the habitual mistakes.
- `rm-rf-mount` checks that a `mountpoint -q` is in the command, not that it runs before the `rm`.
- The reasons it exists are in the [main README](../README.md#two-incidents-behind-the-guard).
