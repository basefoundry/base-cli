from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "benchmark_integrations.py"
SPEC = importlib.util.spec_from_file_location("benchmark_integrations", SCRIPT)
assert SPEC and SPEC.loader
benchmark = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(benchmark)


def test_summary_preserves_nearest_rank_tail_outlier() -> None:
    assert benchmark.summary([1.0] * 19 + [100.0]) == {"median": 1.0, "p95": 1.0, "max": 100.0}
    assert benchmark.summary([1.0, 2.0, 100.0])["p95"] == 100.0
    with pytest.raises(ValueError):
        benchmark.summary([1.0, 2.0])


def test_cli_rejects_insufficient_measurement_before_optional_imports() -> None:
    completed = subprocess.run([sys.executable, str(SCRIPT), "--iterations", "2"], capture_output=True, text=True)
    assert completed.returncode == 2
    assert "at least 3" in completed.stderr


def test_core_sample_does_not_load_installed_optional_integrations() -> None:
    # Fresh process is necessary: the surrounding test suite may import extras.
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), "--sample-case", "core", "--iterations", "3"],
        capture_output=True,
        text=True,
        # Match pytest's source tree even when CI also installs a wheel.
        env={**os.environ, "PYTHONPATH": str(SCRIPT.parents[1] / "lib" / "python")},
        check=True,
    )
    import json

    report = json.loads(completed.stdout)
    assert report["optional_imports"] == {"rich": False, "telemetry": False}
    assert len(report["warm_invocation_ms"]) == 3
    assert report["cold_first_use_ms"] >= report["cold_import_ms"] > 0
