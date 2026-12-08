# Authentication

## Registration and email uniqueness

Each user belongs to exactly one business. User email addresses are normalized
to lowercase and trimmed, and are globally unique across all businesses.
Registration creates the business and its owner atomically; the client cannot
choose the business ID, role, account status, or email-verification state.

The migration from business-scoped to global email uniqueness checks for
duplicate normalized addresses before changing constraints. If duplicates
exist, the migration stops and asks an operator to resolve them manually. It
does not delete, merge, or reassign accounts.

## Login and tokens

`POST /api/v1/auth/login` accepts an email and password. Active users belonging
to active businesses may log in. Email verification is not currently required:
the registration flow sets `email_verified` to false and verification is a
future phase. Invalid credentials and ineligible accounts receive the same
generic `401` response.

Successful login returns a 15-minute access token in JSON and sets the
30-day refresh token in an HttpOnly cookie. The refresh token is not included
in the JSON response and is not available to JavaScript. The response also
includes a CSRF token; it is not an authentication credential and cannot be
used without the refresh cookie.

Each successful login creates a cryptographically random UUIDv4 session ID
(`sid`). The access and refresh tokens from that login contain the same SID.
The SID is separate from each token's JTI: a JTI identifies one token, while
the SID identifies the login session. A new login creates a new SID; refreshing
does not. The refresh endpoint copies the SID only from the verified refresh
token and ignores client-supplied SID values.

Send the access token in the `Authorization: Bearer <token>` header when calling
protected APIs. Keep it in application memory rather than browser persistent
storage. Tokens identify the user and carry server-derived business ID and role
claims plus the user's current `token_version`. JWT role and business claims
are not authorization authority; protected endpoints must load current
membership and permissions from the database and scope database queries.

Every protected access- or refresh-token request checks the JTI against Redis
and checks the SID, token version, and current user/business status against the
database primary. The SID must be a canonical UUIDv4. A missing or malformed
SID, missing or mismatched token version, deleted user, inactive or suspended
user, or inactive business is rejected. Tokens issued before SID validation
was enabled do not contain a SID and are rejected; users must log in again.
Tokens issued before version claims are enforced are also rejected. A role or
business claim that is stale does not grant access: authorization uses current
database membership and role.

Malformed, expired, missing, revoked, or otherwise invalid JWT credentials
receive a generic `401` response. If Redis or the database cannot verify a
token, authentication fails closed with a generic `503`; unexpected server
errors remain server errors. These responses do not disclose the account's
status or infrastructure details.

## Refresh cookies and CSRF

`POST /api/v1/auth/refresh` reads the refresh JWT only from the configured
cookie. Flask-JWT-Extended verifies its signature, expiration, type, and CSRF
header. The backend then reloads the user and business and checks that both are
still active. New access-token business and role claims come from those current
database records, not from claims in the refresh JWT. A successful refresh
preserves the verified refresh token's SID and reissues the same refresh token
at the current cookie path without extending its remaining lifetime.

The refresh cookie is HttpOnly, host-only by default, restricted to
`/api/v1/auth`, and has a Max-Age matching the refresh token's remaining
lifetime. On login, the server also expires the legacy cookie at
`/api/v1/auth/refresh`. A refresh accepted from that legacy path is migrated to
the current path and the legacy cookie is expired. The separate CSRF cookie is
intentionally readable by JavaScript; its value must be sent in the
`X-CSRF-TOKEN` header. The server compares that value with the CSRF claim in
the signed refresh JWT. The CSRF value alone cannot authenticate a request.

`GET /api/v1/auth/refresh/csrf` validates the refresh cookie and current
account status, then returns only the CSRF token with `Cache-Control:
no-store`. It does not expose or rotate the refresh JWT. This endpoint lets a
separate frontend recover the CSRF value after a page reload when browser
same-origin rules prevent it from reading the API host's CSRF cookie.

React should send cookies explicitly and attach the CSRF header:

```js
const csrfResponse = await fetch(`${API}/api/v1/auth/refresh/csrf`, {
  credentials: "include",
});
const { csrf_token } = await csrfResponse.json();

const response = await fetch(`${API}/api/v1/auth/refresh`, {
  method: "POST",
  credentials: "include",
  headers: { "X-CSRF-TOKEN": csrf_token },
});
const { access_token } = await response.json();
```

With Axios, use `withCredentials: true` and set the same `X-CSRF-TOKEN`
header. Do not store the refresh JWT in `localStorage` or `sessionStorage`.

Credentialed CORS uses only the explicit `CORS_ORIGINS` allow-list; wildcard
origins are rejected. Configure the React origin in the backend environment.
Flask-CORS handles OPTIONS preflight requests, and the browser request must use
`credentials: "include"` (or Axios `withCredentials: true`).

