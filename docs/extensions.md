# Entry-point extensions

`base_cli.ExtensionDiscovery` provides an optional, lazy discovery boundary for
framework extensions. The core package only reads package metadata when a
consumer creates a discovery instance; third-party code is imported only when
an extension is explicitly loaded.

The supported entry-point groups are:

| Group | Contract | Purpose |
| --- | --- | --- |
| `base_cli.commands` | A callable command registrar | Add commands to a consumer-owned `App` or Click tree |
| `base_cli.profiles` | A callable profile factory | Supply a `CliProfile` for a named consumer |
| `base_cli.plugins` | A callable plugin installer | Register a coordinated extension with a consumer |

For example, a package can publish:

```toml
[project.entry-points."base_cli.commands"]
audit = "acme_cli.audit:register"

[project.entry-points."base_cli.profiles"]
acme = "acme_cli.profile:build_profile"

[project.entry-points."base_cli.plugins"]
telemetry = "acme_cli.telemetry:install"
```

The loaded callable receives the arguments documented by the consuming
application. `base-cli` intentionally discovers metadata without imposing a
single command-tree or profile-construction shape; this keeps Click, Typer,
and consumer-owned composition boundaries independent.

## Typed SDK and compatibility

The supported callable protocols are exported as `CommandExtension`,
`ProfileExtension`, and `PluginExtension`. They are intentionally small:
consumers own the concrete `App`, `CliProfile`, and service composition types,
while plugin packages type-check against a stable callback boundary.

Declare the SDK version and capabilities in the entry-point extras. The
`base-cli-api-v1` extra selects the current protocol version; additional
`base-cli-cap-<name>` extras advertise optional behavior without importing the
plugin:

```toml
[project.entry-points."base_cli.plugins"]
telemetry = "acme_cli.telemetry:install [base-cli-api-v1, base-cli-cap-tracing]"
```

`ExtensionDescriptor.api_version` and `.capabilities` expose this metadata.
`ExtensionDiscovery` rejects an unsupported API version before loading the
entry point and reports the supported versions in the error. Capabilities are
currently **informational inventory metadata**: they do not grant or restrict
permissions and do not sandbox an in-process Python extension. A consumer that
needs a capability policy must inspect the descriptor and make that decision
before calling `load()`.

This is a negotiation boundary, not an installation-order heuristic; the
consumer can select another plugin release or widen its
`supported_api_versions` policy after running its compatibility suite.

An entry point must declare at most one `base-cli-api-vN` extra. Discovery
skips an entry point with malformed metadata on a per-entry-point basis, so a
bad third-party package cannot prevent healthy commands, profiles, or plugins
from being listed and loaded.

## Determinism and safety

Descriptors are ordered by group, entry-point name, distribution, version, and
target value. Duplicate names are an error; installation order is never an
implicit precedence rule. Each descriptor retains distribution/version/extras
metadata for diagnostics and policy decisions.

Discovery is cached per `ExtensionDiscovery` instance. Call `refresh()` after a
runtime environment change. `load_all()` isolates broken third-party imports
and returns an `ExtensionLoadResult` for every descriptor so one broken plugin
does not hide healthy extensions.

Use `allowlist={"base_cli.commands:audit"}` to restrict one entry point, or
`allowlist={"dist:acme-cli"}` to trust all entry points from one distribution.
Distribution allowlist values use the exact installed metadata spelling,
including case; base-cli does not silently normalize case, hyphens, or
underscores for a security decision.
`ExtensionDiscovery(disabled=True)` disables discovery entirely. Bare entry
point names and unqualified distribution names are rejected because they can
silently trust an unintended group or distribution.

Loading uses the exact entry-point source and distribution identity approved by
discovery rather than re-selecting an entry point by a potentially colliding
name/value tuple. If that identity changes before loading, the load fails
closed. An allowlist is a selection boundary, not a sandbox for installed
Python code.

## In-package SDK and public testkit

SDK protocol v1 stays in `base_cli.extensions`; its marker is versioned
independently from the containing package release, under the public
[API compatibility policy](api-stability.md). A separately installed SDK or a
pytest dependency is not required. Capabilities remain descriptive metadata,
not permissions or process isolation.

Use `base_cli.testing.extension_distribution()` to create temporary real
`METADATA` and `entry_points.txt` records. Pass the yielded directory explicitly
to discovery; the fixture changes neither `sys.path` nor global installed
metadata and removes its files on exit. Entry-point targets must refer to
importable fixture functions. The consumer chooses how to invoke each callable:
this helper does not impose an application argument or load untrusted code by
itself.

This standard-library example tests a healthy extension, an incompatible SDK
marker, and an import failure together:

```python
from importlib.metadata import EntryPoint

import base_cli

entries = [
    EntryPoint(name="records", value="json:dumps [base-cli-api-v1]",
               group=base_cli.PLUGIN_ENTRY_POINT_GROUP),
    EntryPoint(name="future", value="json:dumps [base-cli-api-v999]",
               group=base_cli.PLUGIN_ENTRY_POINT_GROUP),
    EntryPoint(name="broken", value="missing_test_extension:install",
               group=base_cli.PLUGIN_ENTRY_POINT_GROUP),
]
with base_cli.testing.extension_distribution(entries, name="example-extension") as directory:
    discovery = base_cli.ExtensionDiscovery(paths=(directory,))
    results = {item.descriptor.name: item for item in discovery.load_all(base_cli.PLUGIN_ENTRY_POINT_GROUP)}
    assert results["records"].ok
    assert not results["future"].ok
    assert not results["broken"].ok
    assert results["records"].value({"safe": True}) == '{"safe": true}'
```

Nest fixtures with different distribution names and pass both directories to
`ExtensionDiscovery(paths=(first, second))` to test collisions and exact
`dist:name` allowlists. The fixture rejects metadata/header/config injection;
malformed entry-point targets can still be supplied deliberately to exercise
discovery's failure handling. Tests must keep extension side effects in
consumer-owned temporary resources: this is a metadata fixture, not a sandbox.

The [nested Click reference package](https://github.com/basefoundry/base-cli/tree/main/examples/nested_click_app) publishes a
real plugin entry point and tests discovery/loading with this public fixture.
Its callback remains consumer-defined. SDK version and capability markers are
read from the literal comma-delimited metadata so supported Python versions
cannot lose hyphenated markers through their stdlib extras tokenizer.

| SDK compatibility dimension | Configured validation |
| --- | --- |
| Python 3.10–3.14 / Linux, macOS, Windows | Runtime suite, including actual distribution metadata and testkit regressions |
| Click 8.1–8.5 / Python 3.10 and 3.14 | Core dependency suite, including extension isolation and unsupported-version rejection |
| Typer 0.25.1, 0.26.0, 0.27.1 and 0.27.2 / Python 3.10–3.14 | Adapter/consumer suite plus actual extension metadata and testkit regressions |
| Typer/Click boundary pairs / Python 3.10 and 3.14 | Same extension checks alongside adapter/consumer tests |
| Installed reference extension / Python 3.13 | Independently installed nested Click reference package and public-testkit tests |

These rows describe the maintained CI matrix, not an independent-adopter claim
or a blanket compatibility promise for arbitrary third-party code. Consult the
actual run for the selected release source; skipped or failed jobs are not
passing evidence.
