"""Password rules, change-password and forgot/reset-password logic.

Security rules implemented here
  * A password change needs the CURRENT password.
  * A reset needs a valid, unexpired, single-use token.
  * The forgot-password request never reveals whether an e-mail address
    has an account (the caller always gets the same answer).
  * Reset requests are rate limited per account.
  * After a change or reset every older JWT of that user stops working.
  * Passwords and tokens are never written to logs.
"""

import logging
import os
import re
import smtplib
from email.message import EmailMessage

from app.audit_service import write_audit_log
from app.database import db_session
from app.security import hash_password, verify_password
from app.token_service import (
    consume_reset_token,
    count_recent_reset_requests,
    create_reset_token,
    get_reset_token_minutes,
    invalidate_user_reset_tokens,
    revoke_user_tokens,
)

logger = logging.getLogger("policymind.password")

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
DEFAULT_RESET_REQUESTS_PER_HOUR = 3

# A few passwords that satisfy the length rule but are trivially guessed.
COMMON_PASSWORDS = {
    "password1234",
    "passw0rd1234",
    "123456789012",
    "qwertyuiop12",
    "administrator",
    "welcome12345",
    "letmein12345",
}


class PasswordPolicyError(ValueError):
    """The new password does not meet the password rules."""


class InvalidCurrentPasswordError(Exception):
    """The supplied current password is wrong."""


class InvalidResetTokenError(Exception):
    """The reset token is unknown, expired or already used."""


class UserLookupError(LookupError):
    """The user does not exist or is not active."""


# ----------------------------------------------------------------------
# Password policy
# ----------------------------------------------------------------------

def validate_password_strength(
    password: str,
    email: str | None = None,
    full_name: str | None = None,
) -> None:
    """Raise ``PasswordPolicyError`` if the password is not acceptable.

    Rules: 12-128 characters, at least one letter and one digit, not a
    well-known weak password, not the e-mail address and not the user's
    name, and not made of one repeated character.
    """

    if not isinstance(password, str):
        raise PasswordPolicyError("Password must be text.")

    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(
            f"Password must contain at least {MIN_PASSWORD_LENGTH} characters."
        )

    if len(password) > MAX_PASSWORD_LENGTH:
        raise PasswordPolicyError(
            f"Password must not be longer than {MAX_PASSWORD_LENGTH} characters."
        )

    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise PasswordPolicyError(
            "Password must contain at least one letter and one number."
        )

    if len(set(password)) < 5:
        raise PasswordPolicyError("Password is too repetitive.")

    lowered = password.casefold()

    if lowered in COMMON_PASSWORDS:
        raise PasswordPolicyError("Password is too common.")

    if email and lowered == email.strip().casefold():
        raise PasswordPolicyError("Password must not be your e-mail address.")

    if full_name and lowered == full_name.strip().casefold():
        raise PasswordPolicyError("Password must not be your name.")


# ----------------------------------------------------------------------
# Change password (user is logged in)
# ----------------------------------------------------------------------

def change_password(
    user_id: int,
    current_password: str,
    new_password: str,
) -> None:
    """Change the password of a logged-in user.

    Raises:
        UserLookupError: the account is missing or inactive.
        InvalidCurrentPasswordError: the current password is wrong.
        PasswordPolicyError: the new password is not acceptable.
    """

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            """
            SELECT user_id, full_name, email, password_hash, is_active
            FROM users
            WHERE user_id = %s
            FOR UPDATE
            """,
            (user_id,),
        )
        user = cursor.fetchone()

        if not user or not user["is_active"]:
            raise UserLookupError("User account was not found.")

        if not verify_password(current_password, user["password_hash"]):
            raise InvalidCurrentPasswordError("Current password is incorrect.")

        validate_password_strength(
            new_password,
            email=user["email"],
            full_name=user["full_name"],
        )

        if verify_password(new_password, user["password_hash"]):
            raise PasswordPolicyError(
                "The new password must be different from the current password."
            )

        cursor.execute(
            "UPDATE users SET password_hash = %s WHERE user_id = %s",
            (hash_password(new_password), user_id),
        )

        invalidate_user_reset_tokens(user_id, cursor)
        revoke_user_tokens(user_id, cursor)

        write_audit_log(
            "password.change",
            actor_user_id=user_id,
            target_type="user",
            target_id=user_id,
            cursor=cursor,
        )


# ----------------------------------------------------------------------
# Forgot / reset password (user is NOT logged in)
# ----------------------------------------------------------------------

def get_reset_requests_per_hour() -> int:
    """Max reset e-mails per account per hour (env RESET_MAX_PER_HOUR)."""

    try:
        value = int(
            os.getenv("RESET_MAX_PER_HOUR", DEFAULT_RESET_REQUESTS_PER_HOUR)
        )
    except ValueError:
        value = DEFAULT_RESET_REQUESTS_PER_HOUR

    return max(1, value)


def build_reset_link(raw_token: str) -> str:
    """Build the link placed in the reset e-mail / shown to an Admin."""

    base_url = os.getenv("APP_BASE_URL", "http://127.0.0.1:8000").rstrip("/")

    return f"{base_url}/?reset_token={raw_token}"


def smtp_is_configured() -> bool:
    """True when enough SMTP settings exist to send real e-mail."""

    return bool(os.getenv("SMTP_HOST") and os.getenv("SMTP_FROM"))


