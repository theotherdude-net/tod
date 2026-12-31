"""Walk every route the application registers with one session.

The list of routes comes from the application, never from this file, so a route
added later is walked without anyone remembering to list it.
"""

import asyncio
import re
import uuid

from fastapi.routing import iter_route_contexts
from starlette.routing import Route, WebSocketRoute

from app.config import settings
from app.middleware.tenant_context import get_current_user

REFUSAL = "Finish account security setup to continue."
SETUP_ROUTES = frozenset(
    {
        ("POST", "/api/auth/register-srp"),
        ("GET", "/api/auth/emergency-kit-template"),
        ("GET", "/api/auth/me"),
        ("POST", "/api/auth/logout"),
    }
)
NOT_A_SESSION = "not-a-session"
_PLACEHOLDER = re.compile(r"{[^}]+}")
_COOKIE = settings.COOKIE_PREFIX + "access_token"


def _reads_the_session(dependant) -> bool:
    return dependant is not None and (
        dependant.call is get_current_user
        or any(_reads_the_session(inner) for inner in dependant.dependencies)
    )


def registered(app) -> list[tuple[str, str, bool]]:
    """Return (method, path, reads the session) for every registered route.

    A websocket route has the method ``WEBSOCKET``. A kind of route this walk
    cannot call is an error, so that it cannot be passed over in silence.
    """
    found = []
    filler = str(uuid.uuid4())
    for context in iter_route_contexts(app.routes):
        route = context.original_route
        if isinstance(route, WebSocketRoute):
            path = str(
                app.url_path_for(route.name, **dict.fromkeys(route.param_convertors, filler))
            )
            assert path.endswith(_PLACEHOLDER.sub(filler, route.path)), (route.name, path)
            found.append(("WEBSOCKET", path, False))
        elif isinstance(route, Route):
            reads = _reads_the_session(getattr(context, "dependant", None))
            path = _PLACEHOLDER.sub(filler, context.path)
            found.extend((method, path, reads) for method in sorted(context.methods))
        else:
            raise AssertionError(f"The walk cannot call this kind of route: {route!r}")
    return found


def _credentials(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Cookie": f"{_COOKIE}={token}"}


async def _websocket(app, path: str, token: str) -> list[dict]:
    """Offer a websocket with the session cookie and return what the server sent."""
    sent: list[dict] = []
    scope = {
        "type": "websocket",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "scheme": "wss",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"tod.example.test"), (b"cookie", f"{_COOKIE}={token}".encode())],
        "client": ("2001:db8::1", 12345),
        "server": ("tod.example.test", 443),
        "subprotocols": [],
        "state": {},
    }
    offered = iter([{"type": "websocket.connect"}])

    async def receive():
        return next(offered, {"type": "websocket.disconnect", "code": 1006})

    async def send(message):
        sent.append(message)

    try:
        await app(scope, receive, send)
    except Exception as error:  # a handler that ran and broke was still reached
        sent.append({"type": "raised", "error": type(error).__name__})
    return sent


async def _answer(client, method: str, path: str, token: str):
    """Return (status, detail), or None when the server kept the connection open."""
    try:
        # A refusal is immediate. A handler that runs may stream without end.
        response = await asyncio.wait_for(
            client.request(method, path, headers=_credentials(token)), timeout=5
        )
    except TimeoutError:
        return None
    refusal = response.status_code == 403 and method != "HEAD"
    return response.status_code, response.json().get("detail") if refusal else None


async def reach(app, client, token: str) -> list[str]:
    """Return one line for each route where a setup session got further than it may.

    A route that reads the session must answer with the setup refusal, except the
    setup routes, which must not. Such a route may instead reject the address
    itself (404 or 422) before it reads any session, when it answers a value that
    is no session in the same way. Every other route must treat the session
    exactly as it treats a value that is no session at all.
    """
    problems = []
    # Signing out ends the session, so the setup routes come last and sign-out last of all.
    routes = sorted(
        registered(app), key=lambda r: (r[:2] in SETUP_ROUTES, r[1].endswith("/logout"))
    )
    for method, path, reads_session in routes:
        where = f"{method} {path}"
        if method == "WEBSOCKET":
            got = await _websocket(app, path, token)
            if not got or got[0]["type"] != "websocket.close":
                problems.append(f"{where}: was not closed before being accepted: {got}")
            elif got != await _websocket(app, path, NOT_A_SESSION):
                problems.append(f"{where}: the session was read: {got}")
            continue
        got = await _answer(client, method, path, token)
        refused = got == (403, REFUSAL)
        if (method, path) in SETUP_ROUTES:
            if refused or got is None or got[0] == 401:
                problems.append(f"{where}: a setup route answered {got}")
        elif refused:
            continue
        elif reads_session:
            early = got is not None and got[0] in (404, 422)
            if not early or got != await _answer(client, method, path, NOT_A_SESSION):
                problems.append(f"{where}: answered {got}, not the refusal")
        else:
            other = await _answer(client, method, path, NOT_A_SESSION)
            if got is None or other is None or got[0] != other[0]:
                problems.append(f"{where}: answered {got} to the session, {other} to no session")
    return problems