`JWT_COOKIE_SAMESITE` defaults to `Lax`, which is appropriate for same-site
frontends such as separate localhost ports or same-site subdomains. For a
genuinely cross-site frontend/API deployment, configure `SameSite=None`; the
cookie must also be Secure, which is enforced in production. Keep
`JWT_COOKIE_DOMAIN` unset unless a shared domain is deliberately required.
Cross-site cookies may still be blocked by browser third-party-cookie policies;
a same-site deployment or backend-for-frontend proxy is more reliable.

## Logout and revocation

`POST /api/v1/auth/logout` requires an access token in the Bearer header and a
refresh token in the HttpOnly cookie. The refresh cookie's CSRF header is
required. The two verified tokens must have the same subject, token version,
and SID. The server then atomically writes both token JTIs and the
`vendora:jwt:revoked-session:<sid>` marker in Redis. The marker invalidates all
tokens in that login session, including access tokens issued by earlier
refreshes. Other login sessions have different SIDs and remain valid. A `204`
response is returned only after Redis confirms all three writes; then the
current and legacy refresh-cookie paths and the CSRF cookie are cleared.

The Redis Lua script writes the SID marker first. If Redis reports a later
write failure, the endpoint returns `503` and does not clear cookies or report
success, but the marker may already have invalidated the entire session. If a
Redis acknowledgement is lost, the operation may have completed even though
the client receives `503`; retrying with the same tokens may then receive
`401`, so the user may need to log in again. If Redis did not execute the
script, the same request can be retried after service recovery. There is no
in-memory fallback.

The three-key Lua operation assumes a Redis deployment that permits a script to
access these keys together, such as a standalone Redis primary. The current
JTI and SID key names do not share a Redis Cluster hash tag, so a standard
Redis Cluster may reject the script with `CROSSSLOT`; that fails closed as
`503`. Verify the Redis topology before deployment. This key layout has not
been redesigned for Redis Cluster.

The session marker lasts until after the presented access token expires and
after a refresh token could no longer issue an access token with the configured
access-token lifetime. This accounts for a refresh request already in flight
when logout begins. Redis persistence, replication, and a `noeviction` policy
are still required operational safeguards; failover or data loss can otherwise
lose revocation state.

`POST /api/v1/auth/logout-all` requires a valid access Bearer token. It
atomically increments the user's durable `token_version` in PostgreSQL and
commits before returning `204`; it then clears the current and legacy refresh
cookies and CSRF cookie. All older access and refresh tokens fail the next
database-backed token-version check. A new login receives the new version.
Database failures return `503` without clearing cookies or reporting success.
Requests that completed token validation before the version increment commits
may finish; subsequent validations reject the old tokens.

Malformed, expired, missing, revoked, mismatched, or otherwise invalid
credentials receive a generic `401`. Redis or database validation failures
return a generic `503`; unexpected server failures remain `500`.

Login attempts are limited to five per minute per client IP using Flask-Limiter.
The application uses its configured limiter storage; tests use in-memory
storage and do not require Redis.

## Token lifetime configuration

The defaults are configurable with these environment variables, whose values
are seconds:

- `JWT_ACCESS_TOKEN_EXPIRES_SECONDS` (default `900`)
- `JWT_REFRESH_TOKEN_EXPIRES_SECONDS` (default `2592000`)
- `JWT_REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS` (default `2`)
- `JWT_REDIS_SOCKET_TIMEOUT_SECONDS` (default `2`)
- `JWT_COOKIE_SAMESITE` (default `Lax`; use `None` only with Secure cookies)
- `JWT_COOKIE_DOMAIN` (unset by default; host-only cookies)
- `JWT_REFRESH_COOKIE_NAME` (default `vendora_refresh_token`)
- `JWT_REFRESH_CSRF_COOKIE_NAME` (default `vendora_refresh_csrf`)
- `JWT_REFRESH_CSRF_COOKIE_PATH` (default `/`)
- `JWT_REFRESH_CSRF_HEADER_NAME` (default `X-CSRF-TOKEN`)

Refresh-cookie paths are fixed for the migration: the current path is
`/api/v1/auth` and the legacy path being expired is `/api/v1/auth/refresh`.

Keep the JWT signing key secret. Production requires `REDIS_URL` for JWT
revocation and Redis-backed limiter storage, plus explicit non-wildcard
`CORS_ORIGINS`; no frontend production domain is assumed by the application.
Redis stores revoked JTIs and session markers with expirations that cover the
tokens they invalidate. Configure persistence and replication for the
deployment, and use a `noeviction` policy for the revocation store so live
revocation keys are not evicted. Persistence and replication reduce risk but
cannot guarantee that a revocation survives every Redis data-loss or failover
scenario.
