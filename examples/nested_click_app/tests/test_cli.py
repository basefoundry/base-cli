from __future__ import annotations

import tempfile
from pathlib import Path

import base_cli
from nested_click_app.cli import command


def test_nested_status_is_machine_readable() -> None:
    with tempfile.TemporaryDirectory() as directory:
        result = base_cli.testing.invoke(
            command,
            ["--quiet", "status", "--format", "json"],
            home=Path(directory),
        )

    assert result.exit_code == 0, result.output
    assert '"service":"nested-click"' in result.stdout


def test_plugin_command_is_safe_when_metadata_is_available() -> None:
    with tempfile.TemporaryDirectory() as directory:
        result = base_cli.testing.invoke(
            command,
            ["--quiet", "plugins"],
            home=Path(directory),
        )
    assert result.exit_code == 0, result.output


def test_public_sdk_fixture_loads_real_reference_plugin() -> None:
    from importlib.metadata import EntryPoint

    entry = EntryPoint(
        name="sample",
        value="nested_click_app.plugin:install [base-cli-api-v1, base-cli-cap-metadata]",
        group=base_cli.PLUGIN_ENTRY_POINT_GROUP,
    )
    with base_cli.testing.extension_distribution([entry], name="reference-extension") as directory:
        discovery = base_cli.ExtensionDiscovery(paths=(directory,))
        assert discovery.list_plugins()[0].capabilities == ("metadata",)
        # This consumer deliberately owns a no-argument callback contract.
        assert discovery.load(base_cli.PLUGIN_ENTRY_POINT_GROUP, "sample")() == {"name": "sample", "status": "loaded"}


def test_built_reference_metadata_preserves_sdk_markers() -> None:
    from importlib.metadata import distribution

    published = distribution("base-cli-reference-nested-click").entry_points
    discovery = base_cli.ExtensionDiscovery(entry_points=published)
    descriptor = discovery.list_plugins()[0]
    assert descriptor.api_version == "1"
    assert descriptor.capabilities == ("metadata",)
    assert discovery.load(base_cli.PLUGIN_ENTRY_POINT_GROUP, "sample")() == {"name": "sample", "status": "loaded"}
