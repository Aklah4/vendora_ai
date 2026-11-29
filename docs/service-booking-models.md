# Service and Appointment Models

## Business capabilities

Products and services are independent business-owned models. A business may
have products, services, or both; no exclusive `business_type` field is needed.
Every new business-owned query should use
`app.core.services.tenant_queries.tenant_select` with the authenticated user's
identity and requested `business_id`.

## Services, staff, and history

Services use a unique slug within a business, nonnegative `Numeric` prices, and
positive duration. A zero price represents a free service. Service currency
defaults from the business when the relationship is assigned. Disable a service
with `active` or `booking_enabled` rather than deleting it. An appointment
retains service, customer, staff, duration, buffer, and price snapshots.

Staff may optionally link to a same-business Vendora user. Email addresses are
not unique. `staff_services` is a composite-key association; it prevents
duplicate assignments and the appointment foreign keys require an assigned
staff member to provide the booked service.

Appointments are not deleted through normal SQLAlchemy session or ORM bulk
delete operations. Cancel, complete, mark no-show, or reschedule the existing
record instead. Referenced services, staff, customers, and conversations are
restricted from hard deletion so their appointment references and snapshots
remain intact. Direct SQL can bypass the ORM deletion guard.

The service relationship and service ID of a persisted appointment are
immutable, preserving its original service name, price, currency, and duration
snapshots. To book a different service, create a new appointment and transition
the prior appointment to `rescheduled`; there is no in-place service amendment
operation.

## Availability and timezones

`business_hours` and `staff_availability` hold recurring weekly intervals as
local wall-clock `Time` values. Weekdays use ISO numbering (Monday `0` through
Sunday `6`); multiple rows support split shifts. A closed business-hours row
has null opening/closing times and takes precedence over that day's intervals.
Staff schedule rows are independent of business hours; `is_available = false`
marks a recurring unavailable interval for that staff member.
The current schema requires each interval's start/opening time to be earlier
than its end/closing time, so one interval cannot cross midnight. Do not treat
an overnight interval as supported without an explicit schema and scheduling
rules change.

`availability_exceptions` represents a business-wide or staff-specific
time-bounded exception. `is_available = false` blocks an interval; `true`
represents special availability. The future scheduling service must apply
exceptions over recurring schedules and check both business and staff hours.
`local_schedule_datetime_to_utc` converts local dates/times using
`Business.timezone`, rejects nonexistent DST wall times, and accepts `fold=0`
or `fold=1` to choose an occurrence of an ambiguous wall time.

Appointment and exception timestamps are normalized to UTC by the ORM and use
timezone-aware database columns. Recurring schedules remain local wall-clock
times and must be converted using the business timezone for each calendar date.

## Appointment conflicts

PostgreSQL GiST exclusion constraints reject overlapping `pending` or
`confirmed` appointments for the same business and assigned staff member.
They compare half-open ranges over persisted `buffered_start_at` and
`buffered_end_at` timestamps, expanded by each appointment's snapshotted
before/after buffers; adjacent appointments may share an endpoint. The ORM
calculates these values from UTC instants, and a PostgreSQL trigger recalculates
them for every insert or update. Database check constraints enforce that the
stored values match the appointment timestamps and buffer snapshots. This
avoids non-immutable time-zone-dependent expressions in GiST index definitions
and preserves elapsed-time buffer semantics across daylight-saving changes. A
second constraint rejects overlapping active appointments for the same known
customer. Cancelled, completed, no-show, and rescheduled history does not
reserve a slot.

These exclusion constraints require PostgreSQL's `btree_gist` extension. The
development bootstrap installs it for newly initialized databases. Existing
Docker volumes do not rerun initialization scripts automatically.

The initial PostgreSQL migration executes
`op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")` before creating the
appointment table and its exclusion constraints. The migration role needs
permission to create the extension and `CREATE` privilege on the database; if a
managed PostgreSQL service restricts extension creation, have its administrator
provision the extension first. A downgrade should remove the appointment
constraints and table as usual but should not drop `btree_gist`, since the
extension may be shared by other schema objects.

The initial migration creates the persisted buffered appointment timestamps,
their database consistency constraints, the trigger that recalculates them on
inserts and updates, and both GiST exclusion constraints. The trigger uses UTC
elapsed-time arithmetic so appointment buffers remain correct across
daylight-saving transitions.

The database constraints do not validate recurring business hours, staff
availability, notice windows, advance-booking limits, or exception precedence;
the future booking service must check these inside the booking transaction.
The staff exclusion constraint applies only when an appointment has an
assigned staff member; it does not enforce capacity for unassigned-staff
appointments. The future booking service must enforce any such finite capacity
transactionally by serializing the capacity check and insert on a lock keyed
by the shared capacity pool and time slot (or a database advisory lock). A
service row lock is suitable only when capacity is service-specific. The
customer exclusion constraint still prevents the same known customer from
double-booking.

No booking engine, API routes, messaging integrations, or calendar
integrations are implemented here. SQLite tests verify model and ordinary
constraint behavior; overlap exclusion enforcement still requires a live
PostgreSQL test.
