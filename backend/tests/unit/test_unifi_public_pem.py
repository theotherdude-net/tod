"""Check the public certificate field before the TLS client loads the CA bundle."""

import pytest
from fastapi import HTTPException

from app.routers.integrations import public_pem

BEGIN = "-----BEGIN CERTIFICATE-----"
END = "-----END CERTIFICATE-----"
BLOCK = f"{BEGIN}\nQUJD\n{END}"


def test_optional_ca_preserves_bundle_format():
    bundle = BLOCK + "\r\n\r\n" + BLOCK
    assert public_pem("  ") is None
    assert public_pem("\t" + bundle + "\n") == bundle


@pytest.mark.parametrize(
    "value",
    [BEGIN, END, f"{BEGIN}\n{END}", BLOCK + "\nunfinished", "note\n" + BLOCK, BLOCK + "\n" + BEGIN],
)
def test_require_complete_nonempty_public_blocks(value):
    with pytest.raises(HTTPException) as error:
        public_pem(value)
    assert error.value.status_code == 422
    assert error.value.detail == "Only public CA certificates in PEM format are accepted."
