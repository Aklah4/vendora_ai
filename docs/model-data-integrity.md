# Model Data Integrity

## Tenant access

API endpoints must authenticate first, use the authenticated user ID from the
verified token, and query business-owned records through
`app.core.services.tenant_queries.tenant_select`. The helper requires a
database-derived `BusinessContext` (or an authenticated user ID and a requested
business ID that it verifies against the database) and returns a tenant-filtered
SELECT. Current database membership and role take precedence over JWT business
or role claims. Record lookups must filter by both record ID and authenticated
business ID. Never accept a client-supplied user ID or business ID as proof of
identity or membership. Composite foreign keys protect cross-business
references but do not protect reads. PostgreSQL row-level security is a future
defense-in-depth option and is not enabled.

## Location access and assignments

Business capabilities are keyed by `(business_id, capability_key)` and use the
`pending`, `enabled`, and `disabled` states. Disabling a capability changes
availability only; catalog and historical records remain intact.
The model layer currently stores these states but does not enforce them. Future
product operations must verify the same business's `products` capability is
`enabled`; future service operations must verify its `services` capability is
`enabled`. `pending` and `disabled` do not authorize capability-dependent
operations. Implement this check in the future service/API layer without
deleting existing catalog or historical records when a capability is disabled.

`BusinessCapability.updated_by_user_id` is a same-business user reference with
restrictive deletion behavior. Business erasure must account for this reference
and preserve required attribution before removing the updater or capability
record; see the controlled sequence in the tenant data-access guidance.

`UserLocationAccess` grants location-scoped application access to staff users.
The Stage 1 permission map gives owners all permissions. Administrators may
read business and capability information, read all active locations, manage
locations, and manage location-access grants, but may not edit the business
profile or capabilities. Staff may only read assigned location data when they
have an active `UserLocationAccess` row. Inactive locations are not accessible.
`StaffLocation` is separate: it identifies where a staff profile may provide
services. Neither association creates or implies the other. Deactivate these
assignments rather than deleting them when retaining history matters.
Location-access grants and revocations are recorded in the append-only
`location_access_events` table with actor, subject, location, business, action,
and timestamp. The access-row change and audit event are written in one
transaction; callers commit the transaction. The migration refuses downgrade
while audit events exist.
Location deactivation preserves access rows, staff assignments, and appointment
history; it clears the default flag if needed.
Business Management API location creation and updates validate IANA timezone
identifiers. The database only requires a non-null value, so legacy records and
other writers must be validated before location-aware scheduling uses them.

All location associations include `business_id` and use composite foreign keys
to the referenced user/staff and location. An appointment's optional location
reference uses the same-business composite key; existing appointments may
remain locationless. The future booking service must verify an active
`StaffLocation` assignment when creating a new appointment at a location.

## Financial records

Orders and order items are retained through SQLAlchemy session deletes and ORM
bulk deletes. Use `cancelled` or `refunded` order statuses rather than deleting
records. A database FK restricts deleting an order that still has items.
Product/variant deletion detaches catalog references while the order item keeps
its product-name and price snapshots. Direct SQL can bypass ORM delete guards;
database permissions or triggers are needed if that must also be prevented.

## Currency and totals

Business currency is the default for products and new orders. An order persists
its currency as a historical snapshot; line-item amounts are in that order
currency, exposed through the item's `currency` property. A product in a
different currency is rejected when both product and order relationships are
assigned. No exchange-rate conversion occurs.

`subtotal` is merchandise before tax and discount. `tax_amount`,
`discount_amount`, `shipping_amount`, and `additional_charges_amount` are
separate values. `total_amount` is constrained to
`subtotal + tax_amount - discount_amount + shipping_amount +
additional_charges_amount`. Future charge categories must be added to the
calculation and its database constraint together.

## JSON values

Dictionary-valued JSON columns use SQLAlchemy's `MutableDict` wrapper so
top-level in-place updates are tracked. Nested mutable objects should be
replaced or explicitly reassigned if their changes need persistence.
