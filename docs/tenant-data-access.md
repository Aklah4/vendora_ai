# Tenant Data Access and Retention

## Tenant-scoped queries

Future API endpoints must authenticate first and obtain the user ID from the
verified authentication context (for example, `get_jwt_identity()`). Never use
a client-supplied user ID as the authenticated identity.

Every query for a business-owned model must go through
`app.core.services.tenant_queries.tenant_select`. Pass the requested
`business_id`; the helper loads the authenticated user's active membership,
rejects inactive users, inactive businesses, and cross-business requests, and
returns a SELECT filtered by that business. When an operation is role-restricted,
pass `required_roles`; the helper checks the user's current database role rather
than a role claim copied into a JWT. Execute the result with
`db.session.scalars(statement)`.
Do not use unscoped `Model.query`, `db.session.get`, or direct SELECT statements
for business-owned records in API handlers. Apply the same rule to related
queries and subqueries.

The current `User` model associates a user with one business. If users later
belong to multiple businesses, replace the equality check with a persisted
membership model and verify membership there. Composite foreign keys protect
tenant consistency for writes and relationships; they do not restrict reads.
PostgreSQL row-level security may be added as defense in depth later, but it is
not enabled by this model layer.

## Financial and conversation history

Orders and order items are retained through normal SQLAlchemy session deletes
and ORM bulk deletes. Cancel or refund an order by changing its status; do not
delete it. Product deletion detaches product/variant references while retaining
the order item's product-name and price snapshots.

Deleting a conversation intentionally deletes its messages. Deleting a business
can cascade to its conversations and messages, while existing orders,
subscriptions, or usage records restrict business deletion. Apply an explicit
retention or tenant-erasure policy before exposing deletion operations.

The ORM guards do not protect direct SQL issued outside SQLAlchemy sessions.
Database permissions or triggers should be considered if hard-delete
protection must also cover administrative SQL.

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
