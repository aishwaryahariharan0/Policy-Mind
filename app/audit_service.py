"""Audit trail for security-sensitive actions.

Every account, document, role and password change is recorded in the
``audit_log`` table so an administrator can later answer "who did what,
and when". Never put passwords, tokens or other secrets in ``details``.
"""

import logging

from app.database import db_session

logger = logging.getLogger("policymind.audit")

MAX_DETAILS_LENGTH = 2000


def write_audit_log(
    action: str,
    actor_user_id: int | None = None,
    target_type: str | None = None,
    target_id: int | str | None = None,
    details: str | None = None,
    cursor=None,
) -> None:
    """Record one audit event.

    If ``cursor`` is supplied the row is written inside the caller's
    transaction, so the audit record and the change it describes are saved
    (or rolled back) together. Without a cursor the event is written in its
    own transaction and a failure is logged instead of breaking the request.
    """

    action = (action or "").strip()[:80]

    if not action:
        raise ValueError("An audit action name is required.")

    values = (
        actor_user_id,
        action,
        target_type[:40] if target_type else None,
        str(target_id)[:64] if target_id is not None else None,
        details[:MAX_DETAILS_LENGTH] if details else None,
    )

    statement = """
        INSERT INTO audit_log
            (actor_user_id, action, target_type, target_id, details)
        VALUES (%s, %s, %s, %s, %s)
    """

    if cursor is not None:
        cursor.execute(statement, values)
        return

    try:
        with db_session() as (_, own_cursor):
            own_cursor.execute(statement, values)

    except Exception:  # noqa: BLE001 - auditing must not break the request
        logger.exception("Could not write audit log entry '%s'.", action)


def list_audit_log(limit: int = 100, offset: int = 0) -> list[dict]:
    """Return the newest audit events first (for administrators)."""

    limit = max(1, min(int(limit), 500))
    offset = max(0, int(offset))

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            """
            SELECT
                a.audit_id,
                a.actor_user_id,
                u.full_name AS actor_name,
                a.action,
                a.target_type,
                a.target_id,
                a.details,
                a.created_at
            FROM audit_log AS a
            LEFT JOIN users AS u ON u.user_id = a.actor_user_id
            ORDER BY a.audit_id DESC
            LIMIT %s OFFSET %s
            """,
            (limit, offset),
        )
        return cursor.fetchall()
