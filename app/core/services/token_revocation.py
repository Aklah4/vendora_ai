import math
import time
import uuid
from datetime import timedelta

from flask import current_app
from redis.exceptions import RedisError

_BLOCKLIST_KEY_PREFIX = "vendora:jwt:revoked:"
_SESSION_KEY_PREFIX = "vendora:jwt:revoked-session:"
_REVOKE_SESSION_SCRIPT = """
local session = redis.call("SET", KEYS[3], "1", "EX", ARGV[3])
if not session then return 0 end
local access = redis.call("SET", KEYS[1], "1", "EX", ARGV[1])
if not access then return 0 end
local refresh = redis.call("SET", KEYS[2], "1", "EX", ARGV[2])
if not refresh then return 0 end
return 1
"""


class RevocationStoreUnavailable(RuntimeError):
    """Raised when the Redis revocation store cannot verify or record a JTI."""


def _redis_client():
    client = current_app.extensions.get("vendora_jwt_redis")
    if client is None:
        raise RevocationStoreUnavailable("JWT revocation storage is unavailable.")
    return client


def _blocklist_key(jti):
    if not isinstance(jti, str) or not jti:
        raise ValueError("A non-empty JWT identifier is required.")
    return f"{_BLOCKLIST_KEY_PREFIX}{jti}"


def _session_key(sid):
    if not isinstance(sid, str) or len(sid) != 36:
        raise ValueError("A canonical UUIDv4 session identifier is required.")
    try:
        parsed_sid = uuid.UUID(sid)
    except ValueError:
        raise ValueError("A canonical UUIDv4 session identifier is required.") from None
    if parsed_sid.version != 4 or str(parsed_sid) != sid:
        raise ValueError("A canonical UUIDv4 session identifier is required.")
    return f"{_SESSION_KEY_PREFIX}{sid}"


def _expiration_ttl(expires_at, now):
    if isinstance(expires_at, bool) or not isinstance(expires_at, (int, float)):
        raise TypeError("A numeric JWT expiration time is required.")
    return max(1, math.ceil(expires_at - now))


def _access_token_lifetime():
    lifetime = current_app.config["JWT_ACCESS_TOKEN_EXPIRES"]
    if isinstance(lifetime, timedelta):
        lifetime = lifetime.total_seconds()
    if (
        isinstance(lifetime, bool)
        or not isinstance(lifetime, (int, float))
        or not math.isfinite(lifetime)
        or lifetime <= 0
    ):
        raise ValueError("JWT_ACCESS_TOKEN_EXPIRES must be a positive duration.")
    return lifetime


def is_jti_revoked(jti):
    key = _blocklist_key(jti)
    try:
        return bool(_redis_client().exists(key))
    except RedisError:
        raise RevocationStoreUnavailable(
            "JWT revocation storage is unavailable."
        ) from None


def is_session_revoked(sid):
    key = _session_key(sid)
    try:
        return bool(_redis_client().exists(key))
    except RedisError:
        raise RevocationStoreUnavailable(
            "JWT revocation storage is unavailable."
        ) from None


def is_token_revoked(jti, sid):
    jti_revoked = is_jti_revoked(jti)
    session_revoked = is_session_revoked(sid)
    return jti_revoked or session_revoked


def revoke_jti(jti, expires_at):
    key = _blocklist_key(jti)
    ttl = _expiration_ttl(expires_at, time.time())
    try:
        stored = _redis_client().set(key, "1", ex=ttl)
    except RedisError:
        raise RevocationStoreUnavailable(
            "JWT revocation storage is unavailable."
        ) from None
    if not stored:
        raise RevocationStoreUnavailable("JWT revocation could not be confirmed.")
    return ttl


def revoke_session_tokens(
    access_jti,
    access_expires_at,
    refresh_jti,
    refresh_expires_at,
    sid,
):
    access_key = _blocklist_key(access_jti)
    refresh_key = _blocklist_key(refresh_jti)
    session_key = _session_key(sid)
    now = time.time()
    access_ttl = _expiration_ttl(access_expires_at, now)
    refresh_ttl = _expiration_ttl(refresh_expires_at, now)
    # Keep the marker through the latest access token a valid refresh can issue.
    session_expires_at = max(
        access_expires_at,
        refresh_expires_at + _access_token_lifetime(),
    )
    session_ttl = _expiration_ttl(session_expires_at, now)

    try:
        result = _redis_client().eval(
            _REVOKE_SESSION_SCRIPT,
            3,
            access_key,
            refresh_key,
            session_key,
            access_ttl,
            refresh_ttl,
            session_ttl,
        )
    except RedisError:
        raise RevocationStoreUnavailable(
            "JWT revocation storage is unavailable."
        ) from None
    if result != 1:
        raise RevocationStoreUnavailable(
            "JWT session revocation could not be confirmed."
        )
    return session_ttl
