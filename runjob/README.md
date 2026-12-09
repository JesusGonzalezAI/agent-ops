# runjob

Launch a long command so that it survives the agent's turn, the ssh session and the cgroup it started from.

## If you decide

Agents start builds, migrations and downloads that take minutes or hours. Run them in the foreground and the agent is blocked; run them with `nohup` or `&` and they die when the session closes. `runjob` starts them as a systemd user service and leaves a log and an exit-code file you can poll.

Cost: one bash script, needs Linux with `systemd --user` and `sqlite3`. What I would do: tell the agent to use it for anything over five seconds that must outlive the session.

## If you build

```bash
runjob backup-nightly "rsync -a /data /backup"   # returns at once
runjob ls                                         # active jobs + last 15 runs
runjob log backup-nightly 100                     # last 100 lines
systemctl --user stop runjob-backup-nightly       # cancel
```

Files in `$RUNJOB_HOME/<name>/` (default `~/.local/state/runjob`): `log`, `done` (exists when the job ends; holds the exit code), `failed` (only if the exit code is not 0), `meta` (the command). History is in `$RUNJOB_HOME/history.db`.

To wait from an agent, poll `test -f $RUNJOB_HOME/<name>/done` with the agent's monitor tool, then read the exit code.

| Variable | Meaning |
|---|---|
| `RUNJOB_HOME` | state directory |
| `RUNJOB_LAUNCHER`, `RUNJOB_MODEL` | free text stored in the history (who or which model launched it) |
| `RUNJOB_ON_FINISH` | command run when the job ends, with `RUNJOB_NAME`, `RUNJOB_EXIT`, `RUNJOB_SECONDS` in its environment. Use it for a push, a webhook or a desktop notification |

Notes: a job name can only contain letters, digits, `.`, `_` and `-`; a second launch with the name of a running job is refused (exit 3). The command is run with `eval` inside a subshell, so quote it as you would for `bash -c`.

### Test

```bash
bash test_runjob.sh
```

Checks launch, the done and failed files, exit codes, the finish hook, the duplicate-name refusal, `ls` and name validation.
