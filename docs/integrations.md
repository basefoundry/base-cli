# Optional integrations

The core `base-cli` install has no Rich or OpenTelemetry dependency. Install
only the integration you use:

```bash
python -m pip install 'base-cli[rich]'
python -m pip install 'base-cli[telemetry]'
```

## Rich human tables

Pass `rich=True` when constructing an app and pass the active context's flag to
the shared record renderer:

```python
from typing import Any

import base_cli

app = base_cli.App(name="catalog", rich=True)

@app.command()
def list_items(ctx: base_cli.Context[Any, Any, Any]) -> None:
    base_cli.render_records(
        ({"name": "base", "path": "/work/base"},),
        requested_format="text",
        columns=(("NAME", "name"), ("PATH", "path")),
        rich=ctx.rich,
    )
```

Rich is used only for interactive human text. Redirected text remains TSV, and
CSV, TSV, JSON, and YAML contracts do not change. If Rich is missing or its
renderer fails, the deterministic built-in table is used automatically.

## OpenTelemetry lifecycle spans

Telemetry is opt-in and can use the application's configured global provider or
an explicitly supplied tracer:

```python
import base_cli

app = base_cli.App(
    name="catalog",
    telemetry=base_cli.TelemetryOptions(),
)
```

Each invocation emits a `base_cli.run` span with a start event and a finish
event. Safe attributes include the run ID, CLI name, environment, dry-run flag,
outcome, exit code, and duration. Raw argv, configuration values, filesystem
paths, and secrets are never attached. A missing API package, invalid provider,
or failing exporter is logged at debug level and treated as a no-op; it cannot
change the command's exit status or cleanup behavior.

The span status is `OK` for a successful invocation and `ERROR` for every
non-success outcome. Unexpected exceptions are recorded on failed spans;
successful `SystemExit(0)` and Click exit-control flow are not recorded as
exceptions. Interrupts and other non-success outcomes are therefore visible as
errors while retaining the existing `base_cli.outcome` attribute for detailed
dashboard filtering.

## Child-process run and trace propagation

Use the active context when a command launches another CLI:

```python
import subprocess

subprocess.run(["other-cli", "sync"], env=ctx.child_environment(), check=True)
```

`Context.child_environment()` returns a copy of the environment containing the
following language-neutral contract:

| Variable | Meaning |
| --- | --- |
| `BASE_CLI_RUN_ID` | The current run identity. It is validated as one safe path component. |
| `BASE_CLI_PARENT_RUN_ID` | The launching run identity. |
| `BASE_CLI_RUN_ROOT` | The absolute, framework-owned bundle to reuse when it exists. |
| `BASE_CLI_RUN_SCOPE` | `internal` for a propagated child, or `primary` for a deliberate top-level record. |
| `BASE_CLI_PROPAGATE` | Set to `0` to opt out of runtime and trace propagation. |
| `TRACEPARENT` / `TRACESTATE` | W3C trace context for OpenTelemetry-enabled consumers. |

The generic profile honors these variables without a custom `RuntimeResolver`.
An inherited `BASE_CLI_RUN_ROOT` must be absolute, non-symlinked, and contain
valid `run.json` metadata; malformed IDs, traversal, absolute IDs, and invalid
scopes fail with an actionable configuration error before any path is created.
The generic profile's explicit `RuntimeResolver`, when supplied, is
authoritative and is not overridden by environment values.

An inherited child reuses the parent's bundle and is marked `internal`; only
the process that created the bundle owns its lifecycle metadata and retention.
The framework cannot intercept arbitrary subprocess APIs, so callers must pass
the returned mapping (or selectively copy its documented variables). Use
`ctx.child_environment(propagate=False)` for an intentionally independent
child. OpenTelemetry extraction/injection remains best-effort and never makes
the optional dependency required.

## Logger ownership

The lifecycle uses `base_cli.<cli_name>` and owns only the handlers it creates.
Consumer handlers remain attached and open after configuration and cleanup.
An explicit consumer logger level, or configuration on the `base_cli` parent,
is preserved, including `logging.config.dictConfig()` routing. Such levels may
filter records before the lifecycle handlers see them. Configure the consumer
logger at DEBUG if the persistent handler should receive every record.

