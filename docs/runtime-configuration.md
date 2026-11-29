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

## Rate-limit storage

`REDIS_URL` is used as Flask-Limiter's storage URI. For an application running
on the host alongside the supplied Docker Compose Redis service, the local
example is `redis://localhost:6379/0`. If the application runs in the same
Docker network, use the Redis service hostname instead of `localhost`.

Production must set `REDIS_URL` to a reachable Redis URI; use `rediss://` when
TLS is required by the deployment. The app fails startup if production has no
Redis URI rather than falling back to process-local memory. Tests explicitly
use `memory://` and do not require a Redis server.
