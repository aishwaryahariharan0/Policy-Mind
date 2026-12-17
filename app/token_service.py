"""Password-reset tokens and JWT invalidation.

Reset tokens
    A reset token is a long random string that is shown to the user only
    once (in an e-mail link or in the Admin's screen). The database stores
    only its SHA-256 hash, so a database leak does not reveal usable tokens.
    A token works once and only until ``expires_at``. Issuing a new token
    cancels the user's older unused tokens.

JWT invalidation
    Access tokens are stateless JWTs. After a password change or reset,
    ``revoke_user_tokens`` moves a per-user cut-off forward; ``auth.py``
    then rejects any JWT issued before that moment.

All times are UTC and are produced by the database (``UTC_TIMESTAMP()``)
so the web server's clock and time zone never matter.
"""

import hashlib
import os
import secrets
from datetime import datetime, timezone

from app.database import db_session

DEFAULT_RESET_TOKEN_MINUTES = 30
MIN_RESET_TOKEN_MINUTES = 5
MAX_RESET_TOKEN_MINUTES = 24 * 60


def get_reset_token_minutes() -> int:
    """Token lifetime in minutes (env ``RESET_TOKEN_MINUTES``, 5-1440)."""

    try:
        minutes = int(
            os.getenv("RESET_TOKEN_MINUTES", DEFAULT_RESET_TOKEN_MINUTES)
        )
    except ValueError:
        minutes = DEFAULT_RESET_TOKEN_MINUTES

    return max(MIN_RESET_TOKEN_MINUTES, min(minutes, MAX_RESET_TOKEN_MINUTES))


def generate_reset_token() -> str:
    """Return a new unguessable URL-safe token (256 bits of randomness)."""

    return secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest that is stored in the database."""

    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_reset_token(user_id: int, ttl_minutes: int | None = None) -> str:
    """Create a reset token for ``user_id`` and return the raw token.

    Older unused tokens of the same user are cancelled first, so only the
    newest link ever works.
    """

    minutes = ttl_minutes if ttl_minutes is not None else get_reset_token_minutes()

    if not MIN_RESET_TOKEN_MINUTES <= minutes <= MAX_RESET_TOKEN_MINUTES:
        raise ValueError("Reset token lifetime is out of range.")

    raw_token = generate_reset_token()

    with db_session() as (_, cursor):
        cursor.execute(
            """
            UPDATE password_reset_tokens
            SET used_at = UTC_TIMESTAMP()
            WHERE user_id = %s AND used_at IS NULL
            """,
            (user_id,),
        )

        cursor.execute(
            """
            INSERT INTO password_reset_tokens
                (user_id, token_hash, expires_at, created_at)
            VALUES (
                %s, %s,
                UTC_TIMESTAMP() + INTERVAL %s MINUTE,
                UTC_TIMESTAMP()
            )
            """,
            (user_id, hash_token(raw_token), minutes),
        )

    return raw_token


def verify_reset_token(raw_token: str) -> int | None:
    """Return the owner's user_id if the token is valid, else ``None``.

    This only checks; it does not use the token up.
    """

    if not raw_token or len(raw_token) > 200:
        return None

    with db_session() as (_, cursor):
        cursor.execute(
            """
            SELECT user_id
            FROM password_reset_tokens
            WHERE token_hash = %s
              AND used_at IS NULL
              AND expires_at > UTC_TIMESTAMP()
            """,
            (hash_token(raw_token),),
        )
        row = cursor.fetchone()

    return int(row[0]) if row else None


def consume_reset_token(raw_token: str, cursor) -> int | None:
    """Use a token up inside the caller's transaction.

    Returns the owner's user_id, or ``None`` if the token is unknown,
    expired or already used. The single UPDATE is atomic, so two requests
    racing with the same token cannot both succeed.
    """

    if not raw_token or len(raw_token) > 200:
        return None

    token_hash = hash_token(raw_token)

    cursor.execute(
        """
        UPDATE password_reset_tokens
        SET used_at = UTC_TIMESTAMP()
        WHERE token_hash = %s
          AND used_at IS NULL
          AND expires_at > UTC_TIMESTAMP()
        """,
        (token_hash,),
    )

    if cursor.rowcount != 1:
        return None

    cursor.execute(
        "SELECT user_id FROM password_reset_tokens WHERE token_hash = %s",
        (token_hash,),
    )
    row = cursor.fetchone()

    if not row:
        return None

    # Works with both plain and dictionary cursors.
    return int(row["user_id"] if isinstance(row, dict) else row[0])


def invalidate_user_reset_tokens(user_id: int, cursor) -> None:
    """Cancel every unused reset token of a user (inside a transaction)."""

    cursor.execute(
        """
        UPDATE password_reset_tokens
        SET used_at = UTC_TIMESTAMP()
        WHERE user_id = %s AND used_at IS NULL
        """,
        (user_id,),
    )


def count_recent_reset_requests(user_id: int, minutes: int = 60) -> int:
    """How many reset tokens were issued to the user in the last N minutes."""

    with db_session() as (_, cursor):
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM password_reset_tokens
            WHERE user_id = %s
              AND created_at > UTC_TIMESTAMP() - INTERVAL %s MINUTE
            """,
            (user_id, int(minutes)),
        )
        return int(cursor.fetchone()[0])