Unconfigured CLI loggers use DEBUG with propagation disabled to avoid duplicate
terminal output. `configure_logger(..., propagate=True)` explicitly enables host
routing; `False` disables it, and the default `None` preserves consumer routing.
Use a consumer handler or configure the `base_cli` parent before invoking an App
when embedding it in a host with centralized logging.

## Log timestamp environment variable

Set `BASE_CLI_LOG_UTC=1` to make the default text formatter use UTC
timestamps. The namespaced variable takes precedence over the legacy setting.
`LOG_UTC` remains recognized during the 0.5 compatibility window, but emits a
`BaseCliDeprecationWarning` and is scheduled for removal no earlier than 0.7.

## Versioned integration boundary and overhead evidence

Rich and OpenTelemetry are the two maintained optional reference integrations.
Their public entry points are part of the versioned `base-cli` API, under the
[API compatibility policy](api-stability.md); the third-party dependency windows
are declared separately in `pyproject.toml`. Consumers own Rich presentation and
OpenTelemetry provider/exporter configuration. Neither extra changes machine
output, installs a remote service, enables telemetry by default, or grants an
extension permission. See the [security threat model](security-threat-model.md)
for the limits of consumer-supplied exporters.

The [automation/observability reference application](https://github.com/basefoundry/base-cli/tree/main/examples/automation_observability_app)
shows both integrations using public APIs. Integration tests exercise absent or
broken dependencies, successful and failed lifecycle spans, safe attributes,
process-control exceptions, and unchanged redirected machine output. The
maintained reference consumer additionally exercises a real telemetry SDK;
SDK/exporter installation remains an application decision, not a core dependency.

Measure local overhead with the declared optional extras installed:

```bash
python -m pip install -e '.[rich,telemetry]'
python scripts/benchmark_integrations.py --iterations 31 --output integration-overhead.json
```

The report retains each sample, source revision/dirty state, Python/platform,
package versions and median/p95/maximum. Each case uses fresh processes for a separate cold-import boundary, complete
cold first use, then repeated framework invocations for warm cost. All cases
render one identical record; Rich uses an interactive in-memory terminal, and
telemetry uses the OpenTelemetry API's default no-op provider with no SDK,
exporter or network. The core case runs with extras installed but disabled and
rejects eager optional imports. Optional cases fail rather than reporting a
silent fallback as measured integration work.

Compare the `rich` and `telemetry` distributions with `core` on the same host;
`cold_import_ms` measures the common framework import plus the selected
`rich.console` or `opentelemetry.trace` module import. `cold_first_use_ms` also
includes setup and the first invocation. Exporter/network costs and arbitrary
application workloads are outside these measurements. This is evidence, not a
new performance gate or a portable latency promise; the existing release
benchmark thresholds and platform contracts remain authoritative.

### Recorded reference measurement

On 2026-12-26, clean source `9d0f3195` was measured on macOS ARM64 /
CPython 3.13.16 with base-cli 0.5.1, Click 8.5.0, Rich 14.3.4 and
OpenTelemetry API 1.45.1 from the checked-in lock. Each case used 31 fresh
processes and 31 warm invocations per process.

| Case | Import median / p95 (ms) | First use median / p95 (ms) | Warm median / p95 (ms) |
| --- | --- | --- | --- |
| core | 40.921 / 43.158 | 48.170 / 50.998 | 0.359 / 0.519 |
| rich | 51.826 / 55.383 | 63.828 / 68.225 | 0.618 / 0.865 |
| telemetry | 46.351 / 47.991 | 57.006 / 59.096 | 0.394 / 0.642 |

These are observed local costs for the scenarios above, including the common
framework harness in invocation measurements. They are not a v0.6.0 accepted
candidate, an exporter/network benchmark or a cross-platform latency promise.
The report preserves every sample and context; rerun the command on the actual
deployment host to evaluate a consumer's latency requirements.
