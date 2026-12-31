"""Addresses people really sign in with on an internal network."""

import pytest
from pydantic import ValidationError

from app.schemas import LoginRequest


@pytest.mark.parametrize("domain", ["company.local", "tod.test", "noc.example.com"])
def test_an_address_the_installer_accepts_can_sign_in(domain):
    """setup.py takes admin@company.local, so the sign-in page has to take it as well."""
    assert LoginRequest(email=f"admin@{domain}", password="x").email == f"admin@{domain}"


@pytest.mark.parametrize("address", ["admin", "admin@", "a b@example.com", "admin@example..com"])
def test_text_that_is_no_address_is_still_refused(address):
    with pytest.raises(ValidationError):
        LoginRequest(email=address, password="x")