def send_reset_email(email: str, full_name: str, reset_link: str) -> bool:
    """Send the reset link by SMTP. Returns True if it was handed to SMTP.

    Settings (all from the environment): SMTP_HOST, SMTP_PORT (587),
    SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SMTP_USE_SSL (true = implicit
    TLS on port 465, otherwise STARTTLS is used).
    """

    if not smtp_is_configured():
        return False

    host = os.getenv("SMTP_HOST")
    port = int(os.getenv("SMTP_PORT", "587"))
    username = os.getenv("SMTP_USER", "")
    password = os.getenv("SMTP_PASSWORD", "")
    use_ssl = os.getenv("SMTP_USE_SSL", "false").strip().lower() == "true"

    message = EmailMessage()
    message["Subject"] = "Reset your PolicyMind password"
    message["From"] = os.getenv("SMTP_FROM")
    message["To"] = email
    message.set_content(
        f"Hello {full_name},\n\n"
        "We received a request to reset your PolicyMind password.\n"
        f"Open this link within {get_reset_token_minutes()} minutes:\n\n"
        f"{reset_link}\n\n"
        "If you did not request this, you can ignore this e-mail; "
        "your password will not change.\n"
    )

    try:
        if use_ssl:
            server = smtplib.SMTP_SSL(host, port, timeout=20)
        else:
            server = smtplib.SMTP(host, port, timeout=20)

        with server:
            if not use_ssl:
                server.starttls()

            if username:
                server.login(username, password)

            server.send_message(message)

        return True

    except (smtplib.SMTPException, OSError):
        # Never include the link or the password in the log.
        logger.exception("Could not send the password reset e-mail.")
        return False


def request_password_reset(email: str) -> None:
    """Start a password reset for an e-mail address.

    The function returns nothing and raises nothing for unknown or inactive
    accounts, so callers can always show the same generic answer.
    Delivery order: SMTP e-mail if configured; otherwise, only when
    ``RESET_LOG_LINK=true`` (development), the link is written to the
    server log. With neither, no link is delivered and a warning is logged.
    """

    email = (email or "").strip().lower()

    if not email or len(email) > 254:
        return

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            """
            SELECT user_id, full_name, email, is_active
            FROM users
            WHERE email = %s
            """,
            (email,),
        )
        user = cursor.fetchone()

    if not user or not user["is_active"]:
        return

    if count_recent_reset_requests(user["user_id"]) >= get_reset_requests_per_hour():
        logger.warning("Password reset rate limit reached for a user.")
        return

    raw_token = create_reset_token(user["user_id"])
    reset_link = build_reset_link(raw_token)

    write_audit_log(
        "password.reset_requested",
        actor_user_id=None,
        target_type="user",
        target_id=user["user_id"],
    )

    if send_reset_email(user["email"], user["full_name"], reset_link):
        return

    if os.getenv("RESET_LOG_LINK", "false").strip().lower() == "true":
        logger.warning("DEV ONLY - password reset link: %s", reset_link)
    else:
        logger.warning(
            "Password reset requested but SMTP is not configured; "
            "no link was delivered."
        )


def issue_reset_link_for_user(user_id: int, actor_user_id: int) -> str:
    """Admin action: create a reset link for a user and return it once.

    Used when no e-mail service exists. The Admin gives the link to the
    employee through a trusted channel.
    """

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            "SELECT user_id, is_active FROM users WHERE user_id = %s",
            (user_id,),
        )
        user = cursor.fetchone()

    if not user or not user["is_active"]:
        raise UserLookupError("User account was not found or is inactive.")

    raw_token = create_reset_token(user_id)

    write_audit_log(
        "password.reset_link_issued",
        actor_user_id=actor_user_id,
        target_type="user",
        target_id=user_id,
    )

    return build_reset_link(raw_token)


def reset_password(raw_token: str, new_password: str) -> None:
    """Set a new password using a reset token.

    The token is consumed and the password updated in ONE transaction: if
    the new password is rejected, the token is not used up.

    Raises:
        InvalidResetTokenError: unknown, expired or already used token.
        PasswordPolicyError: the new password is not acceptable.
    """

    with db_session(dictionary=True) as (_, cursor):
        user_id = consume_reset_token(raw_token, cursor)

        if user_id is None:
            raise InvalidResetTokenError(
                "This reset link is invalid or has expired."
            )

        cursor.execute(
            """
            SELECT user_id, full_name, email, is_active
            FROM users
            WHERE user_id = %s
            FOR UPDATE
            """,
            (user_id,),
        )
        user = cursor.fetchone()

        if not user or not user["is_active"]:
            raise InvalidResetTokenError(
                "This reset link is invalid or has expired."
            )

        # Raising here rolls the transaction back, so the token stays valid.
        validate_password_strength(
            new_password,
            email=user["email"],
            full_name=user["full_name"],
        )

        cursor.execute(
            "UPDATE users SET password_hash = %s WHERE user_id = %s",
            (hash_password(new_password), user_id),
        )

        invalidate_user_reset_tokens(user_id, cursor)
        revoke_user_tokens(user_id, cursor)

        write_audit_log(
            "password.reset",
            actor_user_id=user_id,
            target_type="user",
            target_id=user_id,
            cursor=cursor,
        )
