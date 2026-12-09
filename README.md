# agent-ops

Small tools around coding agents running at home: a guard that blocks dangerous commands, a runner for long jobs, a delegate for bulk reading, and two extensions that move context chores to a tiny local model.

![What the guard blocks](assets/cover.webp)

## If you decide

An AI coding agent with shell access will eventually run a command that loses data or freezes your session. These tools make the known cases impossible instead of discouraged.

Cost: mostly editing one config file, no new services, no money. Each tool is a single short file you can read before you trust it.

What I would do: install the guard first. It is one hook, it fails open, and two of its six rules exist because of real incidents described below.

## If you build

| Tool | What it does | Problem it avoids |
|---|---|---|
| [`guard/`](guard/) | A Claude Code `PreToolUse` hook. Blocks six kinds of command and tells the agent what to do instead | `rm -rf` on a share that is still mounted; `git` commits from a machine that only sees the repo over a network mount; foreground `sleep` that freezes the turn; unbounded `du` on a share; `nohup` over ssh; ssh to yourself |
| [`runjob/`](runjob/) | Launches a long command as a transient systemd user service, with a log, an exit-code file and a SQLite history | Jobs that die when the agent turn, the ssh session or its cgroup ends; agents that block waiting for them |
| [`bulto/`](bulto/) | Sends bulk reading and wide searches ("where is X defined", "read these 20 files") to a local model, read-only, through the [pi](https://pi.dev) agent | Spending the expensive model's budget on grep and reading |
| [`pi-extensions/`](pi-extensions/) | Two pi extensions: session compaction and long-output triage done by a tiny local model | Minutes of waiting while a big model summarises its own context |

Everything is configured by environment variables or one JSON file. No machine names, paths or addresses are baked in. Each tool has its own README and its own tests; the guard and the installer run under `python3 -m pytest`, the two shell tools under `bash test_*.sh`.

```bash
# the guard, in 3 steps
cp guard/guard-bash.py guard/guard.config.example.json ~/.claude/hooks/
# edit guard.config.example.json -> guard.config.json (hostnames, network paths)
# then register it in ~/.claude/settings.json: hooks.PreToolUse, matcher "Bash",
#   command "python3 ~/.claude/hooks/guard-bash.py"
```

### Two incidents behind the guard

The rules are not theoretical. The first two below are the reason `rm-rf-mount` and `git-write-on-mount` exist.

**1. `rm -rf` on a folder that had been a mount point (2026-06-09).**
While cleaning up a network mount point on a Linux server, the sequence was: `umount`, then `mount -a`, then `rm -rf` on the directory. `mount -a` had silently mounted the share again, because a leftover systemd unit still described that mount. The `rm -rf` was not re-checked, so it ran against the live share and deleted the contents of a share on the NAS. Data was lost.
What changed: the rules became `rmdir` (it fails on a non-empty directory, so it is safe by design) for an empty mount point, and `mountpoint -q <path> && { echo MOUNTED-ABORT; exit 1; }` in the same command, right before any `rm -rf` under `/mnt`, `/media` or `/volume*`. Leftover `.mount` and `.automount` units must be cleared (`systemctl daemon-reload`) and `mountpoint -q` must be false before deleting the directory. The guard now refuses the `rm -rf` unless that check is in the command. Limit: it checks that the check is present, not that it runs first.

**2. Commits over a network-mounted repo overwrote other sessions' work (October and November 2026).**
The repository lives on a Linux server. From a Mac it was reachable through an SMB mount. macOS caches `.git` on such mounts.
- On 2026-10-12 a plain `git status` from the Mac rewrote the index with a stale copy and left changes staged that undid the latest commits. It was fixed with a `git reset` on the server.
- On 2026-10-15 the agent's own internal `git` (Claude Code runs one in its working directory) rewrote the index mid-session. The next commit, made on the server, had two files in it and reverted 34 files from the previous four commits. It was fixed with a commit that restored the files from the working tree, without rewriting history.
- On 2026-11-29 it happened twice in one day: a `git commit` from the Mac read the branch minutes late, created the commit on an old parent and, when moving the branch, left out the commits other sessions had made on the server in the meantime. A sweep of the reflog over 90 days found 16 commits made on a stale branch, all from Mac sessions. Nine commits ended up outside the history, but their content had entered later commits, so nothing was lost.
What changed: all `git` that writes (add, commit, merge, reset, pull, push and so on) runs on the server over ssh. Reading (status, diff, log, show) stays local. The `git-write-on-mount` rule enforces it and lets the same commands pass when they are inside an `ssh`. `GIT_OPTIONAL_LOCKS=0` was also set on the Mac as a mitigation, so that `git status` does not rewrite the index; I have not verified that the agent's internal `git` inherits it.

### What is verified, and what is not

- Tests: `guard/` and `pi-extensions/install.py` have pytest suites; `runjob` and `bulto` have shell smoke tests (`bulto` against a fake `pi`, so it never calls a real model). All pass in a clean checkout on Linux. `runjob` needs `systemd --user` and `sqlite3`.
- `bulto` and the pi extensions need [pi](https://pi.dev) and a local OpenAI-compatible server. Those two were extracted from a working setup; their tests here do not call a model.
- The numbers about the extensions' prompt come from a private four-file corpus and are not reproducible from this repo (see [`pi-extensions/`](pi-extensions/)).

## Credits and license

MIT, see [LICENSE](LICENSE). `pi-extensions/fast-*.ts` are derived from work by aic0d3r, also MIT: see [`pi-extensions/NOTICE`](pi-extensions/NOTICE).
