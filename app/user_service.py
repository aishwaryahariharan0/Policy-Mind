"""Administrator-level user account management.

Rules enforced here (not only in the web layer):
  * only the three standard roles exist: Employee, HR, Admin;
  * e-mail addresses are unique and normalised to lower case;
  * new passwords must pass the password policy;
  * an Admin cannot deactivate or change the role of their OWN account;
  * the last active Admin can never be demoted or deactivated;
  * password hashes are never returned.
"""

import re

import mysql.connector

from app.audit_service import write_audit_log
from app.auth_service import create_user
from app.database import db_session
from app.password_service import (
    PasswordPolicyError,
    validate_password_strength,
)
from app.token_service import revoke_user_tokens

ALLOWED_ROLES = ("Employee", "HR", "Admin")
EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+\-']+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
MAX_PAGE_SIZE = 100

USER_COLUMNS = """
    u.user_id,
    u.full_name,
    u.email,
    u.is_active,
    u.created_at,
    u.updated_at,
    r.role_name AS role
"""

USER_FROM = """
    FROM users AS u
    LEFT JOIN user_roles AS ur ON ur.user_id = u.user_id
    LEFT JOIN roles AS r ON r.role_id = ur.role_id
"""


class UserServiceError(Exception):
    """Base class for user-management errors."""


class UserNotFoundError(UserServiceError):
    """The requested user does not exist."""


class UserValidationError(UserServiceError, ValueError):
    """Input is invalid (bad e-mail, weak password, unknown role...)."""


class UserConflictError(UserServiceError):
    """The change conflicts with existing data or a safety rule."""


# ----------------------------------------------------------------------
# Validation helpers
# ----------------------------------------------------------------------

def normalise_email(email: str) -> str:
    email = (email or "").strip().lower()

    if len(email) > 254 or not EMAIL_PATTERN.match(email):
        raise UserValidationError("Enter a valid e-mail address.")

    return email


def normalise_name(full_name: str) -> str:
    full_name = " ".join((full_name or "").split())

    if not full_name:
        raise UserValidationError("Full name is required.")

    if len(full_name) > 150:
        raise UserValidationError("Full name must not exceed 150 characters.")

    return full_name


def validate_role(role_name: str) -> str:
    if role_name not in ALLOWED_ROLES:
        raise UserValidationError(
            "Role must be one of: " + ", ".join(ALLOWED_ROLES) + "."
        )

    return role_name


# ----------------------------------------------------------------------
# Queries
# ----------------------------------------------------------------------

def get_user(user_id: int) -> dict:
    """Return one user (without password hash) or raise UserNotFoundError."""

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            f"SELECT {USER_COLUMNS} {USER_FROM} WHERE u.user_id = %s",
            (user_id,),
        )
        user = cursor.fetchone()

    if user is None:
        raise UserNotFoundError("User not found.")

    return user


def list_users(
    search: str | None = None,
    role: str | None = None,
    is_active: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """Return ``{"total", "limit", "offset", "users"}`` newest users last."""

    limit = max(1, min(int(limit), MAX_PAGE_SIZE))
    offset = max(0, int(offset))

    conditions = []
    params: list = []

    if search:
        like = f"%{search.strip().lower()}%"
        conditions.append("(LOWER(u.full_name) LIKE %s OR u.email LIKE %s)")
        params.extend([like, like])

    if role:
        validate_role(role)
        conditions.append("r.role_name = %s")
        params.append(role)

    if is_active is not None:
        conditions.append("u.is_active = %s")
        params.append(bool(is_active))

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            f"SELECT COUNT(*) AS total {USER_FROM} {where}",
            tuple(params),
        )
        total = cursor.fetchone()["total"]

        cursor.execute(
            f"""
            SELECT {USER_COLUMNS}
            {USER_FROM}
            {where}
            ORDER BY u.user_id
            LIMIT %s OFFSET %s
            """,
            tuple(params + [limit, offset]),
        )
        users = cursor.fetchall()

    return {"total": total, "limit": limit, "offset": offset, "users": users}


# ----------------------------------------------------------------------
# Safety rule: never lose the last active administrator
# ----------------------------------------------------------------------

def _other_active_admin_exists(cursor, excluding_user_id: int) -> bool:
    """Lock and check that another ACTIVE Admin exists."""

    cursor.execute(
        """
        SELECT u.user_id
        FROM users AS u
        JOIN user_roles AS ur ON ur.user_id = u.user_id
        JOIN roles AS r ON r.role_id = ur.role_id
        WHERE r.role_name = 'Admin'
          AND u.is_active = TRUE
          AND u.user_id <> %s
        FOR UPDATE
        """,
        (excluding_user_id,),
    )
    return cursor.fetchone() is not None


def _fetch_user_for_update(cursor, user_id: int) -> dict:
    cursor.execute(
        """
        SELECT
            u.user_id, u.full_name, u.email, u.is_active, r.role_name AS role
        FROM users AS u
        LEFT JOIN user_roles AS ur ON ur.user_id = u.user_id
        LEFT JOIN roles AS r ON r.role_id = ur.role_id
        WHERE u.user_id = %s
        FOR UPDATE
        """,
        (user_id,),
    )
    user = cursor.fetchone()

    if user is None:
        raise UserNotFoundError("User not found.")

    return user