def purge_expired_tokens() -> int:
    """Delete tokens that are expired or used for more than a day."""

    with db_session() as (_, cursor):
        cursor.execute(
            """
            DELETE FROM password_reset_tokens
            WHERE expires_at < UTC_TIMESTAMP() - INTERVAL 1 DAY
               OR used_at < UTC_TIMESTAMP() - INTERVAL 1 DAY
            """
        )
        return cursor.rowcount


def _utc_now_naive() -> datetime:
    """Current UTC time without tzinfo (how DATETIME columns are stored).

    The cut-off is taken from the application clock - the same clock that
    stamps new JWTs - so a token issued right after a revocation is never
    mistaken for an older one, even if the database clock differs slightly.
    """

    return datetime.now(timezone.utc).replace(tzinfo=None)


def revoke_user_tokens(user_id: int, cursor=None) -> None:
    """Invalidate every JWT issued to the user before this moment."""

    statement = """
        INSERT INTO user_security (user_id, tokens_valid_after)
        VALUES (%s, %s)
        ON DUPLICATE KEY UPDATE tokens_valid_after = VALUES(tokens_valid_after)
    """
    values = (user_id, _utc_now_naive())

    if cursor is not None:
        cursor.execute(statement, values)
        return

    with db_session() as (_, own_cursor):
        own_cursor.execute(statement, values)


def get_tokens_valid_after(user_id: int) -> datetime | None:
    """Return the user's JWT cut-off as an aware UTC datetime, if any."""

    with db_session() as (_, cursor):
        cursor.execute(
            "SELECT tokens_valid_after FROM user_security WHERE user_id = %s",
            (user_id,),
        )
        row = cursor.fetchone()

    if not row or row[0] is None:
        return None

    return row[0].replace(tzinfo=timezone.utc)


def token_issue_time_ms(payload: dict) -> int | None:
    """Issue time of a decoded JWT in epoch milliseconds, if it has one.

    New tokens carry ``iat_ms``; tokens created before that claim existed
    fall back to ``iat`` (whole seconds).
    """

    issued_ms = payload.get("iat_ms")

    if isinstance(issued_ms, (int, float)):
        return int(issued_ms)

    issued = payload.get("iat")

    if isinstance(issued, (int, float)):
        return int(issued * 1000)

    return None


def is_token_revoked(user_id: int, issued_at_ms: int | None) -> bool:
    """True if a JWT issued at ``issued_at_ms`` (epoch ms) is revoked.

    A token with no issue time cannot be checked, so it counts as revoked
    once the user has a cut-off.
    """

    valid_after = get_tokens_valid_after(user_id)

    if valid_after is None:
        return False

    if issued_at_ms is None:
        return True

    return issued_at_ms < int(valid_after.timestamp() * 1000)
