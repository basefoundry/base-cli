#!/usr/bin/env bash

# Composable validation gates. The default command remains the authoritative
# local aggregate; CI selects only the gate groups appropriate to each job.
set -euo pipefail

gate="all"
node_contracts_missing=0
validation_result=""
validation_invocation_id=""
validation_source_revision="unknown"
validation_source_dirty="unknown"
validation_result_written=0
SECURITY_AUDIT_REQUIREMENTS=""
if [[ $# -gt 0 ]]; then
  if [[ $# -ne 2 || "$1" != "--gate" ]]; then
    printf 'Usage: %s [--gate baseline|runtime|coverage|typing|style|contracts|benchmark|security]\n' "$0" >&2
    exit 2
  fi
  gate="$2"
fi

require_commands() {
  local command
  for command in "$@"; do
    command -v "$command" >/dev/null 2>&1 || {
      printf 'Missing validation tool: %s. Install the required development extras first.\n' "$command" >&2
      exit 1
    }
  done
}

run_baseline() {
  require_commands uv
  bash ./tests/validate.sh
  uv lock --check
}

run_runtime() {
  require_commands python
  python -m pytest
}

run_coverage() {
  require_commands python
  python -m pytest --cov=base_cli --cov-report=term-missing --cov-report=json:coverage.json --cov-fail-under=80
  python scripts/validate_coverage.py coverage.json
}

run_typing() {
  require_commands python mypy
  python -m mypy --strict examples/typed_consumer.py
  python -m mypy --strict lib/python/base_cli
  # Discover all Python sources so new top-level directories cannot escape checks.
  python scripts/validate_consumer_typing.py
}

run_style() {
  require_commands ruff
  # Markdown examples are validated by the dedicated documentation gate.
  ruff format --check --exclude "*.md" .
  ruff check .
}

run_contracts() {
  require_commands python
  python scripts/validate_docs.py
  python scripts/validate_changelog.py
  python scripts/validate_api_manifest.py
  python scripts/generate_core_surface.py --check
  python scripts/validate_schemas.py
  python scripts/validate_contract_fixtures.py
  if command -v node >/dev/null 2>&1; then
    node scripts/validate_contract_fixtures.mjs
  else
    node_contracts_missing=1
    printf 'Node.js is unavailable; the cross-language contract gate is incomplete.\n' >&2
  fi
  python scripts/generate_compatibility_dashboard.py --check
  python -m compileall -q examples
  if ((node_contracts_missing)) && [[ "$gate" != "all" ]]; then
    printf 'Install Node.js to complete the cross-language contract gate.\n' >&2
    return 2
  fi
}

run_benchmark() {
  require_commands python
  python scripts/benchmark_runtime.py --check
}

run_security() {
  require_commands bandit pip-audit python
  bandit -q -r lib/python/base_cli scripts -lll -iii

  # Audit third-party packages without asking pip-audit to resolve the
  # unpublished editable checkout itself.
  local audit_requirements
  audit_requirements="$(mktemp)"
  # Keep the path in a global shell variable so the EXIT trap still sees it
  # when errexit terminates the script from inside this function.
  SECURITY_AUDIT_REQUIREMENTS="$audit_requirements"
  python -m pip freeze \
    | sed -E '/(^-e .*#egg=base[_-]cli|^base[_-]cli([[:space:]=@]|$))/Id' \
    > "$audit_requirements"
  pip-audit --strict -r "$audit_requirements"
  rm -f -- "$SECURITY_AUDIT_REQUIREMENTS"
  SECURITY_AUDIT_REQUIREMENTS=""
}

begin_validation_result() {
  validation_result="${BASE_CLI_VALIDATION_RESULT:-${TMPDIR:-/tmp}/base-cli-validation-result.json}"
  validation_invocation_id="${BASHPID:-$$}-$RANDOM-$RANDOM"
  printf 'Validation invocation: %s\n' "$validation_invocation_id"
  # Invalidate old success before any gate or external tool can fail. If Python
  # cannot write the final record, this current invocation remains incomplete.
  printf '{"schema_version":1,"status":"incomplete","skipped":[],"invocation_id":"%s","source_revision":"unknown","exit_code":null}\n' \
    "$validation_invocation_id" > "$validation_result"
  validation_source_revision="$(git rev-parse HEAD 2>/dev/null || printf 'unknown')"
  local source_status
  if source_status="$(git status --porcelain --untracked-files=normal 2>/dev/null)"; then
    validation_source_dirty=false
    if [[ -n "$source_status" ]]; then
      validation_source_dirty=true
    fi
  fi
}

write_validation_record() {
  local status="$1"
  local exit_status="$2"
  python - "$validation_result" "$status" "$exit_status" "$validation_invocation_id" \
    "$validation_source_revision" "$validation_source_dirty" "$node_contracts_missing" <<'PYRESULT'
import json
import os
from pathlib import Path
import sys
import tempfile

destination = Path(sys.argv[1])
record = {
    "schema_version": 1,
    "status": sys.argv[2],
    "exit_code": int(sys.argv[3]),
    "invocation_id": sys.argv[4],
    "source_revision": sys.argv[5],
    "source_dirty": {"true": True, "false": False}.get(sys.argv[6]),
    "skipped": ["node contract validator"] if sys.argv[7] == "1" else [],
}
temporary = None
try:
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=destination.parent, prefix=".base-cli-validation-", delete=False
    ) as stream:
        temporary = Path(stream.name)
        json.dump(record, stream, sort_keys=True)
        stream.write("\n")
    os.replace(temporary, destination)
except OSError as error:
    print(f"Unable to write validation result: {error}", file=sys.stderr)
    raise SystemExit(1)
finally:
    if temporary is not None:
        temporary.unlink(missing_ok=True)
PYRESULT
}

write_validation_result() {
  if ((node_contracts_missing)); then
    write_validation_record partial 2
    validation_result_written=1
    printf 'Validation result: partial; Node.js contract validation was skipped (%s).\n' "$validation_result"
    return 2
  fi
  write_validation_record full 0
  validation_result_written=1
  printf 'Validation result: full (%s).\n' "$validation_result"
}

finish_validation() {
  local exit_status=$?
  local write_status=0
  trap - EXIT
  if [[ -n "$SECURITY_AUDIT_REQUIREMENTS" ]]; then
    rm -f -- "$SECURITY_AUDIT_REQUIREMENTS" || printf 'Unable to remove the audit requirements.\n' >&2
  fi
  if [[ -n "$validation_result" ]] && ((validation_result_written == 0)); then
    if ((exit_status == 0)); then
      exit_status=1
    fi
    write_validation_record failed "$exit_status" || write_status=$?
    if ((write_status != 0)); then
      printf 'Validation result could not be finalized; do not accept it as a pass.\n' >&2
    fi
  fi
  exit "$exit_status"
}

trap finish_validation EXIT

case "$gate" in
  baseline) run_baseline ;;
  runtime) run_runtime ;;
  coverage) run_coverage ;;
  typing) run_typing ;;
  style) run_style ;;
  contracts) run_contracts ;;
  benchmark) run_benchmark ;;
  security) run_security ;;
  all)
    begin_validation_result
    run_baseline
    run_coverage
    run_typing
    run_style
    run_contracts
    run_benchmark
    run_security
    write_validation_result
    printf 'Full base-cli validation passed.\n'
    ;;
  *)
    printf 'Unknown validation gate: %s\n' "$gate" >&2
    exit 2
    ;;
esac
