#!/usr/bin/env bash
# Smoke test for bulto with a fake `pi` (no model or network needed).
# Usage: bash test_bulto.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
fails=0
ok()   { echo "OK   | $1"; }
fail() { echo "FAIL | $1"; fails=$((fails+1)); }

# fake pi: answers for model "good", is silent for "empty", fails for anything else.
# It also checks that only read-only tools are requested.
cat > "$T/pi" <<'EOF'
#!/usr/bin/env bash
model=""; tools=""
while [ $# -gt 0 ]; do
  case "$1" in --model) model=$2; shift;; --tools) tools=$2; shift;; esac; shift
done
[ "$tools" = "read,grep,find,ls" ] || { echo "unexpected tools: $tools" >&2; exit 9; }
case "$model" in
  good) echo "answer from $model (cwd $(basename "$PWD"))";;
  empty) ;;
  *) echo "boom" >&2; exit 1;;
esac
EOF
chmod +x "$T/pi"; mkdir "$T/repo"
export BULTO_PI="$T/pi" BULTO_REPO="$T/repo"

out=$(BULTO_MODEL=good "$HERE/bulto" "where is X?" 2>/dev/null)
[[ "$out" == "answer from good (cwd repo)" ]] && ok "answers, read-only tools only, runs in BULTO_REPO" || fail "basic: $out"

out=$(BULTO_MODEL=bad BULTO_FALLBACK_MODEL=good "$HERE/bulto" "q" 2>/dev/null)
[[ "$out" == answer\ from\ good* ]] && ok "falls back when the first model fails" || fail "fallback: $out"

out=$(BULTO_MODEL=empty BULTO_FALLBACK_MODEL=good "$HERE/bulto" "q" 2>/dev/null)
[[ "$out" == answer\ from\ good* ]] && ok "falls back on an empty answer" || fail "empty fallback: $out"

BULTO_MODEL=bad "$HERE/bulto" "q" >/dev/null 2>&1; [ $? -eq 1 ] && ok "fails (exit 1) with no fallback" || fail "no fallback"

BULTO_MODEL=good BULTO_HEALTH_URL=http://127.0.0.1:9/none BULTO_FALLBACK_MODEL=good "$HERE/bulto" "q" 2>&1 | grep -q "did not answer" \
  && ok "dead health URL skips the primary model" || fail "health url"

env -u BULTO_MODEL "$HERE/bulto" "q" >/dev/null 2>&1; [ $? -eq 2 ] && ok "needs BULTO_MODEL" || fail "model required"

echo; [ "$fails" -eq 0 ] && echo "all passed" || echo "$fails failed"
exit "$fails"
