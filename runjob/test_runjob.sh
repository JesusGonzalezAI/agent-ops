#!/usr/bin/env bash
# Smoke test for runjob. Needs systemd user services and sqlite3 (Linux).
# Usage: bash test_runjob.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
export RUNJOB_HOME="$(mktemp -d)"
fails=0
ok()   { echo "OK   | $1"; }
fail() { echo "FAIL | $1"; fails=$((fails+1)); }

wait_done() {  # name, max seconds
  for _ in $(seq 1 $(( $2 * 5 ))); do [ -f "$RUNJOB_HOME/$1/done" ] && return 0; sleep 0.2; done
  return 1
}

NAME="t$$"
"$HERE/runjob" "$NAME-ok" 'echo hello; exit 0' >/dev/null && ok "launch returns at once" || fail "launch"
wait_done "$NAME-ok" 20 && ok "done file appears" || fail "done file"
[ "$(cat "$RUNJOB_HOME/$NAME-ok/done")" = "0" ] && ok "exit code 0 recorded" || fail "exit code 0"
"$HERE/runjob" log "$NAME-ok" | grep -q hello && ok "log has the output" || fail "log"
[ ! -f "$RUNJOB_HOME/$NAME-ok/failed" ] && ok "no failed marker on success" || fail "failed marker on success"

"$HERE/runjob" "$NAME-ko" 'exit 3' >/dev/null
wait_done "$NAME-ko" 20 && [ "$(cat "$RUNJOB_HOME/$NAME-ko/done")" = "3" ] && [ -f "$RUNJOB_HOME/$NAME-ko/failed" ] \
  && ok "exit 3 recorded with failed marker" || fail "exit 3"

RUNJOB_ON_FINISH='echo "$RUNJOB_NAME $RUNJOB_EXIT" > '"$RUNJOB_HOME/hook.out" "$HERE/runjob" "$NAME-hook2" 'true' >/dev/null
wait_done "$NAME-hook2" 20; sleep 1
grep -q "$NAME-hook2 0" "$RUNJOB_HOME/hook.out" 2>/dev/null && ok "RUNJOB_ON_FINISH hook ran" || fail "hook"

"$HERE/runjob" "$NAME-dup" 'sleep 30' >/dev/null
"$HERE/runjob" "$NAME-dup" 'true' >/dev/null 2>&1; [ $? -eq 3 ] && ok "second launch with same name refused" || fail "duplicate"
systemctl --user stop "runjob-$NAME-dup" 2>/dev/null

"$HERE/runjob" ls | grep -q "$NAME-ok" && ok "ls shows history" || fail "ls"
"$HERE/runjob" 'bad name' 'true' >/dev/null 2>&1; [ $? -eq 2 ] && ok "invalid name rejected" || fail "name validation"

rm -rf "$RUNJOB_HOME"
echo; [ "$fails" -eq 0 ] && echo "all passed" || echo "$fails failed"
exit "$fails"
