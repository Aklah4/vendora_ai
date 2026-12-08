# Runtime Configuration

## Signing keys

Local development may use the development-only defaults in `app.core.config`.
Set `APP_ENV=production` in deployed environments and provide independent,
random `SECRET_KEY` and `JWT_SECRET_KEY` values of at least 32 characters.
Generate them with:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Keep production values in the deployment secret manager or environment, not in
source control. Production startup rejects missing, short, or obvious
placeholder values without logging the values.

## Redis storage

`REDIS_URL` configures the shared JWT revocation client and is also the default
Flask-Limiter storage URI. The revocation client is created once per application
process and uses finite socket-connect and socket timeouts. For an application
running on the host alongside the supplied Docker Compose Redis service, the
local example is `redis://localhost:6379/0`. If the application runs in the same
Docker network, use the Redis service hostname instead of `localhost`.

Production must set `REDIS_URL` to a reachable Redis URI; use `rediss://` when
TLS is required by the deployment. Production fails startup if `REDIS_URL` is
missing or invalid. Revocation checks never fall back to process-local memory:
when Redis is unreachable, protected JWT requests fail closed with `503`.
Tests inject a fake Redis client for JWT revocation; their in-memory
Flask-Limiter storage is separate and is not a revocation fallback.

Set finite positive timeout values with:

- `JWT_REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS` (default `2`)
- `JWT_REDIS_SOCKET_TIMEOUT_SECONDS` (default `2`)

The database URL used for authentication checks must point to the authoritative
PostgreSQL primary, not a read replica or a cache that may lag behind token
version or account-status changes. Database failures during JWT validation also
fail closed with `503`.

Revocation keys expire when the corresponding token expires. Configure the
Redis deployment with persistence and replication appropriate to its recovery
objectives and use `noeviction` for the revocation store. Eviction or data loss
can remove a JTI marker and allow that individual, still-unexpired token to pass
the Redis check again. PostgreSQL `users.token_version` remains the durable
mechanism for invalidating every session for a user; Redis persistence and
replication reduce but do not eliminate individual-revocation loss during
failover.
