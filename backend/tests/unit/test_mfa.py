"""Passkeys are optional until an organization chooses otherwise."""

import pytest

from app.services import mfa


@pytest.mark.parametrize("role", ["tenant_admin", "operator", "viewer", "super_admin"])
def test_organization_policy_is_scoped_to_its_own_roles(role):
    assert not mfa.required("optional", role)
    assert mfa.required("privileged", role) == (role in ("tenant_admin", "operator"))
    assert mfa.required("everyone", role) == (role != "super_admin")


@pytest.mark.parametrize(
    "origins,base,expected",
    [
        (["https://portal.example.test:8443"], "", "https://portal.example.test:8443"),
        (["https://192.0.2.3"], "", None),
        (["http://portal.example.test"], "", None),
        (["https://portal.example.test", "http://192.0.2.2"], "", None),
        (["https://*.example.test"], "", None),
        (["https://portal.example.test/anything"], "", None),
        (["https://first.example.test", "https://second.example.test"], "", None),
        (
            ["https://first.example.test", "https://second.example.test"],
            "https://first.example.test",
            "https://first.example.test",
        ),
        (["https://portal.example.test@other.example.test"], "", None),
        (["https://[2001:db8::1]"], "", None),
    ],
)
def test_origin_is_a_configured_https_site_and_never_an_ip(origins, base, expected):
    assert mfa.canonical_origin(origins, base) == expected


def test_trusted_ip_can_use_phone_approval_without_enabling_passkeys():
    assert mfa.canonical_origin(["https://192.0.2.3"], "", allow_ip=True) == "https://192.0.2.3"
    assert mfa.canonical_origin(["http://192.0.2.3"], "", allow_ip=True) is None


def test_recovery_is_random_distinct_and_separate_from_the_emergency_kit():
    first = mfa.new_codes()
    second = mfa.new_codes()
    assert len(first) == len(set(first)) == 8
    assert not set(first) & set(second)
    assert all(len(item.replace("-", "")) == 32 for item in first)
    assert all(len(mfa.code_hash(item)) == 32 for item in first)
    assert mfa.code_hash(first[0].lower().replace("-", "")) == mfa.code_hash(first[0])
