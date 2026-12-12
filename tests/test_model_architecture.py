from decimal import Decimal

import pytest
from sqlalchemy import UniqueConstraint, delete, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import make_transient_to_detached

from app import create_app
from app.core.models import (
    Agent,
    Business,
    Customer,
    Order,
    OrderItem,
    Product,
    User,
)
from app.core.models.order import FinancialHistoryDeletionError
from app.core.services.tenant_queries import (
    TenantAccessDenied,
    load_business_context,
    tenant_select,
)
from app.extensions import db


class TestConfig:
    TESTING = True
    SECRET_KEY = "test-secret"
    JWT_SECRET_KEY = "test-jwt-secret"
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ()


TABLES = (
    Business.__table__,
    User.__table__,
    Agent.__table__,
    Customer.__table__,
    Product.__table__,
)


@pytest.fixture
def app():
    app = create_app(TestConfig)
    with app.app_context():
        db.metadata.create_all(bind=db.engine, tables=TABLES)
        yield app
        db.session.remove()
        db.metadata.drop_all(bind=db.engine, tables=TABLES)


def make_user(business, email, status="active"):
    return User(
        business=business,
        first_name="Test",
        last_name="User",
        email=email,
        password_hash="test-hash",
        status=status,
    )


def test_tenant_select_filters_records_and_rejects_other_business(app):
    business_a = Business(name="Business A", slug="business-a", currency="USD")
    business_b = Business(name="Business B", slug="business-b", currency="CAD")
    user_a = make_user(business_a, "owner-a@example.com")
    product_a = Product(
        business=business_a,
        name="A product",
        slug="a-product",
        price=Decimal("10.00"),
    )
    product_b = Product(
        business=business_b,
        name="B product",
        slug="b-product",
        price=Decimal("15.00"),
    )
    db.session.add_all([user_a, product_a, product_b])
    db.session.commit()

    products = db.session.scalars(
        tenant_select(
            Product,
            authenticated_user_id=user_a.id,
            business_id=business_a.id,
        )
    ).all()

    assert [product.id for product in products] == [product_a.id]
    context = load_business_context(user_a.id)
    assert context.business_id == business_a.id
    assert [
        product.id
        for product in db.session.scalars(tenant_select(Product, context=context)).all()
    ] == [product_a.id]
    with pytest.raises(TenantAccessDenied):
        tenant_select(
            Product,
            authenticated_user_id=user_a.id,
            business_id=business_b.id,
        )


@pytest.mark.parametrize("status", ["inactive", "suspended"])
def test_tenant_select_rejects_inactive_users(app, status):
    business = Business(name="Business", slug="business")
    user = make_user(business, "owner@example.com", status=status)
    db.session.add(user)
    db.session.commit()

    with pytest.raises(TenantAccessDenied):
        tenant_select(
            Product,
            authenticated_user_id=user.id,
            business_id=business.id,
        )


def test_tenant_select_checks_current_business_status_and_role(app):
    business = Business(name="Business", slug="business")
    user = make_user(business, "owner@example.com")
    db.session.add(user)
    db.session.commit()

    with pytest.raises(TenantAccessDenied):
        tenant_select(
            Product,
            authenticated_user_id=user.id,
            business_id=business.id,
            required_roles={"admin"},
        )

    user.role = "staff"
    db.session.commit()
    with pytest.raises(TenantAccessDenied):
        tenant_select(
            Product,
            authenticated_user_id=user.id,
            business_id=business.id,
            required_roles={"owner"},
        )

    business.status = "inactive"
    db.session.commit()
    with pytest.raises(TenantAccessDenied):
        tenant_select(
            Product,
            authenticated_user_id=user.id,
            business_id=business.id,
        )


