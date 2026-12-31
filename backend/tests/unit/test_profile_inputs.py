"""Write contracts shared by device and profile routes."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.credential_profile import CredentialProfileCreate, CredentialProfileUpdate
from app.schemas.device import (
    BulkAddWithProfileRequest,
    DeviceCreate,
    DeviceTagCreate,
    DeviceTagUpdate,
    DeviceUpdate,
)
from app.schemas.snmp_profile import SNMPProfileCreate, SNMPProfileUpdate


@pytest.mark.parametrize(
    "model,fields",
    [
        (CredentialProfileCreate, dict(credential_type="snmp_v1", community="example")),
        (SNMPProfileCreate, dict(profile_data={})),
        (SNMPProfileUpdate, {}),
        (CredentialProfileUpdate, {}),
    ],
)
def test_profile_name(model, fields):
    assert model(name=" a ", **fields).name == "a"
    assert model(name="x" * 255, **fields).name == "x" * 255
    for name in (" ", "x" * 256):
        with pytest.raises(ValidationError, match="Name must be 1-255 characters"):
            model(name=name, **fields)
    if not fields:
        assert model(name=None).name is None


@pytest.mark.parametrize("model", [CredentialProfileCreate, CredentialProfileUpdate])
def test_snmp_levels(model):
    fields = dict(name="test", credential_type="snmp_v3", username="test")
    model(**fields, security_level="no_auth_no_priv")
    with pytest.raises(ValidationError, match="auth_protocol is required"):
        model(**fields, security_level="auth_no_priv")
    fields.update(auth_protocol="SHA256", auth_passphrase="example")
    model(**fields, security_level="auth_no_priv")
    with pytest.raises(ValidationError, match="priv_protocol is required"):
        model(**fields, security_level="auth_priv")
    model(**fields, security_level="auth_priv", priv_protocol="AES128", priv_passphrase="example")


def test_partial_profile_and_categories():
    assert CredentialProfileUpdate(username="new").model_fields_set == {"username"}
    for model, fields in [
        (SNMPProfileCreate, dict(name="test", profile_data={})),
        (SNMPProfileUpdate, {}),
    ]:
        assert model(category="router", **fields).category == "router"
        with pytest.raises(ValidationError, match="Category must be one of"):
            model(category="other", **fields)


def test_device_inputs():
    create = dict(ip_address="192.0.2.1", community="example")
    bulk = dict(credential_profile_id=uuid4(), devices=[dict(ip_address=create["ip_address"])])
    for model, fields in [(DeviceCreate, create), (BulkAddWithProfileRequest, bulk)]:
        assert model(**fields).device_type == "routeros"
        assert model(**fields, device_type="snmp").device_type == "snmp"
        with pytest.raises(ValidationError, match="device_type must be"):
            model(**fields, device_type="unknown")
    for model, fields in [(DeviceCreate, create), (DeviceUpdate, {})]:
        assert model(**fields, snmp_version="v3").snmp_version == "v3"
        with pytest.raises(ValidationError, match="snmp_version must be"):
            model(**fields, snmp_version="v2")
        with pytest.raises(ValidationError, match="tls_mode must be"):
            model(**fields, tls_mode="unknown")
    for model in (DeviceTagCreate, DeviceTagUpdate):
        assert model(name="x", color="#Aa1234").color == "#Aa1234"
        with pytest.raises(ValidationError, match="6-digit hex"):
            model(name="x", color="#abc")
