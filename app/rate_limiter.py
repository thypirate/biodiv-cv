import ipaddress

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import settings


def _limiter_storage_uri() -> str:
    if settings.testing:
        return "memory://"
    auth = ""
    if settings.redis_pwd:
        auth = f"{settings.redis_username or ''}:{settings.redis_pwd}@"
    return f"redis://{auth}{settings.redis_host}:{settings.redis_port}/{settings.redis_db}"


def client_ip(request: Request) -> str:
    """The address to count requests against.

    Forwarding headers are read **only** when the connection came from a peer
    listed in `CVBIO_TRUSTED_PROXIES`. Reached directly, every header is
    client-supplied, so the socket address is used instead.

    Behind a trusted peer there are two sources, in this order:

    1. The header named in `CVBIO_CLIENT_IP_HEADER`, if it holds a valid
       address. The live site needs it, because two proxies sit in front:
       Cloudflare, then Railway's edge. Railway overwrites `X-Real-IP` on every
       public request and fills it with the real client. Do not use
       `CF-Connecting-IP`: Railway passes it through unchanged, so a client
       that skips Cloudflare can forge it.
    2. The *last* `X-Forwarded-For` entry. The list grows left to right and the
       client controls what it sends, so only the entry added by the proxy in
       front of us cannot be forged. This is the client only when exactly one
       proxy is in front. Behind two, it is a proxy address, and clients who
       arrive through the same proxy share one limit.
    """
    peer = get_remote_address(request)
    if not _peer_is_trusted(peer):
        return peer

    if settings.client_ip_header:
        address = _valid_ip(request.headers.get(settings.client_ip_header))
        if address:
            return address

    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        last_hop = forwarded.split(",")[-1].strip()
        if last_hop:
            return last_hop
    return peer


def _valid_ip(value: str | None) -> str | None:
    """The address in its standard form, or None when it is not an address."""
    try:
        return str(ipaddress.ip_address((value or "").strip()))
    except ValueError:
        return None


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
    in_memory_fallback_enabled=False,
)