def test_user_token_version_defaults_to_zero_and_rejects_negative_values(app):
    business = Business(name="Business", slug="business")
    user = make_user(business, "owner@example.com")
    db.session.add(user)
    db.session.commit()

    assert user.token_version == 0

    user.token_version = -1
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_user_email_normalization_and_case_insensitive_uniqueness(app):
    business = Business(name="Business", slug="business")
    user = make_user(business, "  Owner@Example.COM  ")
    assert user.email == "owner@example.com"
    db.session.add(user)
    db.session.commit()

    another_business = Business(name="Another Business", slug="another-business")
    duplicate = make_user(another_business, "OWNER@example.com")
    db.session.add(duplicate)
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()

    email_constraints = {
        constraint.name
        for constraint in User.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert "uq_users_email" in email_constraints
    assert "uq_users_business_email" not in email_constraints

    for raw_email in ("OWNER@EXAMPLE.COM", " owner@example.com "):
        with pytest.raises(IntegrityError):
            db.session.execute(
                insert(User).values(
                    id="raw-case-variant",
                    business_id=business.id,
                    first_name="Raw",
                    last_name="Insert",
                    email=raw_email,
                    password_hash="test-hash",
                    role="staff",
                    status="active",
                    email_verified=False,
                )
            )
        db.session.rollback()


@pytest.mark.parametrize("raw_email", ["", "   "])
def test_user_database_constraint_rejects_empty_or_whitespace_email(app, raw_email):
    business = Business(name="Business", slug="business")
    db.session.add(business)
    db.session.flush()

    with pytest.raises(IntegrityError):
        db.session.execute(
            insert(User).values(
                id="empty-email-user",
                business_id=business.id,
                first_name="Raw",
                last_name="Insert",
                email=raw_email,
                password_hash="test-hash",
                role="staff",
                status="active",
                email_verified=False,
            )
        )


@pytest.mark.parametrize("status", ["active", "inactive", "suspended"])
def test_user_allowed_statuses_are_persisted(app, status):
    business = Business(name="Business", slug="business")
    user = make_user(business, f"{status}@example.com", status=status)
    db.session.add(user)
    db.session.commit()
    assert user.status == status


def test_user_rejects_unknown_status_and_authentication_checks_status(app):
    business = Business(name="Business", slug="business")
    user = make_user(business, "owner@example.com")
    user.set_password("correct horse battery staple")
    db.session.add(user)
    db.session.commit()

    assert user.check_password("correct horse battery staple")
    for status in ("inactive", "suspended"):
        user.status = status
        assert not user.check_password("correct horse battery staple")

    invalid_user = make_user(business, "invalid@example.com", status="disabled")
    db.session.add(invalid_user)
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()


def test_json_dictionaries_track_in_place_changes(app):
    business = Business(name="Business", slug="business")
    agent = Agent(
        business=business,
        name="Support",
        system_prompt="Be helpful.",
        configuration={"tools": []},
    )
    customer = Customer(business=business, metadata_json={"source": "web"})
    db.session.add_all([agent, customer])
    db.session.commit()

    agent.configuration["tone"] = "friendly"
    customer.metadata_json["source"] = "chat"
    db.session.commit()
    db.session.expire_all()

    assert db.session.get(Agent, agent.id).configuration == {
        "tools": [],
        "tone": "friendly",
    }
    assert db.session.get(Customer, customer.id).metadata_json == {"source": "chat"}


def test_order_currency_defaults_and_total_includes_all_amounts(app):
    business = Business(name="Business", slug="business", currency="USD")
    product = Product(
        business=business,
        name="Product",
        slug="product",
        price=Decimal("20.00"),
    )
    order = Order(
        business=business,
        order_number="ORDER-1",
        subtotal=Decimal("20.00"),
        tax_amount=Decimal("2.00"),
        discount_amount=Decimal("1.00"),
        shipping_amount=Decimal("3.00"),
        additional_charges_amount=Decimal("0.50"),
    )
    item = OrderItem(product=product, order=order)

    assert product.currency == "USD"
    assert order.currency == "USD"
    assert item.currency == "USD"
    assert order.calculated_total == Decimal("24.50")
    order.recalculate_total()
    assert order.total_amount == Decimal("24.50")

    business.currency = "EUR"
    assert order.currency == "USD"


def test_order_item_rejects_currency_mismatch_without_conversion(app):
    business = Business(name="Business", slug="business", currency="USD")
    product = Product(
        business=business,
        name="Product",
        slug="product",
        price=Decimal("20.00"),
        currency="EUR",
    )
    order = Order(business=business, order_number="ORDER-1")

    with pytest.raises(ValueError, match="currencies must match"):
        OrderItem(product=product, order=order)


def test_financial_records_cannot_be_deleted_through_orm(app):
    order = Order(
        id="order-id",
        business_id="business-id",
        order_number="ORDER-1",
        currency="CAD",
    )
    make_transient_to_detached(order)
    db.session.add(order)
    db.session.delete(order)
    with pytest.raises(FinancialHistoryDeletionError):
        db.session.flush()
    db.session.rollback()

    with pytest.raises(FinancialHistoryDeletionError):
        db.session.execute(delete(Order))

    assert not Order.items.property.cascade.delete
    assert not Order.items.property.cascade.delete_orphan
    order_item_fk = next(
        constraint
        for constraint in OrderItem.__table__.foreign_key_constraints
        if constraint.name == "fk_order_items_business_order"
    )
    assert order_item_fk.ondelete == "RESTRICT"
    assert not Product.order_items.property.cascade.delete
    assert not Product.order_items.property.cascade.delete_orphan
    product_fk = next(
        constraint
        for constraint in OrderItem.__table__.foreign_key_constraints
        if constraint.name == "fk_order_items_business_product"
    )
    assert product_fk.ondelete == "SET NULL (product_id)"
    assert not OrderItem.product_name.property.columns[0].nullable
    assert not OrderItem.unit_price.property.columns[0].nullable
    assert Order.status.property.columns[0].type.length == 20
