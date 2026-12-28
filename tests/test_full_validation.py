from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(os.name == "posix", "Validation-driver fixtures require POSIX command paths")
class FullValidationResultTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="base-cli-full-validation-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        tests = self.root / "tests"
        tests.mkdir()
        source = Path(__file__).resolve().parent / "full_validate.sh"
        self.driver = tests / "full_validate.sh"
        shutil.copyfile(source, self.driver)
        (tests / "validate.sh").write_text(
            '#!/bin/bash\nif [[ "${FAIL_STAGE:-}" == baseline ]]; then exit 7; fi\n',
            encoding="utf-8",
        )
        self.result = self.root / "result.json"
        # These subprocesses execute the copied driver and JSON writer, not the
        # framework. Do not let parent pytest-cov settings collect from their
        # temporary cwd without the repository's branch-coverage configuration.
        self.environment = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("COV_CORE_") and name not in {"COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG"}
        }
        self.environment.update(PATH=str(self.bin), BASE_CLI_VALIDATION_RESULT=str(self.result))
        for command in ("bash", "mktemp", "rm", "sed"):
            executable = shutil.which(command)
            assert executable is not None, command
            (self.bin / command).symlink_to(executable)
        for command in ("uv", "mypy", "ruff", "node", "bandit", "pip-audit"):
            self.write_command(
                command,
                'if [[ "${FAIL_STAGE:-}" == security && "${0##*/}" == pip-audit ]]; then exit 23; fi\n',
            )
        self.write_command(
            "python",
            'if [[ "$1" == - ]]; then\n'
            '  if [[ "${FAIL_RESULT_WRITE:-}" == 1 ]]; then exit 73; fi\n'
            f'  exec {shlex.quote(sys.executable)} "$@"\n'
            "fi\n"
            'if [[ "${1:-}" == -m && "${2:-}" == pip ]]; then printf "click==8.5.0\\n"; fi\n',
        )

    def write_command(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text("#!/bin/bash\n" + body + "exit 0\n", encoding="utf-8")
        path.chmod(0o755)

    def run_driver(self, *arguments: str, **environment: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/bash", str(self.driver), *arguments],
            cwd=self.root,
            env=self.environment | environment,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    def read_result(self) -> dict[str, object]:
        return json.loads(self.result.read_text(encoding="utf-8"))

    def run_successfully(self) -> dict[str, object]:
        completed = self.run_driver()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        result = self.read_result()
        self.assertEqual(result["status"], "full")
        return result

    def test_failed_new_run_replaces_old_success_for_missing_tool(self) -> None:
        previous = self.run_successfully()
        (self.bin / "uv").unlink()

        completed = self.run_driver()

        self.assertEqual(completed.returncode, 1)
        current = self.read_result()
        self.assertEqual(current["status"], "failed")
        self.assertEqual(current["exit_code"], 1)
        self.assertNotEqual(current["invocation_id"], previous["invocation_id"])

    def test_early_and_late_gate_failures_preserve_exit_status_and_replace_success(self) -> None:
        for stage, exit_code in (("baseline", 7), ("security", 23)):
            with self.subTest(stage=stage):
                previous = self.run_successfully()

                completed = self.run_driver(FAIL_STAGE=stage)

                self.assertEqual(completed.returncode, exit_code, completed.stdout + completed.stderr)
                current = self.read_result()
                self.assertEqual(current["status"], "failed")
                self.assertEqual(current["exit_code"], exit_code)
                self.assertNotEqual(current["invocation_id"], previous["invocation_id"])

    def test_missing_node_reports_partial_with_current_identity(self) -> None:
        previous = self.run_successfully()
        (self.bin / "node").unlink()

        completed = self.run_driver()

        self.assertEqual(completed.returncode, 2)
        current = self.read_result()
        self.assertEqual(current["status"], "partial")
        self.assertEqual(current["exit_code"], 2)
        self.assertEqual(current["skipped"], ["node contract validator"])
        self.assertNotEqual(current["invocation_id"], previous["invocation_id"])

    def test_successful_runs_have_distinct_identity_and_complete_status(self) -> None:
        previous = self.run_successfully()
        current = self.run_successfully()

        self.assertNotEqual(current["invocation_id"], previous["invocation_id"])
        self.assertEqual(current["schema_version"], 1)
        self.assertEqual(current["source_revision"], "unknown")
        self.assertEqual(current["exit_code"], 0)
        self.assertEqual(current["skipped"], [])

    def test_result_write_failure_never_preserves_old_success(self) -> None:
        previous = self.run_successfully()

        completed = self.run_driver(FAIL_RESULT_WRITE="1")

        self.assertEqual(completed.returncode, 73)
        current = self.read_result()
        self.assertEqual(current["status"], "incomplete")
        self.assertNotEqual(current["invocation_id"], previous["invocation_id"])

    def test_secondary_result_write_failure_preserves_primary_gate_exit(self) -> None:
        previous = self.run_successfully()

        completed = self.run_driver(FAIL_STAGE="baseline", FAIL_RESULT_WRITE="1")

        self.assertEqual(completed.returncode, 7)
        current = self.read_result()
        self.assertEqual(current["status"], "incomplete")
        self.assertNotEqual(current["invocation_id"], previous["invocation_id"])

    def test_previous_success_is_invalidated_before_the_first_gate(self) -> None:
        self.run_successfully()
        check = "import json, sys; record = json.load(open(sys.argv[1])); assert record['status'] == 'incomplete'"
        (self.root / "tests" / "validate.sh").write_text(
            f'#!/bin/bash\nexec {shlex.quote(sys.executable)} -c {shlex.quote(check)} "$BASE_CLI_VALIDATION_RESULT"\n',
            encoding="utf-8",
        )

        self.run_successfully()

    def test_result_identifies_revision_and_dirty_source_state(self) -> None:
        revision = "a" * 40
        for dirty, status in ((False, ""), (True, " M pyproject.toml")):
            with self.subTest(dirty=dirty):
                self.write_command(
                    "git",
                    f'if [[ "$1" == status ]]; then printf "%s" {shlex.quote(status)}; '
                    f'else printf "%s" {revision}; fi\n',
                )

                current = self.run_successfully()

                self.assertEqual(current["source_revision"], revision)
                self.assertIs(current["source_dirty"], dirty)

    def test_unwritable_result_destination_fails(self) -> None:
        self.result.mkdir()

        completed = self.run_driver()

        self.assertNotEqual(completed.returncode, 0)

    def test_individual_gate_does_not_replace_full_aggregate_evidence(self) -> None:
        previous = self.run_successfully()

        completed = self.run_driver("--gate", "baseline")

        self.assertEqual(completed.returncode, 0)
        self.assertEqual(self.read_result(), previous)
