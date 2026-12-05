#!/bin/sh
set +x
set -eu
set -- run --at "${PLEASE_EXECUTION_POINT_INPUT:?}"
case "${PLEASE_CHECKS_ONLY-false}" in
true) set -- "$@" --checks-only ;;
false) ;;
*)
  echo "::error::checks-only must be true or false." >&2
  exit 1
  ;;
esac
# GitHub event interpretation belongs to the Action, not the CLI or consuming project.
if [ "${PLEASE_CHECKS_ONLY-false}" = false ] && [ -z "${PLEASE_CHANGE_BASE:-}" ]; then
  case "${GITHUB_EVENT_NAME:-}" in
  push | pull_request | workflow_dispatch)
    PLEASE_CHANGE_BASE="$(python3 "${ACTION_DIRECTORY:?}/scripts/change-base.py")"
    export PLEASE_CHANGE_BASE
    ;;
  *) ;;
  esac
fi
# An empty input must leave PLEASE_CONTEXT unset, which the CLI treats as absent.
if [ -n "${PLEASE_CONTEXT_INPUT:-}" ]; then
  PLEASE_CONTEXT="$PLEASE_CONTEXT_INPUT"
  export PLEASE_CONTEXT
fi
if [ "${PLEASE_SUMMARY:?}" = false ] && [ -z "${PLEASE_GATEWAY_URL_INPUT:-}" ] && [ "${PLEASE_REGISTER-false}" != true ]; then
  exec please "$@"
fi
exec python3 "$ACTION_DIRECTORY/scripts/summary.py"
