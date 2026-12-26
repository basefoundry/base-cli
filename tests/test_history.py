from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from base_cli import history


class _FakeMsvcrt:
    LK_LOCK = 1
    LK_UNLCK = 2

    def __init__(self) -> None:
        self.calls: list[tuple[int, int]] = []

    def locking(self, _fd: int, mode: int, size: int) -> None:
        self.calls.append((mode, size))


class HistoryAppendTests(unittest.TestCase):
    @unittest.skipUnless(os.name != "nt", "POSIX directory mode bits are unavailable on Windows")
    def test_history_directories_and_file_are_private(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "cache" / "app" / "history" / "runs.jsonl"
            history.write_history_record(path, {"run": 1})

            for directory in (path.parent, path.parent.parent, path.parent.parent.parent):
                self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    @unittest.skipUnless(os.name != "nt" and hasattr(os, "O_NOFOLLOW"), "requires POSIX no-follow support")
    def test_append_refuses_symlink_destination(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            victim = root / "victim.jsonl"
            victim.write_text("original\n", encoding="utf-8")
            history_path = root / "history.jsonl"
            history_path.symlink_to(victim)

            with self.assertRaises(OSError):
                history.append_history_line(history_path, "attacker\n")

            self.assertEqual(victim.read_text(encoding="utf-8"), "original\n")

    def test_current_shell_falls_back_to_comspec(self) -> None:
        with mock.patch.dict("os.environ", {"COMSPEC": r"C:\Windows\System32\cmd.exe"}, clear=True):
            self.assertEqual(history.current_shell(), r"C:\Windows\System32\cmd.exe")

    def test_current_shell_prefers_shell(self) -> None:
        with mock.patch.dict(
            "os.environ",
            {"SHELL": "/bin/zsh", "COMSPEC": r"C:\Windows\System32\cmd.exe"},
            clear=True,
        ):
            self.assertEqual(history.current_shell(), "/bin/zsh")

    def test_concurrent_appends_produce_complete_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "history.jsonl"
            lines = [json.dumps({"run": index}) + "\n" for index in range(24)]

            with ThreadPoolExecutor(max_workers=8) as executor:
                list(executor.map(lambda line: history.append_history_line(path, line), lines))

            records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

        self.assertEqual(sorted(record["run"] for record in records), list(range(24)))

    def test_msvcrt_backend_uses_a_private_sidecar_lock(self) -> None:
        fake_msvcrt = _FakeMsvcrt()
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "history.jsonl"
            with mock.patch.object(history, "_fcntl", None), mock.patch.object(history, "_msvcrt", fake_msvcrt):
                history.append_history_line(path, '{"run": 1}\n')

            self.assertEqual(path.read_text(encoding="utf-8"), '{"run": 1}\n')
            self.assertTrue(path.with_name(".history.jsonl.lock").is_file())

        self.assertEqual(fake_msvcrt.calls, [(_FakeMsvcrt.LK_LOCK, 1), (_FakeMsvcrt.LK_UNLCK, 1)])


class PositiveIntegerTests(unittest.TestCase):
    @staticmethod
    def over_limit_decimal() -> str:
        limit = getattr(sys, "get_int_max_str_digits", lambda: 0)()
        if not limit:
            raise unittest.SkipTest("The interpreter decimal conversion safeguard is inactive")
        return "9" * (limit + 1)

    def test_parse_positive_int_names_option_when_conversion_exceeds_digit_limit(self) -> None:
        value = self.over_limit_decimal()
        for option in ("--lines", "--limit", "--retained-runs"):
            with self.subTest(option=option):
                with self.assertRaisesRegex(ValueError, f"Option '{option}' must be a positive integer"):
                    history.parse_positive_int(option, value)

    def test_conversion_limit_failure_is_a_controlled_command_usage_error(self) -> None:
        import click
        from click.testing import CliRunner

        @click.command()
        @click.option("--limit", default="1")
        def command(limit: str) -> None:
            try:
                history.parse_positive_int("--limit", limit)
            except ValueError as error:
                raise click.BadParameter(str(error), param_hint="--limit") from None

        result = CliRunner().invoke(command, ["--limit", self.over_limit_decimal()])

        self.assertEqual(result.exit_code, 2)
        self.assertIn("Option '--limit' must be a positive integer", result.output)
        self.assertNotIn("sys.set_int_max_str_digits", result.output)
        self.assertNotIn("Traceback", result.output)

    def test_parse_positive_int_preserves_invalid_and_zero_diagnostics(self) -> None:
        for value, message in (("", "a positive integer"), ("-1", "a positive integer"), ("0", "greater than zero")):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, f"Option '--limit' must be {message}"):
                    history.parse_positive_int("--limit", value)

    def test_parse_positive_int_rejects_digit_like_non_decimal_characters(self) -> None:
        with self.assertRaisesRegex(ValueError, "Option '--limit' must be a positive integer"):
            history.parse_positive_int("--limit", "²")

    def test_parse_positive_int_accepts_decimal_digits(self) -> None:
        self.assertEqual(history.parse_positive_int("--limit", "١٢"), 12)

    def test_msvcrt_sidecar_initialization_race_is_tolerated(self) -> None:
        fake_msvcrt = _FakeMsvcrt()
        original_write = history.os.write
        calls = 0

        def write_with_initialization_race(fd: int, data: bytes) -> int:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise PermissionError(13, "sidecar is being initialized")
            return original_write(fd, data)

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "history.jsonl"
            with (
                mock.patch.object(history, "_fcntl", None),
                mock.patch.object(history, "_msvcrt", fake_msvcrt),
                mock.patch.object(history.os, "write", side_effect=write_with_initialization_race),
            ):
                history.append_history_line(path, '{"run": 1}\n')

            self.assertEqual(path.read_text(encoding="utf-8"), '{"run": 1}\n')
