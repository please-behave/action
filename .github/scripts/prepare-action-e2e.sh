#!/bin/sh
# Build the isolated governance fixture and capture each candidate invocation summary.
set -eu

echo "REAL_PYTHON=$(command -v python3)" >>"${GITHUB_ENV:?}"
mv .please "${RUNNER_TEMP:?}/original-please"
mkdir -p .please/rules/checks/fixture "$RUNNER_TEMP/summary-tools"
cat >.please/config.toml <<'EOF'
kind = "please-behave/project"
format = 2
project = "Summary acceptance"
[execution_points]
custom = ["summary-first", "summary-second"]
EOF
cat >.please/rules/checks/fixture/rule.toml <<'EOF'
kind = "please-behave/rule"
format = 2
id = "fixture"
description = "Hosted composite summary acceptance"
run_at = ["summary-first", "summary-second"]
[check]
command = "bash -c 'exit ${FIXTURE_RESULT:-0}'"
EOF
# Preserve a copy of the actual composite step summary before runner upload.
cat >"$RUNNER_TEMP/summary-tools/python3" <<'EOF'
#!/bin/sh
"$REAL_PYTHON" "$@"
result=$?
case "$1" in
*/scripts/summary.py)
  cp "$GITHUB_STEP_SUMMARY" "$RUNNER_TEMP/$PLEASE_EXECUTION_POINT_INPUT.md"
  printf "%s" "${PLEASE_CONTEXT-unset}" >"$RUNNER_TEMP/$PLEASE_EXECUTION_POINT_INPUT.context"
  ;;
esac
exit "$result"
EOF
chmod +x "$RUNNER_TEMP/summary-tools/python3"
echo "$RUNNER_TEMP/summary-tools" >>"${GITHUB_PATH:?}"
