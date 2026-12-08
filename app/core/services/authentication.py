from datetime import datetime, UTC

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload

from app.core.models import Business, User
from app.extensions import bcrypt, db

_DUMMY_PASSWORD_HASH = "$2b$12$dTpot4qfUlemUP5HgZH1VeLQQ6Oq9/oid6.z7lk4YcIc/XII3E.9u"


def _verify_dummy_password(password):
    bcrypt.check_password_hash(_DUMMY_PASSWORD_HASH, password)


class InvalidCredentialsError(Exception):
    """Raised when a user cannot authenticate or is not eligible to log in."""


class AuthenticationPersistenceError(Exception):
    """Raised when authentication state cannot be read or saved."""


def is_token_version_current(user_id, token_version):
    try:
        current_state = db.session.execute(
            select(
                User.token_version,
                User.status,
                Business.status.label("business_status"),
            )
            .join(Business, User.business_id == Business.id)
            .where(User.id == user_id)
        ).one_or_none()
        return (
            current_state is not None
            and current_state.token_version == token_version
            and current_state.status == "active"
            and current_state.business_status == "active"
        )
    except SQLAlchemyError:
        db.session.rollback()
        raise AuthenticationPersistenceError from None


def increment_user_token_version(user_id):
    try:
        new_version = db.session.execute(
            update(User)
            .where(User.id == user_id)
            .values(token_version=User.token_version + 1)
            .returning(User.token_version)
        ).scalar_one_or_none()
        if new_version is None:
            raise InvalidCredentialsError from None
        db.session.commit()
        return new_version
    except InvalidCredentialsError:
        db.session.rollback()
        raise
    except SQLAlchemyError:
        db.session.rollback()
        raise AuthenticationPersistenceError from None
    except Exception:
        db.session.rollback()
        raise


def authenticate_user(email, password):
    try:
        try:
            password_bytes = password.encode("utf-8")
        except UnicodeEncodeError:
            raise InvalidCredentialsError from None
        if len(password_bytes) > 72:
            raise InvalidCredentialsError from None

        user = db.session.scalar(
            select(User).options(joinedload(User.business)).where(User.email == email)
        )
        if user is None:
            _verify_dummy_password(password)
            raise InvalidCredentialsError from None

        password_check_skipped = user.status != "active" or not user.password_hash
        try:
            password_matches = user.check_password(password)
        except (UnicodeEncodeError, ValueError):
            password_matches = False

        if password_check_skipped:
            _verify_dummy_password(password)

        business = user.business
        if (
            not password_matches
            or business is None
            or user.status != "active"
            or business.status != "active"
        ):
            raise InvalidCredentialsError from None

        user.last_login_at = datetime.now(UTC)
        db.session.commit()
        return user, business
    except InvalidCredentialsError:
        db.session.rollback()
        raise
    except SQLAlchemyError:
        db.session.rollback()
        raise AuthenticationPersistenceError from None
    except Exception:
        db.session.rollback()
        raise


def load_active_user_for_refresh(user_id):
    try:
        user = db.session.scalar(
            select(User).options(joinedload(User.business)).where(User.id == user_id)
        )
        business = user.business if user is not None else None
        if (
            user is None
            or user.status != "active"
            or business is None
            or business.status != "active"
        ):
            raise InvalidCredentialsError from None
        return user, business
    except InvalidCredentialsError:
        db.session.rollback()
        raise
    except SQLAlchemyError:
        db.session.rollback()
        raise AuthenticationPersistenceError from None
    except Exception:
        db.session.rollback()
        raise
