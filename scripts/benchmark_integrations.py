#!/usr/bin/env python3
"""Measure opt-in integration costs without changing release performance budgets."""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.metadata
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

CASES = ("core", "rich", "telemetry")


def sample(case: str, iterations: int) -> dict[str, Any]:
    # Keep the import and first invocation inside the measured cold boundary.
    started = time.perf_counter_ns()
    import io
    import tempfile

    import base_cli

    if case == "rich":
        __import__("rich.console")
    elif case == "telemetry":
        __import__("opentelemetry.trace")
    cold_import = (time.perf_counter_ns() - started) / 1_000_000

    class TerminalBuffer(io.StringIO):
        def isatty(self) -> bool:
            return True

    app = base_cli.App(
        name="integration-benchmark",
        log_to_file=False,
        rich=case == "rich",
        telemetry=base_cli.TelemetryOptions() if case == "telemetry" else None,
    )

    @app.command()
    def main(ctx: base_cli.Context[Any, Any, Any]) -> None:
        output = TerminalBuffer()
        base_cli.render_records(
            ({"name": "integration-benchmark", "state": "ready"},),
            requested_format="text",
            columns=(("NAME", "name"), ("STATE", "state")),
            stream=output,
            rich=ctx.rich,
        )
        print(output.getvalue(), end="")

    with tempfile.TemporaryDirectory(prefix="base-cli-integration-benchmark-") as directory:
        home = Path(directory)

        def invoke() -> None:
            result = base_cli.testing.invoke(app, ["--quiet"], home=home)
            if result.exit_code or "integration-benchmark" not in result.stdout:
                raise RuntimeError(f"Measured invocation failed: {result.output}")

        invoke()
        cold = (time.perf_counter_ns() - started) / 1_000_000
        loaded = {
            "rich": "rich.console" in sys.modules,
            "telemetry": "opentelemetry.trace" in sys.modules,
        }
        if case != "core" and not loaded[case]:
            raise RuntimeError(f"{case} did not exercise its optional dependency")
        if case == "core" and any(loaded.values()):
            raise RuntimeError("Core invocation eagerly imported an optional integration")
        warm = []
        for _ in range(iterations):
            started = time.perf_counter_ns()
            invoke()
            warm.append((time.perf_counter_ns() - started) / 1_000_000)
    return {
        "cold_import_ms": cold_import,
        "cold_first_use_ms": cold,
        "warm_invocation_ms": warm,
        "optional_imports": loaded,
    }


def summary(values: list[float]) -> dict[str, float]:
    if len(values) < 3:
        raise ValueError("At least three measured samples are required")
    ordered = sorted(values)
    # Nearest-rank p95; retain all samples so comparisons can be recomputed.
    rank = max(0, (95 * len(ordered) + 99) // 100 - 1)
    return {"median": statistics.median(values), "p95": ordered[rank], "max": ordered[-1]}


def measure(iterations: int) -> dict[str, Any]:
    versions = {name: importlib.metadata.version(name) for name in ("base-cli", "click", "rich", "opentelemetry-api")}
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("COV_CORE_") and key not in ("COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG")
    }
    cases: dict[str, Any] = {}
    for case in CASES:
        samples = []
        for _ in range(iterations):
            completed = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--sample-case", case, "--iterations", str(iterations)],
                env=environment,
                capture_output=True,
                text=True,
                check=True,
            )
            samples.append(json.loads(completed.stdout))
        cold_import = [row["cold_import_ms"] for row in samples]
        cold = [row["cold_first_use_ms"] for row in samples]
        warm = [value for row in samples for value in row["warm_invocation_ms"]]
        cases[case] = {
            "cold_import_ms": summary(cold_import),
            "cold_first_use_ms": summary(cold),
            "warm_invocation_ms": summary(warm),
            "samples": samples,
        }
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[1], text=True
    ).strip()
    return {
        "schema": "base-cli.integration-overhead",
        "schema_version": 1,
        "source_revision": revision,
        "source_dirty": bool(
            subprocess.check_output(["git", "status", "--porcelain"], cwd=Path(__file__).resolve().parents[1])
        ),
        "measured_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "environment": {
            "system": platform.system(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "versions": versions,
        "processes_per_case": iterations,
        "warm_invocations_per_process": iterations,
        "telemetry_provider": "OpenTelemetry API default no-op; no SDK, exporter or network",
        "core_environment": "Optional dependencies installed but disabled; import laziness is verified",
        "performance_gate": False,
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=31)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--sample-case", choices=CASES, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.iterations < 3:
        parser.error("--iterations must be at least 3")
    result = sample(args.sample_case, args.iterations) if args.sample_case else measure(args.iterations)
    encoded = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(encoded, encoding="utf-8")
    else:
        print(encoded, end="")


if __name__ == "__main__":
    main()
