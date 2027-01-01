from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="CVBIO_", extra="ignore")

    app_name: str = "Cape Verde Biodiversity Open Data API"
    version: str = "1.0.1"
    api_version: str = "v1"
    country_code: str = "CV"
    repo_url: str = "https://github.com/thypirate/biodiv-cv"

    # Upstream base URLs
    gbif_base: str = "https://api.gbif.org/v1"
    inat_base: str = "https://api.inaturalist.org/v1"
    wikipedia_base: str = "https://en.wikipedia.org/api/rest_v1"
    protected_planet_base: str = "https://api.protectedplanet.net/v3"
    obis_base: str = "https://api.obis.org/v3"
    worms_base: str = "https://www.marinespecies.org/rest"

    # iNaturalist place id for Cape Verde (admin_level 0). Override if it ever changes.
    inat_place_id: int = 9445

    # Optional: unlocks live WDPA protected-area data. Without it the API serves
    # the bundled seed list and says so in the payload.
    protected_planet_token: str | None = None

    # HTTP behaviour
    http_timeout: float = 20.0
    http_retries: int = 2
    user_agent: str = "cv-biodiv-open-data-api/1.0.1 (+https://github.com/)"

    # How long a cached value counts as fresh and is served without asking the
    # upstream at all.
    cache_ttl: int = 900          # 15 min for normal lookups
    cache_ttl_long: int = 86400   # 24 h for near-static reference data
    # A stale value is kept this many times longer, usable only when the
    # upstream fails. 15 min fresh keeps a 3 h fallback; 24 h keeps 12 days.
    cache_fallback_factor: int = 12

    # NoDecode so we can accept a plain comma-separated string as well as JSON.
    # Typing `https://a.example,https://b.example` into a hosting dashboard is
    # the obvious thing to do, and it should not crash-loop the container.
    cors_origins: Annotated[list[str], NoDecode] = ["*"]

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        text = value.strip()
        if text.startswith("["):  # JSON list
            import json

            return json.loads(text)
        return [item.strip() for item in text.split(",") if item.strip()]

    # Which peers may speak for a client. `X-Forwarded-For` is forgeable by
    # anyone who can reach the service directly, so it is honoured only when
    # the connection itself came from one of these. Empty means trust nobody
    # and count requests against the socket address — safe by default, and
    # wrong only in that everyone behind a proxy would share one bucket.
    # On Railway, where the container is reachable only through Railway's
    # edge, set CVBIO_TRUSTED_PROXIES="*".
    trusted_proxies: Annotated[list[str], NoDecode] = []

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def _split_proxies(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return [item.strip() for item in value.split(",") if item.strip()]

    # Header in which the trusted proxy puts the real client address. Needed
    # when another proxy, such as Cloudflare, sits in front of it. Set it only
    # if the proxy overwrites the header on every request; otherwise a client
    # can forge it. On Railway, set CVBIO_CLIENT_IP_HEADER="X-Real-IP".
    client_ip_header: str | None = None

    @field_validator("client_ip_header")
    @classmethod
    def _check_client_ip_header(cls, value: str | None) -> str | None:
        name = (value or "").strip()
        if name.casefold() == "cf-connecting-ip":
            raise ValueError("CF-Connecting-IP can be forged by clients that skip Cloudflare; use X-Real-IP")
        return name or None

    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_username: str | None = None
    redis_pwd: str | None = None
    redis_db: int = 0
    testing: bool = False
    sqlite_path: Path = Path(__file__).resolve().parents[1] / "db" / "cvbio.sqlite3"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
