"""Sign-in helpers that drive the application's own route table.

The shared ``test_app`` fixture mounts a chosen subset of routers. Sign-in rules
have to hold for every route the product registers, so these helpers serve the
real application object with the test database behind it.
"""

import base64
import hashlib
import os
import secrets
import socket
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from ipaddress import IPv6Address, ip_address
from urllib.parse import urlsplit

import jwt
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from srptools import SRPClientSession, SRPContext
from srptools.constants import PRIME_2048, PRIME_2048_GEN

from app.config import settings

PASSWORD = "fake-password-not-a-secret"
NEW_PASSWORD = "fake-replacement-not-a-secret"
HOST = "tod.example.test"
HTTPS_ONLY = f"https://{HOST}"
WITH_PLAIN_HTTP = f"https://{HOST},http://{HOST}"
ACCESS_COOKIE = settings.COOKIE_PREFIX + "access_token"
REFRESH_COOKIE = settings.COOKIE_PREFIX + "refresh_token"
FAKE_BLOB = base64.b64encode(b"fake-key-material").decode()


def local_services_only(monkeypatch) -> None:
    """Refuse any connection except to the services this test run was given.

    A sign-in test that fails open runs real handlers. None of them may reach a
    router, a vendor service or anything else outside the disposable stack.
    """
    urls = [settings.DATABASE_URL, settings.REDIS_URL, settings.NATS_URL]
    urls += [value for name, value in os.environ.items() if name.endswith("_URL")]
    ports = {urlsplit(url).port for url in urls if url} - {None}
    connect = socket.socket.connect
    resolve = socket.getaddrinfo

    def local(host) -> bool:
        try:
            return host in ("localhost", None) or ip_address(host).is_loopback
        except ValueError:
            return False

    def guarded_connect(sock, address):
        if isinstance(address, tuple) and not (local(address[0]) and address[1] in ports):
            raise OSError("sign-in tests reach only the services they were started with")
        return connect(sock, address)

    def guarded_resolve(host, *args, **kwargs):
        if not local(host.decode() if isinstance(host, bytes) else host):
            raise socket.gaierror("sign-in tests resolve loopback names only")
        return resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_resolve)


class Site:
    """One install: the real application, its declared origins and its browsers."""

    def __init__(self, app, stack: AsyncExitStack, monkeypatch) -> None:
        self.app = app
        self._stack = stack
        self._monkeypatch = monkeypatch

    def serve(self, origins: str) -> None:
        self._monkeypatch.setattr(settings, "CORS_ORIGINS", origins)

    async def browser(self, scheme: str = "https") -> AsyncClient:
        """A new client with its own cookie jar and its own rate-limit address."""
        address = IPv6Address((0x20010DB8 << 96) | secrets.randbits(96))
        transport = ASGITransport(app=self.app, client=(str(address), 12345))
        return await self._stack.enter_async_context(
            AsyncClient(transport=transport, base_url=f"{scheme}://{HOST}")
        )


@asynccontextmanager
async def site(service_engine, app_engine, monkeypatch):
    from app.database import app_engine as application_engine
    from app.database import engine as service_pool
    from app.database import get_admin_db, get_db
    from app.main import app
    from app.services import auth

    def sessions(engine):
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        async def dependency():
            async with factory() as session:
                try:
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise

        return dependency

    local_services_only(monkeypatch)
    app.dependency_overrides[get_db] = sessions(app_engine)
    app.dependency_overrides[get_admin_db] = sessions(service_engine)
    try:
        async with Redis.from_url(settings.REDIS_URL, decode_responses=True) as redis:
            monkeypatch.setattr(auth, "_redis", redis)
            async with AsyncExitStack() as stack:
                yield Site(app, stack, monkeypatch)
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_admin_db, None)
        # Handlers that write audit rows use the application's own pools.
        await application_engine.dispose()
        await service_pool.dispose()


async def add_tenant(session: AsyncSession, name: str) -> uuid.UUID:
    from app.models.tenant import Tenant

    tenant = Tenant(name=f"{name}-{uuid.uuid4().hex[:8]}")
    session.add(tenant)
    await session.commit()
    return tenant.id


async def add_account(
    session: AsyncSession,
    tenant_id: uuid.UUID | None,
    role: str,
    *,
    setup_pending: bool = True,
    password: str = PASSWORD,
):
    """Insert an account the way the product stores one before its first sign-in."""
    from app.models.user import User
    from app.services.auth import hash_password

    user = User(
        email=f"{role}-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=hash_password(password),
        name="Synthetic account",
        role=role,
        tenant_id=tenant_id,
        is_active=True,
        must_upgrade_auth=setup_pending,
    )
    session.add(user)
    await session.commit()
    return user


async def add_reset_link(session: AsyncSession, user_id: uuid.UUID) -> str:
    """Store a reset link as the forgot-password route does, and return its token."""
    token = "fake-reset-" + secrets.token_urlsafe(16)
    await session.execute(
        text(
            "INSERT INTO password_reset_tokens (user_id, token_hash, expires_at) "
            "VALUES (:user_id, :token_hash, now() + interval '10 minutes')"
        ),
        {"user_id": user_id, "token_hash": hashlib.sha256(token.encode()).hexdigest()},
    )
    await session.commit()
    return token


def claims(token: str) -> dict:
    return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def set_cookie(response, name: str) -> str | None:
    """Return the Set-Cookie header that sets ``name`` to a value, if any."""
    for header in response.headers.get_list("set-cookie"):
        if header.startswith(f"{name}=") and not header.startswith(f'{name}="";'):
            return header
    return None


async def password_sign_in(client: AsyncClient, email: str, password: str = PASSWORD):
    """Sign in as the web interface does."""
    return await client.post(
        "/api/auth/login?cookie_only=true", json={"email": email, "password": password}
    )


def srp_identity(email: str, password: str = PASSWORD) -> SRPContext:
    return SRPContext(
        email, password, prime=PRIME_2048, generator=PRIME_2048_GEN, hash_func=hashlib.sha256
    )


async def register_setup(client: AsyncClient, email: str, password: str = PASSWORD, **send):
    """Complete the one-time setup with a real verifier and placeholder key material."""
    identity = srp_identity(email, password)
    _, verifier, salt = identity.get_user_data_triplet()
    response = await client.post(
        "/api/auth/register-srp",
        json={
            "current_password": password,
            "srp_salt": salt,
            "srp_verifier": verifier,
            "encrypted_private_key": FAKE_BLOB,
            "private_key_nonce": FAKE_BLOB,
            "encrypted_vault_key": FAKE_BLOB,
            "vault_key_nonce": FAKE_BLOB,
            "public_key": FAKE_BLOB,
            "pbkdf2_salt": FAKE_BLOB,
            "hkdf_salt": FAKE_BLOB,
        },
        **send,
    )
    return response, identity


async def srp_sign_in(client: AsyncClient, email: str, identity: SRPContext):
    """Run the two-step handshake the browser runs after setup."""
    init = await client.post("/api/auth/srp/init", json={"email": email})
    assert init.status_code == 200, init.text
    session = SRPClientSession(identity)
    session.process(init.json()["server_public"], init.json()["salt"])
    proof = session.key_proof
    return await client.post(
        "/api/auth/srp/verify?cookie_only=true",
        json={
            "email": email,
            "session_id": init.json()["session_id"],
            "client_public": session.public,
            "client_proof": proof if isinstance(proof, str) else proof.decode("ascii"),
        },
    )
