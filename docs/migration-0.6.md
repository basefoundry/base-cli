# Migrating from 0.5.x to 0.6.0

0.6.0 is a pre-1.0 minor compatibility boundary. It retains the existing
Click/Typer lifecycle and command-protocol codecs and adds explicit result and
child-process integration. Pin the selected minor line, for example
`base-cli>=0.6.0,<0.7.0`, after publication and verification.

## Structured results and child processes

`Context.set_result(mapping)` strictly validates and snapshots a JSON mapping.
JSON lifecycle output includes its redacted value in `details.result`, while
`details.stdout` continues to contain captured text. Mutating the original
mapping later does not alter that snapshot. Human and NDJSON output helpers
still require callers to apply the documented explicit redaction boundary;
they do not automatically inherit lifecycle JSON redaction.

`Context.child_environment()` explicitly returns a copied environment with
run/parent correlation and optional trace propagation. Pass it to the child
process; arbitrary subprocess calls are not intercepted. Invalid inherited
identity/root inputs fail closed, an explicit runtime resolver stays
authoritative, and `propagate=False` opts out. See the [JSON contracts](json-contracts.md)
and [API reference](api-reference.md).

## Existing contracts and fixes

- Existing command-protocol codecs remain supported and frozen. Use
  [NDJSON for richer or incremental records](command-protocol.md); no wire
  version or scalar type has been added.
- CSV/TSV formula protection now checks emitted cells after presentation
  sanitization as well as preserving raw tab/carriage-return protection.
  Keep the explicit opt-out restricted to an audited raw-value contract.
- Positive-integer limit failures name the supplied option. Accepted Unicode
  decimal input and process-wide interpreter limits are unchanged.
- Full-validation records identify their invocation and source, invalidate an
  older success before starting, and preserve failed or partial outcomes.
  Automation must check the current invocation rather than reuse stale success.
- The runtime still supports Python 3.10. Run the quality audit on Python
  3.11 or newer to install the patched filelock dependency with pip-audit.
  The Click, Typer, Rich and OpenTelemetry runtime ranges are unchanged.

The existing latest-minor security policy applies to 0.6.x; older pre-1.0
lines remain best effort. Review the dated [changelog](https://github.com/basefoundry/base-cli/blob/main/CHANGELOG.md),
[API policy](api-stability.md) and [platform boundaries](platform-support.md).
