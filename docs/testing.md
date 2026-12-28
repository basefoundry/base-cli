# Validation commands

The Base manifest declares `./tests/full_validate.sh` as the authoritative
local aggregate. It composes the same named gates used by CI: repository
baseline, Python tests with coverage, strict typing, formatting and lint,
documentation/schema/contract validation, benchmark budgets, and security.
Bandit and pip-audit are required on the Python 3.11+ quality lane; a missing
tool there is an error rather than a skipped check. The runtime package still
supports Python 3.10, but the security extra intentionally does not install
pip-audit on that interpreter because its CacheControl file-cache dependency
has no patched release for Python 3.10.

The repository is managed locally through uv, so `uv.lock` is checked into the
repository. Validate that it still matches `pyproject.toml` with:

```bash
uv lock --check
```

Run it from a clean checkout after installing the development, quality, and
benchmark extras (the latter installs every declared framework comparator):

```bash
python -m pip install '.[dev,typer,quality,benchmark]'
./tests/full_validate.sh
```

`./tests/validate.sh` remains the fast repository-baseline check used when
dependencies are not yet installed. It is not a substitute for the full
validation gate. Individual gates can be selected for focused local work:

```bash
./tests/full_validate.sh --gate runtime
./tests/full_validate.sh --gate coverage
./tests/full_validate.sh --gate typing
./tests/full_validate.sh --gate style
./tests/full_validate.sh --gate contracts
./tests/full_validate.sh --gate benchmark
./tests/full_validate.sh --gate security
```

The Tests workflow runs the runtime suite across the OS/Python matrix and on
the supported Linux distributions/WSL. Its quality job runs platform-
independent coverage, typing, style, contract, and security gates once, with
each group visible as a named Actions step. A separate comparative benchmark
matrix measures Click, Typer, Cyclopts, and base-cli on Unix, macOS, Windows,
and WSL; each job publishes an Actions summary and retains its versioned JSON
report as a dated artifact. The workflow validates feature branches through
pull requests rather than launching a second full run on every feature-branch
push; direct pushes to `main` and version tags remain validated. The Package
workflow focuses on release-boundary checks: building and validating the
wheel/sdist, checksums/SBOM, and clean installed-wheel smoke tests. It does
not repeat the source test, typing, lint, documentation, benchmark, or
security suites. `./tests/full_validate.sh` remains the one-command local
aggregate of all source gates.

The full gate writes a machine-readable result to
`$BASE_CLI_VALIDATION_RESULT` (or `/tmp/base-cli-validation-result.json`). It
prints a fresh invocation ID and invalidates the previous result as `incomplete`
before running any gate. Completed results are replaced atomically and include
`schema_version: 1`, `invocation_id`, `source_revision`, `source_dirty`,
`exit_code`, `status`, and `skipped`. An unavailable Git identity is reported as
`unknown`, with `source_dirty: null`, rather than a clean-source claim.

Only `status: full` with exit code `0` for the matching invocation identifies a
complete run. A failing gate records `failed` with the original exit code. If
Node.js is unavailable, the result is `partial`, the gate exits with status `2`,
and it cannot be reported as an authoritative pass. An interruption or failure
to finalize the result can leave `incomplete`; result-write errors never convert
a failed invocation into success. If the destination is unwritable, reject any
old file rather than treating it as the current invocation's evidence. Source
revision and dirty state describe the tested checkout; release evidence still
requires the accepted exact source identity and the other release gates.

Each full invocation exclusively owns its result path. Parallel runs must set
different `BASE_CLI_VALIDATION_RESULT` paths; readers must match the invocation
ID printed by the process, verify its exit status, and reject legacy or stale
records. Individual `--gate` runs do not replace full-aggregate evidence.

Examples and compatibility consumers use the fully parameterized context type
when strict mypy checks a callback directly:

```python
from typing import Any
import base_cli

def main(ctx: base_cli.Context[Any, Any, Any]) -> None:
    ...
```

### Consumer source quality

The style gate runs Ruff over the entire repository with its standard generated-file
exclusions. The typing gate checks every Git-visible Python source outside `lib/`
(checked separately), `scripts/` (validation tools), and `tests/` (test harnesses)
with strict mypy. This includes example and compatibility consumer packages and
new top-level source directories; untracked sources are included during development.
### Project Intake recovery

Project Intake uses REST exclusively, verifies each managed field by independent
readback, and preserves existing planning metadata and active statuses. Primary
or secondary quota pressure beyond its bounded retry window reports `deferred`,
not a successful sync. An hourly full issue sweep retries missing and stale cards,
including events that failed before item creation; manual dispatch remains available.
The sweep caches stable Project metadata/fields/items during the job. Authentication
and permission errors fail explicitly and require operator repair. Logs report REST
calls and zero GraphQL calls/points; token values are redacted from diagnostics.
