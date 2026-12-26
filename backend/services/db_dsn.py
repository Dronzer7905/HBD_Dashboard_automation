"""Unified DSN resolution and target environment identity helpers."""

from __future__ import annotations

import hashlib
import os
import urllib.parse
from typing import Any, Dict, Optional

import psycopg2
from dotenv import load_dotenv

DEFAULT_CHA_URL = (
    "postgresql://postgres:Vhk6mbGZnXA7sczJOlFINsUqU6ura5gV50U1kjgtS5VoeSOxw2iRhmXQM23IHVD4"
    "@127.0.0.1:15433/cityhangaround?sslmode=disable"
)
DEFAULT_DASH_URL = (
    "postgresql://team_dev:HBDTeamPass2026%40@127.0.0.1:15432/testpostgrey?sslmode=disable"
)

_ENV_LOADED = False


def ensure_env_loaded() -> None:
    """Load backend/.env once without overriding real process environment variables."""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".env"))
    if os.path.exists(env_path):
        load_dotenv(env_path, override=False)
    _ENV_LOADED = True


def sanitize_dsn(dsn: Optional[str]) -> Optional[str]:
    """Normalize SQLAlchemy psycopg2 scheme and URL-encode literal '@' in passwords."""
    if not dsn:
        return None
    dsn = str(dsn).strip()
    if not dsn:
        return None
    if dsn.startswith("postgresql+psycopg2://"):
        dsn = dsn.replace("postgresql+psycopg2://", "postgresql://", 1)
    if "://" in dsn and "@" in dsn:
        scheme, rest = dsn.split("://", 1)
        auth_host, path = rest.split("/", 1) if "/" in rest else (rest, "")
        if auth_host.count("@") > 1 and ":" in auth_host:
            creds, hostpart = auth_host.rsplit("@", 1)
            user, pwd = creds.split(":", 1)
            dsn = f"{scheme}://{user}:{pwd.replace('@', '%40')}@{hostpart}" + (f"/{path}" if path else "")
    return dsn


def get_dash_url() -> str:
    """Return Dashboard PostgreSQL DSN (OS env takes precedence over backend/.env)."""
    ensure_env_loaded()
    for key in ("DASH_URL", "DATABASE_URL", "SQLALCHEMY_DATABASE_URI"):
        val = sanitize_dsn(os.getenv(key))
        if val and "postgres" in val.lower():
            return val
    return DEFAULT_DASH_URL


def get_cha_url(allow_default: bool = True) -> Optional[str]:
    """Return CityHangAround PostgreSQL DSN (OS env takes precedence over backend/.env)."""
    ensure_env_loaded()
    val = sanitize_dsn(os.getenv("CHA_URL") or os.getenv("CHA_DATABASE_URL"))
    if val:
        return val
    return DEFAULT_CHA_URL if allow_default else None


def describe_target(dsn: Optional[str]) -> Dict[str, Any]:
    """Return safe, non-secret identity metadata and deterministic signature for a DSN."""
    clean = sanitize_dsn(dsn)
    if not clean:
        return {
            "configured": False,
            "host": None,
            "port": None,
            "db_name": None,
            "env_tier": "UNCONFIGURED",
            "target_label": "Not Configured",
            "target_signature": "unconfigured",
            "is_local_tunnel": False,
        }
    parsed = urllib.parse.urlparse(clean)
    host = (parsed.hostname or "unknown").strip()
    port = parsed.port or 5432
    db_name = (parsed.path or "").lstrip("/").split("?")[0] or "postgres"
    is_local = host.lower() in {"127.0.0.1", "localhost", "::1"}
    env_tier_override = (os.getenv("CHA_ENV_LABEL") or "").strip().upper()
    if env_tier_override in {"LIVE", "STAGING", "LOCAL_TUNNEL"}:
        env_tier = env_tier_override
    else:
        env_tier = "LOCAL_TUNNEL" if is_local else "LIVE"
    canonical = f"{host.lower()}:{port}/{db_name.lower()}"
    sig = hashlib.md5(canonical.encode("utf-8")).hexdigest()[:16]
    return {
        "configured": True,
        "host": host,
        "port": port,
        "db_name": db_name,
        "env_tier": env_tier,
        "target_label": f"{env_tier} ({host}:{port}/{db_name})",
        "target_signature": sig,
        "is_local_tunnel": is_local,
    }


def connect_dash(connect_timeout: int = 20, **kwargs):
    """Connect to the Dashboard PostgreSQL database with local-tunnel fallback only for localhost."""
    dsn = get_dash_url()
    try:
        return psycopg2.connect(dsn, connect_timeout=connect_timeout, **kwargs)
    except psycopg2.OperationalError:
        if describe_target(dsn)["is_local_tunnel"] and dsn != DEFAULT_DASH_URL:
            return psycopg2.connect(DEFAULT_DASH_URL, connect_timeout=connect_timeout, **kwargs)
        raise


def connect_cha(connect_timeout: int = 20, allow_default: bool = True, **kwargs):
    """Connect to CityHangAround PostgreSQL; never silently fall back to localhost for a LIVE host."""
    dsn = get_cha_url(allow_default=allow_default)
    if not dsn:
        raise RuntimeError("CHA_URL is not configured.")
    try:
        return psycopg2.connect(dsn, connect_timeout=connect_timeout, **kwargs)
    except psycopg2.OperationalError:
        if allow_default and describe_target(dsn)["is_local_tunnel"] and dsn != DEFAULT_CHA_URL:
            return psycopg2.connect(DEFAULT_CHA_URL, connect_timeout=connect_timeout, **kwargs)
        raise

