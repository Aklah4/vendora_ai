# Tenant Data Access and Retention

## Tenant-scoped queries

Future API endpoints must authenticate first and obtain the user ID from the
verified authentication context (for example, `get_jwt_identity()`). Never use
a client-supplied user ID as the authenticated identity.

Every query for a business-owned model must go through
`app.core.services.tenant_queries.tenant_select`. Prefer passing the
`BusinessContext` returned by `load_business_context(get_jwt_identity())`.
That context is built from the current database user, membership, business
status, and role; JWT business and role claims are not authorization inputs.
The helper can also accept an authenticated user ID and a requested
`business_id`, but it verifies that ID against the current database context
before returning a SELECT filtered by `business_id`. Execute the result with
`db.session.scalars(statement)`. Record lookups must include both the record ID
and the context's business ID; never fetch an unrestricted record by ID and
check its tenant afterward.
Do not use unscoped `Model.query`, `db.session.get`, or direct SELECT statements
for business-owned records in API handlers. Apply the same rule to related
queries and subqueries.

`app.core.services.authorization.authorize_business_permission` checks an
explicit role-to-permission map. Owners receive all Stage 1 permissions.
Administrators may read business and capability information, read all active
locations, manage locations, and manage location-access grants; they may not
edit the business profile or capabilities. Staff receive only
`location.data.read_assigned`, and only for locations with an active
`UserLocationAccess` grant. Unknown roles and permissions are denied.
`require_business_permission` and `require_location_permission` provide
JWT-protected decorators. Business-management routes expose profile,
capabilities, settings, and location management under `/api/v1/business`.
They use the same permissions and trusted business context.

The current `User` model associates a user with one business. If users later
belong to multiple businesses, replace the equality check with a persisted
membership model and verify membership there. Composite foreign keys protect
tenant consistency for writes and relationships; they do not restrict reads.
PostgreSQL row-level security may be added as defense in depth later, but it is
not enabled by this model layer.

## Location-scoped access

Owners and administrators with the explicit permissions above receive
business-wide access to active locations. Staff require an active
`UserLocationAccess` row for each location they may access; no row means no
location access. `StaffLocation` is a separate scheduling assignment and does
not grant application access. A user-location grant does not assign that
person's staff profile to provide services at the location. Every location
authorization also verifies that the location belongs to the current business
and is active; an active grant does not authorize access to an inactive or
cross-business location.

`location_access.grant_user_location_access` and
`revoke_user_location_access` update the access row and append a
`location_access_events` audit record in the same SQLAlchemy transaction. The
caller commits that transaction promptly. Grant and revoke operations lock the
business, target user, location, and access row in that order. Location changes
lock the business before the location, so grants cannot race deactivation.
This serializes first-time grants for that user and
avoids making decisions from stale session-cached access state. Repeating an
already-satisfied grant or revocation does not create a duplicate event. Audit
records store the actor, the affected user, location, business, action, and
timestamp; same-business foreign keys protect their identity. ORM guards and a
PostgreSQL trigger reject audit updates and deletes; the trigger also rejects
truncation. A database owner can alter triggers, so deployment roles should
not own the table or have DDL privileges. The migration refuses downgrade
while audit events remain. The model layer's composite
foreign keys prevent cross-business writes but do not implement read
authorization.

Authorization errors use generic responses: missing or invalid JWTs remain
401, insufficient role permissions return 403, and missing, inactive,
cross-business, or inaccessible resources return a concealed 404.

## Financial and conversation history

Orders and order items are retained through normal SQLAlchemy session deletes
and ORM bulk deletes. Cancel or refund an order by changing its status; do not
delete it. Product deletion detaches product/variant references while retaining
the order item's product-name and price snapshots.

Deleting a conversation intentionally deletes its messages. Deleting a business
can cascade to its conversations and messages, while existing orders,
subscriptions, or usage records restrict business deletion. Apply an explicit
retention or tenant-erasure policy before exposing deletion operations.

Location access grants and staff-location assignments restrict hard deletion
of referenced locations. Location deactivation preserves these associations,
and their presence may also prevent future business deletion or erasure.

Business erasure must use an explicit, controlled sequence:

1. Authorize the request, block new access and writes, and identify applicable
   retention requirements, legal holds, and audit obligations.
2. Inventory dependent records. Financial records and appointments may need to
   be retained, archived, or anonymized under policy; location grants and staff
   assignments must be handled before deleting referenced locations.
3. Preserve capability-change attribution before removing an updater or
   capability record. `BusinessCapability.updated_by_user_id` is nullable but
   has a same-business `ON DELETE RESTRICT` reference. Retain the updater while
   attribution is required, or archive the required audit information before
   clearing that reference or removing its capability row. Do not silently
   null it or rely on a cascade to preserve audit history.
4. Resolve restrictive references in dependency order, retaining or
   anonymizing historical data where required. Verify that no restrictive
   references remain before deleting or anonymizing the business.

Do not expose business deletion based on an unrestricted cascade or assume
deactivation removes dependent records. The sequence must follow the approved
retention policy; this guidance does not implement an erasure workflow.

Other ORM-only retention guards do not protect direct SQL issued outside
SQLAlchemy sessions.

## Currency

`Business.currency` is the default for newly associated products and orders.
An order stores its own currency snapshot. An order item's amounts are in the
parent order's currency; the item does not store a second currency. Product
and order currencies must match when both relationships are assigned; no
currency conversion is performed.

`subtotal` is merchandise before tax and discount. `tax_amount`,
`discount_amount`, `shipping_amount`, and `additional_charges_amount` are
separate amounts. `total_amount` must equal subtotal plus tax, shipping, and
additional charges, less discount. Any further charge category must be added to
that formula explicitly.
