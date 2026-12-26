#!/bin/sh
set +x
set -eu
if [ "${PLEASE_RUN-true}" = false ]; then
  exec python3 "${ACTION_DIRECTORY:?}/scripts/summary.py"
fi
: "${PLEASE_EXECUTION_POINT_INPUT:?}"
# GitHub event interpretation belongs to the Action, not the CLI or consuming project.
if [ -z "${PLEASE_CHANGE_BASE:-}" ]; then
  unset PLEASE_CHANGE_BASE
  case "${GITHUB_EVENT_NAME:-}" in
  push | pull_request | workflow_dispatch)
    # Only the CLI knows whether a rule needs the base, and it stops a run that lacks a needed one.
    if PLEASE_CHANGE_BASE="$(python3 "${ACTION_DIRECTORY:?}/scripts/change-base.py")"; then
      export PLEASE_CHANGE_BASE
    else
      unset PLEASE_CHANGE_BASE
    fi
    ;;
  *) ;;
  esac
fi
# An empty input must leave PLEASE_CONTEXT unset, which the CLI treats as absent.
if [ -n "${PLEASE_CONTEXT_INPUT:-}" ]; then
  PLEASE_CONTEXT="$PLEASE_CONTEXT_INPUT"
  export PLEASE_CONTEXT
fi
: "${PLEASE_SUMMARY:?}"
exec python3 "$ACTION_DIRECTORY/scripts/summary.py"
