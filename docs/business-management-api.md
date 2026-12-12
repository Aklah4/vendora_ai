# Business Management API

The business management endpoints use the authenticated user's active
`BusinessContext`. Clients must not send a business ID or user attribution
field. Business reads and writes remain tenant-scoped, and inaccessible
locations return the same `404` response as missing locations.

## Endpoints and permissions

| Method | Path | Permission |
|---|---|---|
| GET | `/api/v1/business` | `business.read` |
| PATCH | `/api/v1/business` | `business.manage` |
| GET | `/api/v1/business/capabilities` | `capabilities.read` |
| PUT | `/api/v1/business/capabilities` | `capabilities.manage` |
| GET | `/api/v1/business/settings` | `business.read` |
| PATCH | `/api/v1/business/settings` | `business.manage` |
| POST | `/api/v1/business/locations` | `locations.manage` |
| GET | `/api/v1/business/locations` | `locations.read_all` |
| GET | `/api/v1/business/locations/{location_id}` | `locations.read_all` |
| PATCH | `/api/v1/business/locations/{location_id}` | `locations.manage` |
| DELETE | `/api/v1/business/locations/{location_id}` | `locations.manage` |

The existing Stage 1 permission map grants business and capability management
to owners only; owners and admins can read those resources and manage locations.
Staff do not receive these permissions.

## Request behavior

Business profile PATCH accepts only profile fields already stored on
`Business`. Nullable contact and address fields can be cleared with `null`.
`slug`, status, business IDs, and user attribution are not writable.

Capabilities PUT requires both `products` and `services`, each set to `enabled`
or `disabled`. `pending` is returned until the first configuration and is not a
valid PUT value. Both capabilities may be disabled. The first successful
configuration sets `capabilities_configured_at`; later changes preserve it and
update the capability rows' existing `updated_at` timestamps. Disabling a
capability does not delete catalog or historical data.

The reusable `require_enabled_capability(context, capability_key)` service
guard distinguishes `pending` from `disabled`. There are currently no product
or service management API/service operations in this repository to wire it
into; future catalog operations must call the guard at their application
service boundary.

Settings PATCH may update timezone, currency, and business hours. Currency is
restricted to the explicit ISO 4217 allowlist `CAD`, `EUR`, and `USD`; the API
does not accept arbitrary three-letter values. Timezones must be valid IANA
timezone identifiers. When `business_hours` is supplied, it replaces the
entire week and must contain each day exactly once (`0` Monday through `6`
Sunday). Closed days have no intervals. Open days require one or more
non-overlapping `HH:MM` or `HH:MM:SS` intervals; fractional seconds up to six
digits are also accepted to preserve existing values. Overnight intervals are
not supported.
Settings GET returns stored days and a `complete` flag, which is true only
when all seven days have a stored schedule. If legacy records contain both a
closed record and open intervals for a day, GET returns `is_closed: true` and
the intervals together without changing the records. A weekly replacement
must resolve that conflict by choosing either closed or open. Settings reads
take a shared business-row lock so timezone, currency, and hours are consistent
with settings changes made through the application service.

Location DELETE is a soft deactivation and preserves assignments and history.
Location PATCH requires the current strong ETag from GET or POST:

```http
If-Match: "location-v3"
```

The version is checked while holding the business and location row locks, in
that order. Missing `If-Match` returns `428`; a stale version returns `412`.
Malformed ETags return `400`. A successful location update returns its new
ETag.

## Error responses

Errors use the shared `{"error": {"code": "...", "message": "...", ...}}`
shape. Invalid input returns `400`, unsupported content types return `415`,
permission failures return `403`, concealed or missing resources return `404`,
and persistence failures return `503`. Capability guards return `409` with
distinct `capability_pending` or `capability_disabled` codes.

All writes are committed by the HTTP boundary before a success response is
returned. The APIs use the existing `Business`, `BusinessCapability`,
`BusinessLocation`, and `BusinessHours` models and introduce no schema change.
