from __future__ import annotations

from importlib.metadata import EntryPoint

import base_cli
import pytest


def test_actual_distribution_metadata_loads_public_callable_and_cleans_up() -> None:
    entry = EntryPoint(
        name="records",
        value="json:dumps [base-cli-api-v1, base-cli-cap-records]",
        group=base_cli.PLUGIN_ENTRY_POINT_GROUP,
    )
    with base_cli.testing.extension_distribution([entry], name="my-extension", version="1.2.3") as directory:
        discovery = base_cli.ExtensionDiscovery(paths=(directory,))
        descriptor = discovery.list_plugins()[0]
        assert (descriptor.distribution, descriptor.version, descriptor.api_version) == ("my-extension", "1.2.3", "1")
        assert descriptor.capabilities == ("records",)
        # The consumer chooses the callable arguments. No universal app signature.
        assert discovery.load(base_cli.PLUGIN_ENTRY_POINT_GROUP, "records")({"safe": True}) == '{"safe": true}'
    assert not directory.exists()


def test_fixture_exercises_broken_incompatible_and_healthy_isolation() -> None:
    entries = [
        EntryPoint(name="healthy", value="json:dumps [base-cli-api-v1]", group=base_cli.PLUGIN_ENTRY_POINT_GROUP),
        EntryPoint(
            name="broken", value="base_cli_testkit_missing_module:install", group=base_cli.PLUGIN_ENTRY_POINT_GROUP
        ),
        EntryPoint(name="future", value="json:dumps [base-cli-api-v999]", group=base_cli.PLUGIN_ENTRY_POINT_GROUP),
    ]
    with base_cli.testing.extension_distribution(entries) as directory:
        discovery = base_cli.ExtensionDiscovery(paths=(directory,))
        results = {item.descriptor.name: item for item in discovery.load_all(base_cli.PLUGIN_ENTRY_POINT_GROUP)}
        assert results["healthy"].ok
        assert not results["broken"].ok
        assert isinstance(results["broken"].error.__cause__, ModuleNotFoundError)
        assert not results["future"].ok
        assert isinstance(results["future"].error.cause, base_cli.ExtensionCompatibilityError)
        assert results["healthy"].value([1, 2]) == "[1, 2]"


def test_fixture_is_not_installed_globally() -> None:
    entry = EntryPoint(name="testkit-only-243", value="json:dumps", group=base_cli.PLUGIN_ENTRY_POINT_GROUP)
    with base_cli.testing.extension_distribution([entry]) as directory:
        assert any(
            item.name == "testkit-only-243" for item in base_cli.ExtensionDiscovery(paths=(directory,)).list_plugins()
        )
        assert all(item.name != "testkit-only-243" for item in base_cli.ExtensionDiscovery().list_plugins())


@pytest.mark.parametrize("field", ["name", "version"])
def test_fixture_rejects_metadata_header_injection(field: str) -> None:
    with pytest.raises(ValueError):
        with base_cli.testing.extension_distribution([], **{field: "value\nInjected: true"}):
            pytest.fail("metadata injection was accepted")


@pytest.mark.parametrize("name", ["newline\nentry", "colon:key", "equal=key", "[section]", ""])
def test_fixture_rejects_entry_point_config_injection(name: str) -> None:
    entry = EntryPoint(name=name, value="json:dumps", group=base_cli.PLUGIN_ENTRY_POINT_GROUP)
    with pytest.raises(ValueError):
        with base_cli.testing.extension_distribution([entry]):
            pytest.fail("entry-point injection was accepted")


def test_actual_metadata_collision_requires_explicit_selection() -> None:
    entry = EntryPoint(name="shared", value="json:dumps", group=base_cli.PLUGIN_ENTRY_POINT_GROUP)
    with base_cli.testing.extension_distribution([entry], name="first") as first:
        with base_cli.testing.extension_distribution([entry], name="second") as second:
            discovery = base_cli.ExtensionDiscovery(paths=(first, second))
            with pytest.raises(base_cli.ExtensionCollisionError):
                discovery.load(base_cli.PLUGIN_ENTRY_POINT_GROUP, "shared")
            selected = base_cli.ExtensionDiscovery(paths=(first, second), allowlist={"dist:first"})
            assert selected.load(base_cli.PLUGIN_ENTRY_POINT_GROUP, "shared")({}) == "{}"


@pytest.mark.parametrize(
    "extras", ["base-cli-api-v1,base-cli-api-v2", "base-cli-api-v1,,", "base-cli-api-v1]junk", "base-cli-api-v1[extra"]
)
def test_malformed_real_metadata_does_not_hide_healthy_entry(extras: str) -> None:
    entries = [
        EntryPoint(name="bad", value=f"json:dumps [{extras}]", group=base_cli.PLUGIN_ENTRY_POINT_GROUP),
        EntryPoint(name="good", value="json:dumps [base-cli-api-v1]", group=base_cli.PLUGIN_ENTRY_POINT_GROUP),
    ]
    with base_cli.testing.extension_distribution(entries) as directory:
        discovery = base_cli.ExtensionDiscovery(paths=(directory,))
        assert [item.name for item in discovery.list_plugins()] == ["good"]
        assert discovery.load(base_cli.PLUGIN_ENTRY_POINT_GROUP, "good")({}) == "{}"
