# Model Data Integrity

## Tenant access

API endpoints must authenticate first, use the authenticated user ID from the
verified token, and query business-owned records through
`app.core.services.tenant_queries.tenant_select`. The helper requires a
`business_id`, verifies that the user is active and belongs to it, and returns a
tenant-filtered SELECT. Never accept a client-supplied user ID as identity.
Composite foreign keys protect cross-business references but do not protect
reads. PostgreSQL row-level security is a future defense-in-depth option and is
not enabled.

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
