"""The server is offered only the kinds of check it can run."""

import uuid

import pytest
from fastapi import HTTPException

from app.routers import checks as routes
from app.services.checks import SERVER_KINDS, Check, Kind, normalize


def test_the_places_list_and_the_refusal_read_one_list():
    assert routes.SERVER_KINDS is SERVER_KINDS
    assert SERVER_KINDS == ["ping", "dns", "http", "tcp", "certificate"]
    assert set(Kind.__args__) - set(SERVER_KINDS) == {"traceroute"}


@pytest.mark.parametrize("agents", [[], [uuid.uuid4()]])
async def test_a_kind_the_server_cannot_run_is_refused_before_anything_is_looked_up(agents):
    check = Check(name="path", kind="traceroute", target="edge.example.net", agents=agents)
    with pytest.raises(HTTPException) as refused:
        await normalize(None, uuid.uuid4(), check)
    assert refused.value.status_code == 422
    assert refused.value.detail == (
        "The TOD server and the supplied remote poller cannot run traceroute checks. "
        "Choose a different check type."
    )
