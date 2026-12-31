"""Bounds and cleanup for an anonymous sign-in request."""

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.services import phone_signin as phone


async def test_never_overwrite_a_live_phone_request_or_loop_forever():
    redis = AsyncMock()
    redis.set.return_value = False
    with pytest.raises(HTTPException) as err:
        await phone.start(redis, "https://tod.example.test")
    assert err.value.status_code == 503
    assert 0 < redis.set.await_count <= 5
    for call in redis.set.await_args_list:
        assert call.kwargs == {"ex": 120, "nx": True}


async def test_reservation_expires_without_progress():
    redis = AsyncMock()
    redis.set.return_value = True
    request = await phone.start(redis, "https://tod.example.test")
    assert request.expires_in == 120
    assert request.phone_secret not in str(redis.set.await_args)
    assert request.code not in str(redis.set.await_args)
    assert len(request.phone_secret) == 43
