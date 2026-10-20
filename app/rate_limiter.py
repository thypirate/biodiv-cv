import ipaddress

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import settings


def _limiter_storage_uri() -> str:
    if not settings.redis_enabled:
        return "memory://"
    auth = ""
    if settings.redis_pwd:
        auth = f"{settings.redis_username or ''}:{settings.redis_pwd}@"
    return f"redis://{auth}{settings.redis_host}:{settings.redis_port}/{settings.redis_db}"


def client_ip(request: Request) -> str:
    """The address to count requests against.

    `X-Forwarded-For` is a list that grows left to right, and **the client
    controls everything it sends**: anything already in the header when the
    request reaches our proxy was either added by a trusted hop or made up.
    Only the *last* entry is appended by the proxy in front of us, from the
    socket it actually accepted, so only the last entry cannot be forged.

    uvicorn runs with `--forwarded-allow-ips='*'`, which makes
    `request.client.host` the *first* entry — convenient for logs, useless as a
    limit key, because one header turns one client into unlimited ones. This
    was not hypothetical: sending a different `X-Forwarded-For` reset the limit
    every time.

    The last entry is only trustworthy if a proxy we trust put it there, so
    the header is read **only** when the connection came from a peer listed in
    `CVBIO_TRUSTED_PROXIES`. Reached directly, every entry is attacker-supplied
    and the socket address is used instead. Trusting the last hop without
    checking the peer is no protection at all: a client talking straight to
    the service simply sends one entry and that entry *is* the last one.

    This rests on exactly one trusted proxy sitting in front, which is how it
    deploys on Railway (`CVBIO_TRUSTED_PROXIES="*"`, since the container is
    reachable only through Railway's edge). Behind two, the last entry is the
    inner proxy and everyone shares a bucket — correct but blunt.
    """
    peer = get_remote_address(request)
    if not _peer_is_trusted(peer):
        return peer

    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        last_hop = forwarded.split(",")[-1].strip()
        if last_hop:
            return last_hop
    return peer


def _peer_is_trusted(peer: str) -> bool:
    trusted = settings.trusted_proxies
    if not trusted:
        return False
    if "*" in trusted:
        return True
    for entry in trusted:
        try:
            if ipaddress.ip_address(peer) in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            if peer == entry:
                return True
    return False


limiter = Limiter(
    key_func=client_ip,
    default_limits=["120/minute"],
    storage_uri=_limiter_storage_uri(),
    in_memory_fallback_enabled=True,
)
