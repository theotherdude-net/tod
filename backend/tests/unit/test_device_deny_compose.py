"""Every shipped Compose stack reserves its own service network for the API and the poller."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[3]
SETTING = "${TOD_DEVICE_DENY_CIDRS:-172.30.250.0/24}"


class ComposeLoader(yaml.SafeLoader):
    """Reads Compose merge tags such as !override as the plain value they carry."""


def _plain(loader, _suffix, node):
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_scalar(node)


ComposeLoader.add_multi_constructor("!", _plain)


def load(name):
    return yaml.load((ROOT / name).read_text(), Loader=ComposeLoader)


def test_default_is_the_service_network():
    (pool,) = load("docker-compose.yml")["networks"]["tod"]["ipam"]["config"]
    assert SETTING == "${TOD_DEVICE_DENY_CIDRS:-%s}" % pool["subnet"]


OVERLAYS = ["docker-compose.override.yml", "docker-compose.prod.yml", "docker-compose.staging.yml"]


@pytest.mark.parametrize("overlay", OVERLAYS)
def test_api_and_poller_receive_the_deny_list(overlay):
    stack = load(overlay)
    # The default holds only while the overlay keeps the base file's service network.
    assert "tod" not in (stack.get("networks") or {})
    for service in ("api", "poller"):
        assert "tod" in stack["services"][service]["networks"]
        assert stack["services"][service]["environment"]["TOD_DEVICE_DENY_CIDRS"] == SETTING


@pytest.mark.parametrize("overlay", OVERLAYS)
def test_api_and_poller_receive_the_same_site_networks(overlay):
    """Both read one value, so a network the API approves is the one the poller may reach."""
    for service in ("api", "poller"):
        environment = load(overlay)["services"][service]["environment"]
        assert environment["TOD_VPN_SITE_ROUTES"] == "${TOD_VPN_SITE_ROUTES:-{}}"
