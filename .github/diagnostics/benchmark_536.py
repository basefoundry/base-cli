"""Branch-only #536 diagnostic; preserve baseline measurements and retain samples."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASELINE = "7ab284ef909efc02f45b731b2bc8a141e6117fdf"
MEASURED_PATHS = ["lib/python/base_cli", "scripts/benchmark_runtime.py", "pyproject.toml", "uv.lock", "VERSION"]


def git(root: Path, *arguments: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *arguments], text=True).strip()


def matches_baseline_blob(expected: bytes, actual: bytes) -> bool:
    """Accept exact bytes or the one Windows checkout transport conversion."""
    return actual == expected or actual == expected.replace(b"\n", b"\r\n")


def verify_measured_files(root: Path) -> dict[str, Any]:
    # Compare committed trees exactly; Linux Git otherwise treats a Windows
    # worktree's CRLF checkout as edited LF source. Never ignore whitespace.
    subprocess.run(["git", "-C", str(root), "diff", "--exit-code", BASELINE, "HEAD", "--", *MEASURED_PATHS], check=True)
    if git(root, "ls-files", "--others", "--exclude-standard", "--", *MEASURED_PATHS):
        raise RuntimeError("Untracked measured source is not a baseline checkout")
    names = git(root, "ls-tree", "-r", "--name-only", BASELINE, "--", *MEASURED_PATHS).splitlines()
    baseline_hashes = {}
    worktree_hashes = {}
    converted = []
    for name in names:
        path = root / name
        if path.is_symlink():
            raise RuntimeError(f"Measured source is unexpectedly symlinked: {name}")
        expected = subprocess.check_output(["git", "-C", str(root), "show", f"{BASELINE}:{name}"])
        actual = path.read_bytes()
        if not matches_baseline_blob(expected, actual):
            raise RuntimeError(f"Measured source differs from baseline blob: {name}")
        if actual != expected:
            converted.append(name)
        baseline_hashes[name] = hashlib.sha256(expected).hexdigest()
        worktree_hashes[name] = hashlib.sha256(actual).hexdigest()
    return {
        "measured_blob_sha256": baseline_hashes,
        "measured_file_sha256": worktree_hashes,
        "exact_lf_to_crlf_checkout_files": converted,
    }


def filesystem_context(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if hasattr(os, "statvfs"):
        info = os.statvfs(path)
        result.update(block_size=info.f_bsize, fragment_size=info.f_frsize)
    mounts = Path("/proc/self/mountinfo")
    if mounts.is_file():
        candidates = []
        for line in mounts.read_text(encoding="utf-8").splitlines():
            fields = line.split()
            mount = Path(fields[4])
            if path == mount or mount in path.parents:
                separator = fields.index("-")
                candidates.append((len(mount.parts), fields[separator + 1]))
        if candidates:
            result["filesystem_type"] = max(candidates)[1]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--iterations", type=int, default=31)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    measured_identity = verify_measured_files(root)
    destination = args.output_dir.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    context = {
        "diagnostic_issue": 536,
        "diagnostic_revision": git(root, "rev-parse", "HEAD"),
        "measured_baseline_revision": BASELINE,
        "measured_source_unchanged": True,
        **measured_identity,
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "iterations_per_scenario": args.iterations,
        "context": {
            name: os.environ.get(name)
            for name in ("RUNNER_OS", "RUNNER_ARCH", "ImageOS", "ImageVersion", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")
        },
        "system": platform.system(),
        "system_release": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "workspace_filesystem": filesystem_context(root),
        "temporary_filesystem": filesystem_context(Path(tempfile.gettempdir()).resolve()),
        "packages": [
            {"name": package["name"], "version": package["version"]}
            for package in json.loads(
                subprocess.check_output([sys.executable, "-m", "pip", "list", "--format=json"], text=True)
            )
        ],
        "diagnostic_note": (
            "Only summary construction is wrapped to retain the already collected samples. "
            "Measured functions, timing boundaries, budgets and comparator set are unchanged. "
            "This diagnostic does not replace required PR-event or release validation."
        ),
    }
    script = root / "scripts" / "benchmark_runtime.py"
    spec = importlib.util.spec_from_file_location("baseline_benchmark_536", script)
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load baseline benchmark")
    benchmark = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(benchmark)
    original_summary = benchmark._summary

    def retain_samples(samples: list[float]) -> dict[str, Any]:
        summary = dict(original_summary(samples))
        # Copy only after measurement and percentile calculation finish.
        summary["diagnostic_samples"] = list(samples)
        return summary

    vars(benchmark)["_summary"] = retain_samples
    sys.argv = [
        str(script),
        "--check",
        "--iterations",
        str(args.iterations),
        "--output",
        str(destination / "benchmark.json"),
    ]
    try:
        status = int(benchmark.main())
        context["benchmark_exit_code"] = status
        return status
    finally:
        context["finished_utc"] = datetime.now(timezone.utc).isoformat()
        (destination / "context.json").write_text(
            json.dumps(context, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    raise SystemExit(main())
