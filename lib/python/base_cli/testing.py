from __future__ import annotations

import configparser
import inspect
import os
import re
import sys
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from importlib.metadata import EntryPoint
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, Any, cast

from .paths import use_working_dir

if TYPE_CHECKING:
    from click.testing import Result


__all__ = ["extension_distribution", "invoke"]


class _ExtensionMetadataParser(configparser.ConfigParser):
    def optionxform(self, optionstr: str) -> str:
        return optionstr


@contextmanager
def extension_distribution(
    entry_points: Iterable[EntryPoint],
    *,
    name: str = "test-extension",
    version: str = "0.0.0",
) -> Iterator[Path]:
    """Yield isolated, real distribution metadata for an extension test.

    Pass the yielded path to ``ExtensionDiscovery(paths=(directory,))``. Targets
    refer to importable consumer-owned fixtures; this helper installs no package,
    imports no extension and changes neither sys.path nor global discovery.
    Callable invocation and assertions remain owned by the consumer. Only the
    standard library is required, so unittest and pytest consumers can both use it.
    """

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
        raise ValueError("Fixture distribution name must be a safe metadata name")
    if not version.strip() or "\r" in version or "\n" in version:
        raise ValueError("Fixture version must be a single nonempty metadata value")
    config = _ExtensionMetadataParser(interpolation=None)
    for entry in entry_points:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", entry.group):
            raise ValueError("Fixture entry-point group must be a safe section name")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", entry.name):
            raise ValueError("Fixture entry-point name must be a safe option name")
        if not entry.value.strip() or "\r" in entry.value or "\n" in entry.value:
            raise ValueError("Fixture entry-point target must be a single nonempty value")
        if not config.has_section(entry.group):
            config.add_section(entry.group)
        if config.has_option(entry.group, entry.name):
            raise ValueError("Duplicate fixture entry points need separate distributions")
        config.set(entry.group, entry.name, entry.value)
    with tempfile.TemporaryDirectory(prefix="base-cli-extension-fixture-") as temporary:
        directory = Path(temporary)
        metadata = directory / "fixture.dist-info"
        metadata.mkdir()
        (metadata / "METADATA").write_text(
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", encoding="utf-8"
        )
        with (metadata / "entry_points.txt").open("w", encoding="utf-8") as stream:
            config.write(stream)
        yield directory


_INVOKE_CWD_LOCK = RLock()


# pylint: disable=too-many-arguments
def invoke(
    app: Any,
    args: list[str] | None = None,
    home: Path | None = None,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    *,
    reraise_unexpected: bool = False,
) -> Result:
    """Invoke an app through the production ``run_app`` boundary."""

    cwd_path = Path(cwd).expanduser().resolve() if cwd is not None else None
    invocation_argv = list(args or [])

    try:
        from click import testing as click_testing
    except ImportError as exc:
        raise RuntimeError("Click is required for base_cli.testing. Install it with 'pip install click'.") from exc
    CliRunner = click_testing.CliRunner

    invoke_env = dict(env or {})
    if home is not None:
        invoke_env.setdefault("HOME", str(home))
        invoke_env.setdefault("USERPROFILE", str(home))
        invoke_env.setdefault("LOCALAPPDATA", str(home / "AppData" / "Local"))
        invoke_env.setdefault("XDG_CACHE_HOME", str(home / ".cache"))
        invoke_env.setdefault("BASE_CLI_CACHE_DIR", str(home / ".cache"))
    runner_kwargs = {}
    if "mix_stderr" in inspect.signature(CliRunner).parameters:
        runner_kwargs["mix_stderr"] = False
    runner = cast(Any, CliRunner)(**runner_kwargs)
    command = _RunAppInvocation(
        app,
        invocation_argv,
        reraise_unexpected=reraise_unexpected,
    )
    with _INVOKE_CWD_LOCK:
        if cwd_path is None:
            with use_working_dir(None):
                return cast("Result", runner.invoke(command, [], env=invoke_env))

        with use_working_dir(cwd_path):
            original_cwd = Path.cwd()
            os.chdir(cwd_path)
            try:
                return cast("Result", runner.invoke(command, [], env=invoke_env))
            finally:
                os.chdir(original_cwd)


class _RunAppInvocation:
    """Minimal command interface used only by ``CliRunner.invoke``."""

    name = "base-cli-testing-invoke"

    def __init__(
        self,
        app: Any,
        argv: list[str],
        *,
        reraise_unexpected: bool,
    ) -> None:
        self._app = app
        self._argv = tuple(argv)
        self._reraise_unexpected = reraise_unexpected

    def main(self, *_args: Any, **_kwargs: Any) -> None:
        from .app import run_app

        status = run_app(
            self._app,
            list(self._argv),
            reraise_unexpected=self._reraise_unexpected,
        )
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except Exception:  # pylint: disable=broad-exception-caught
                pass
        raise SystemExit(status)