# ----------------------------------------------------------------------
# Commands
# ----------------------------------------------------------------------

def create_user_account(
    full_name: str,
    email: str,
    password: str,
    role_name: str,
    actor_user_id: int,
) -> dict:
    """Create an account (Admin action) and return the new user."""

    full_name = normalise_name(full_name)
    email = normalise_email(email)
    role_name = validate_role(role_name)

    try:
        validate_password_strength(password, email=email, full_name=full_name)
    except PasswordPolicyError as error:
        raise UserValidationError(str(error)) from error

    try:
        user_id = create_user(
            full_name=full_name,
            email=email,
            password=password,
            role_name=role_name,
        )
    except ValueError as error:
        if "already exists" in str(error):
            raise UserConflictError(str(error)) from error
        raise UserValidationError(str(error)) from error

    write_audit_log(
        "user.create",
        actor_user_id=actor_user_id,
        target_type="user",
        target_id=user_id,
        details=f"role={role_name}",
    )

    return get_user(user_id)


def update_user_profile(
    user_id: int,
    actor_user_id: int,
    full_name: str | None = None,
    email: str | None = None,
) -> dict:
    """Change a user's name and/or e-mail address."""

    if full_name is None and email is None:
        raise UserValidationError("Nothing to update.")

    new_name = normalise_name(full_name) if full_name is not None else None
    new_email = normalise_email(email) if email is not None else None

    try:
        with db_session(dictionary=True) as (_, cursor):
            current = _fetch_user_for_update(cursor, user_id)

            cursor.execute(
                """
                UPDATE users
                SET full_name = %s, email = %s
                WHERE user_id = %s
                """,
                (
                    new_name if new_name is not None else current["full_name"],
                    new_email if new_email is not None else current["email"],
                    user_id,
                ),
            )

            write_audit_log(
                "user.update",
                actor_user_id=actor_user_id,
                target_type="user",
                target_id=user_id,
                details="profile fields changed",
                cursor=cursor,
            )

    except mysql.connector.IntegrityError as error:
        if error.errno == 1062:
            raise UserConflictError(
                "An account with this email already exists."
            ) from error
        raise

    return get_user(user_id)


def set_user_role(user_id: int, role_name: str, actor_user_id: int) -> dict:
    """Change a user's role (the user keeps exactly one role)."""

    role_name = validate_role(role_name)

    if user_id == actor_user_id:
        raise UserConflictError("You cannot change your own role.")

    with db_session(dictionary=True) as (_, cursor):
        user = _fetch_user_for_update(cursor, user_id)

        if user["role"] == role_name:
            return get_user(user_id)

        if (
            user["role"] == "Admin"
            and user["is_active"]
            and not _other_active_admin_exists(cursor, user_id)
        ):
            raise UserConflictError(
                "The last active Admin cannot be demoted."
            )

        cursor.execute(
            "SELECT role_id FROM roles WHERE role_name = %s",
            (role_name,),
        )
        role = cursor.fetchone()

        if role is None:
            raise UserValidationError(
                f"Role '{role_name}' does not exist in the database."
            )

        cursor.execute("DELETE FROM user_roles WHERE user_id = %s", (user_id,))
        cursor.execute(
            "INSERT INTO user_roles (user_id, role_id) VALUES (%s, %s)",
            (user_id, role["role_id"]),
        )

        write_audit_log(
            "user.role_change",
            actor_user_id=actor_user_id,
            target_type="user",
            target_id=user_id,
            details=f"{user['role']} -> {role_name}",
            cursor=cursor,
        )

        # Old tokens carried the previous role; make them stop working.
        revoke_user_tokens(user_id, cursor)

    return get_user(user_id)


def set_user_active(user_id: int, is_active: bool, actor_user_id: int) -> dict:
    """Activate or deactivate an account."""

    if not is_active and user_id == actor_user_id:
        raise UserConflictError("You cannot deactivate your own account.")

    with db_session(dictionary=True) as (_, cursor):
        user = _fetch_user_for_update(cursor, user_id)

        if bool(user["is_active"]) == bool(is_active):
            return get_user(user_id)

        if (
            not is_active
            and user["role"] == "Admin"
            and not _other_active_admin_exists(cursor, user_id)
        ):
            raise UserConflictError(
                "The last active Admin cannot be deactivated."
            )

        cursor.execute(
            "UPDATE users SET is_active = %s WHERE user_id = %s",
            (bool(is_active), user_id),
        )

        if not is_active:
            revoke_user_tokens(user_id, cursor)

        write_audit_log(
            "user.activate" if is_active else "user.deactivate",
            actor_user_id=actor_user_id,
            target_type="user",
            target_id=user_id,
            cursor=cursor,
        )

    return get_user(user_id)
