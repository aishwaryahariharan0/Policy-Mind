"""Policy version management.

Why this exists
    If policy V1 and V2 of the same document are both searchable, the
    chatbot can mix old and new rules in one answer. This module gives
    every PDF a stable policy identity (``policy_key``), a version label and
    an effective-date interval, and keeps exactly one version "active" per
    policy at any time.

How it works
    * ``documents`` stays the registry of PDF files (one row per file).
    * ``document_versions`` adds the policy key, label and dates.
    * After every change the policy's *chain* is rebuilt: versions are
      ordered by ``effective_from``; the latest one whose date has arrived
      is ``active``, earlier ones are ``superseded`` (with ``effective_to``
      = the day before the next version starts), later ones are
      ``scheduled``. ``documents.is_active`` is kept in step, so the
      existing retrieval code keeps working unchanged.
    * ``archived`` versions are retired by an administrator and are never
      used, not even for historical questions.
    * Documents with no version row ("legacy" documents, e.g. the first 11
      PDFs) behave exactly as before.
"""

import logging
import re
from datetime import date, datetime, timedelta

import mysql.connector

from app.audit_service import write_audit_log
from app.database import db_session
from app.document_service import grant_roles

logger = logging.getLogger("policymind.versions")

POLICY_KEY_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
VERSION_LABEL_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ \-]{0,48}$")
MIN_EFFECTIVE_DATE = date(1990, 1, 1)
MAX_EFFECTIVE_DATE = date(2100, 12, 31)


class VersionError(Exception):
    """Base class for version-management errors."""


class VersionValidationError(VersionError, ValueError):
    """Input is invalid (bad key, label or date)."""


class VersionConflictError(VersionError):
    """The change conflicts with an existing document or version."""


class VersionNotFoundError(VersionError):
    """The document or version does not exist."""


# ----------------------------------------------------------------------
# Input normalisation
# ----------------------------------------------------------------------

def normalise_policy_key(value: str) -> str:
    """Return a lower-case slug such as ``leave-policy``."""

    key = re.sub(r"[\s_]+", "-", (value or "").strip().lower())
    key = re.sub(r"-{2,}", "-", key).strip("-")

    if not key or len(key) > 100 or not POLICY_KEY_PATTERN.match(key):
        raise VersionValidationError(
            "Policy key may contain only letters, numbers and hyphens "
            "(for example 'leave-policy')."
        )

    return key


def normalise_version_label(value: str) -> str:
    label = " ".join((value or "").split())

    if not label or not VERSION_LABEL_PATTERN.match(label):
        raise VersionValidationError(
            "Version label must be 1-49 characters using letters, numbers, "
            "spaces, dots, hyphens or underscores (for example 'V2')."
        )

    return label


def parse_effective_date(value) -> date:
    """Accept a ``date`` or an ISO ``YYYY-MM-DD`` string."""

    if isinstance(value, datetime):
        value = value.date()

    if not isinstance(value, date):
        try:
            value = date.fromisoformat(str(value).strip())
        except ValueError as error:
            raise VersionValidationError(
                "Effective date must use the format YYYY-MM-DD."
            ) from error

    if not MIN_EFFECTIVE_DATE <= value <= MAX_EFFECTIVE_DATE:
        raise VersionValidationError("Effective date is out of range.")

    return value


# ----------------------------------------------------------------------
# Chain calculation
# ----------------------------------------------------------------------

def compute_chain(rows: list[dict], today: date) -> list[dict]:
    """Work out status and effective_to for one policy's live versions.

    ``rows`` must contain only non-archived versions sorted by
    ``effective_from``. Returns one dict per row with ``version_id``,
    ``document_id``, ``status``, ``effective_to`` and ``is_active``.
    """

    active_index = -1

    for index, row in enumerate(rows):
        if row["effective_from"] <= today:
            active_index = index

    chain = []

    for index, row in enumerate(rows):
        following = rows[index + 1] if index + 1 < len(rows) else None
        effective_to = (
            following["effective_from"] - timedelta(days=1)
            if following
            else None
        )

        if index < active_index:
            status = "superseded"
        elif index == active_index:
            status = "active"
        else:
            status = "scheduled"

        chain.append({
            "version_id": row["version_id"],
            "document_id": row["document_id"],
            "status": status,
            "effective_to": effective_to,
            "is_active": status == "active",
        })

    return chain


def _rebuild_policy_chain(cursor, policy_key: str, today: date | None = None):
    """Recalculate statuses/dates of one policy inside a transaction."""

    today = today or date.today()

    cursor.execute(
        """
        SELECT version_id, document_id, effective_from
        FROM document_versions
        WHERE policy_key = %s AND status <> 'archived'
        ORDER BY effective_from, version_id
        FOR UPDATE
        """,
        (policy_key,),
    )
    rows = cursor.fetchall()

    for first, second in zip(rows, rows[1:]):
        if first["effective_from"] == second["effective_from"]:
            raise VersionConflictError(
                "Another version of this policy already starts on "
                f"{first['effective_from'].isoformat()}."
            )

    for item in compute_chain(rows, today):
        cursor.execute(
            """
            UPDATE document_versions
            SET status = %s, effective_to = %s
            WHERE version_id = %s
            """,
            (item["status"], item["effective_to"], item["version_id"]),
        )
        cursor.execute(
            "UPDATE documents SET is_active = %s WHERE document_id = %s",
            (item["is_active"], item["document_id"]),
        )


# ----------------------------------------------------------------------
# Queries
# ----------------------------------------------------------------------

VERSION_SELECT = """
    SELECT
        dv.version_id,
        dv.document_id,
        dv.policy_key,
        dv.version_label,
        dv.effective_from,
        dv.effective_to,
        dv.status,
        dv.content_hash,
        dv.page_count,
        dv.uploaded_by,
        dv.created_at,
        d.filename,
        d.title,
        d.file_path,
        d.is_active
    FROM document_versions AS dv
    JOIN documents AS d ON d.document_id = dv.document_id
"""


def get_version_by_document_id(document_id: int) -> dict | None:
    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            VERSION_SELECT + " WHERE dv.document_id = %s",
            (document_id,),
        )
        return cursor.fetchone()


def list_versions(policy_key: str | None = None) -> list[dict]:
    """List versions, newest effective date first, optionally for one policy."""

    query = VERSION_SELECT
    params: tuple = ()

    if policy_key:
        query += " WHERE dv.policy_key = %s"
        params = (normalise_policy_key(policy_key),)

    query += " ORDER BY dv.policy_key, dv.effective_from DESC, dv.version_id DESC"

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(query, params)
        return cursor.fetchall()


def get_active_version(policy_key: str) -> dict | None:
    """Return the version currently in force for a policy, if any."""

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            VERSION_SELECT
            + " WHERE dv.policy_key = %s AND dv.status = 'active'",
            (normalise_policy_key(policy_key),),
        )
        return cursor.fetchone()


def get_version_as_of(policy_key: str, as_of: date) -> dict | None:
    """Return the (non-archived) version in force for a policy on a date."""

    as_of = parse_effective_date(as_of)

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            VERSION_SELECT
            + """
            WHERE dv.policy_key = %s
              AND dv.status <> 'archived'
              AND dv.effective_from <= %s
              AND (dv.effective_to IS NULL OR dv.effective_to >= %s)
            """,
            (normalise_policy_key(policy_key), as_of, as_of),
        )
        return cursor.fetchone()


def get_effective_filenames(role_name: str, as_of: date) -> set[str]:
    """Filenames a role may read for the policy text valid on ``as_of``.

    Versioned documents are chosen by date (archived ones never are).
    Legacy documents without version data are included only while they
    are active.
    """

    as_of = parse_effective_date(as_of)

    with db_session() as (_, cursor):
        cursor.execute(
            """
            SELECT d.filename
            FROM documents AS d
            JOIN role_document_permissions AS rdp
                ON rdp.document_id = d.document_id
            JOIN roles AS r ON r.role_id = rdp.role_id
            LEFT JOIN document_versions AS dv
                ON dv.document_id = d.document_id
            WHERE r.role_name = %s
              AND (
                    (dv.document_id IS NULL AND d.is_active = TRUE)
                 OR (
                        dv.status <> 'archived'
                    AND dv.effective_from <= %s
                    AND (dv.effective_to IS NULL OR dv.effective_to >= %s)
                 )
              )
            """,
            (role_name, as_of, as_of),
        )
        return {row[0] for row in cursor.fetchall()}


# ----------------------------------------------------------------------
# Commands
# ----------------------------------------------------------------------

def create_policy_version(
    *,
    policy_key: str,
    version_label: str,
    title: str,
    effective_from,
    filename: str,
    file_path: str,
    content_hash: str,
    page_count: int,
    uploaded_by: int | None,
    description: str | None = None,
    role_names=None,
) -> dict:
    """Register a new PDF as a version of a policy (one transaction).

    The new version becomes ``active`` if its effective date has arrived
    and it is the latest such version; the previous active version becomes
    ``superseded`` automatically. A version dated in the past is stored as
    historical (``superseded``) and does not replace the active one.

    If ``role_names`` is omitted, the new version inherits the roles of the
    policy's most recent version (or HR + Admin for a brand-new policy).
    """

    policy_key = normalise_policy_key(policy_key)
    version_label = normalise_version_label(version_label)
    effective_date = parse_effective_date(effective_from)
    title = " ".join((title or "").split())

    if not title or len(title) > 255:
        raise VersionValidationError("Title is required (max 255 characters).")

    if not re.fullmatch(r"[0-9a-f]{64}", content_hash or ""):
        raise VersionValidationError("A valid SHA-256 content hash is required.")

    try:
        with db_session(dictionary=True) as (_, cursor):
            cursor.execute(
                """
                SELECT dv.version_id, dv.document_id, dv.version_label,
                       dv.effective_from
                FROM document_versions AS dv
                WHERE dv.policy_key = %s
                ORDER BY dv.effective_from DESC, dv.version_id DESC
                FOR UPDATE
                """,
                (policy_key,),
            )
            existing = cursor.fetchall()

            if any(row["version_label"] == version_label for row in existing):
                raise VersionConflictError(
                    f"Version '{version_label}' of this policy already exists."
                )

            cursor.execute(
                """
                SELECT policy_key, version_label
                FROM document_versions
                WHERE content_hash = %s
                LIMIT 1
                """,
                (content_hash,),
            )
            duplicate = cursor.fetchone()

            if duplicate:
                raise VersionConflictError(
                    "This exact file is already stored as "
                    f"{duplicate['policy_key']} {duplicate['version_label']}."
                )

            if role_names is None:
                if existing:
                    cursor.execute(
                        """
                        SELECT r.role_name
                        FROM role_document_permissions AS rdp
                        JOIN roles AS r ON r.role_id = rdp.role_id
                        WHERE rdp.document_id = %s
                        """,
                        (existing[0]["document_id"],),
                    )
                    role_names = [row["role_name"] for row in cursor.fetchall()]
                else:
                    role_names = None

            cursor.execute(
                """
                INSERT INTO documents
                    (filename, title, description, file_path,
                     uploaded_by, is_active)
                VALUES (%s, %s, %s, %s, %s, FALSE)
                """,
                (filename, title, description, file_path, uploaded_by),
            )
            document_id = cursor.lastrowid

            cursor.execute(
                """
                INSERT INTO document_versions
                    (document_id, policy_key, version_label, effective_from,
                     status, content_hash, page_count, uploaded_by)
                VALUES (%s, %s, %s, %s, 'scheduled', %s, %s, %s)
                """,
                (
                    document_id,
                    policy_key,
                    version_label,
                    effective_date,
                    content_hash,
                    int(page_count),
                    uploaded_by,
                ),
            )

            roles = grant_roles(cursor, document_id, role_names)

            _rebuild_policy_chain(cursor, policy_key)

            write_audit_log(
                "document.version_create",
                actor_user_id=uploaded_by,
                target_type="document",
                target_id=document_id,
                details=(
                    f"policy={policy_key} version={version_label} "
                    f"effective_from={effective_date.isoformat()} "
                    f"roles={','.join(roles)}"
                ),
                cursor=cursor,
            )

    except mysql.connector.IntegrityError as error:
        if error.errno == 1062:
            raise VersionConflictError(
                "A document with this filename or version already exists."
            ) from error
        raise

    return get_version_by_document_id(document_id)


def adopt_legacy_document(
    *,
    document_id: int,
    policy_key: str,
    version_label: str,
    effective_from,
    content_hash: str,
    page_count: int,
    actor_user_id: int | None,
) -> dict:
    """Give an existing (legacy) document version metadata.

    Needed once for each of the original PDFs, so that a later upload of
    "V2" correctly supersedes it instead of living beside it.
    """

    policy_key = normalise_policy_key(policy_key)
    version_label = normalise_version_label(version_label)
    effective_date = parse_effective_date(effective_from)

    if not re.fullmatch(r"[0-9a-f]{64}", content_hash or ""):
        raise VersionValidationError("A valid SHA-256 content hash is required.")

    try:
        with db_session(dictionary=True) as (_, cursor):
            cursor.execute(
                "SELECT document_id, is_active FROM documents "
                "WHERE document_id = %s FOR UPDATE",
                (document_id,),
            )
            document = cursor.fetchone()

            if document is None:
                raise VersionNotFoundError("Document not found.")

            cursor.execute(
                "SELECT 1 FROM document_versions WHERE document_id = %s",
                (document_id,),
            )

            if cursor.fetchone():
                raise VersionConflictError(
                    "This document already has version information."
                )

            cursor.execute(
                """
                SELECT 1 FROM document_versions
                WHERE policy_key = %s AND version_label = %s
                """,
                (policy_key, version_label),
            )

            if cursor.fetchone():
                raise VersionConflictError(
                    f"Version '{version_label}' of this policy already exists."
                )

            # A document an administrator had archived stays archived.
            status = "scheduled" if document["is_active"] else "archived"

            cursor.execute(
                """
                INSERT INTO document_versions
                    (document_id, policy_key, version_label, effective_from,
                     status, content_hash, page_count, uploaded_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    document_id,
                    policy_key,
                    version_label,
                    effective_date,
                    status,
                    content_hash,
                    int(page_count),
                    actor_user_id,
                ),
            )

            _rebuild_policy_chain(cursor, policy_key)

            write_audit_log(
                "document.version_adopt",
                actor_user_id=actor_user_id,
                target_type="document",
                target_id=document_id,
                details=(
                    f"policy={policy_key} version={version_label} "
                    f"effective_from={effective_date.isoformat()}"
                ),
                cursor=cursor,
            )

    except mysql.connector.IntegrityError as error:
        if error.errno == 1062:
            raise VersionConflictError(
                "This version already exists for the policy."
            ) from error
        raise

    return get_version_by_document_id(document_id)


def set_version_archived(
    document_id: int,
    archived: bool,
    actor_user_id: int | None,
) -> dict:
    """Archive (retire) or restore a versioned document.

    Archiving the active version makes the previous version active again
    (its end date is removed). Restoring puts the version back into the
    date chain.
    """

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            """
            SELECT version_id, policy_key, status
            FROM document_versions
            WHERE document_id = %s
            FOR UPDATE
            """,
            (document_id,),
        )
        version = cursor.fetchone()

        if version is None:
            raise VersionNotFoundError("This document has no version information.")

        if archived:
            if version["status"] == "archived":
                raise VersionConflictError("The version is already archived.")

            cursor.execute(
                """
                UPDATE document_versions
                SET status = 'archived', effective_to = NULL
                WHERE version_id = %s
                """,
                (version["version_id"],),
            )
            cursor.execute(
                "UPDATE documents SET is_active = FALSE WHERE document_id = %s",
                (document_id,),
            )

        else:
            if version["status"] != "archived":
                raise VersionConflictError("The version is not archived.")

            cursor.execute(
                """
                UPDATE document_versions
                SET status = 'scheduled'
                WHERE version_id = %s
                """,
                (version["version_id"],),
            )

        _rebuild_policy_chain(cursor, version["policy_key"])

        write_audit_log(
            "document.archive" if archived else "document.restore",
            actor_user_id=actor_user_id,
            target_type="document",
            target_id=document_id,
            cursor=cursor,
        )

    return get_version_by_document_id(document_id)


def delete_document_record(
    document_id: int,
    actor_user_id: int | None,
) -> dict:
    """Permanently delete a document's database records.

    Works for versioned and legacy documents. Returns ``{"filename",
    "file_path", "policy_key"}`` so the caller can remove the stored file
    and refresh the index. Permissions and version rows are removed by the
    database (ON DELETE CASCADE); if the deleted version was active, the
    policy's previous version is recalculated.
    """

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            """
            SELECT d.document_id, d.filename, d.file_path, dv.policy_key
            FROM documents AS d
            LEFT JOIN document_versions AS dv
                ON dv.document_id = d.document_id
            WHERE d.document_id = %s
            FOR UPDATE
            """,
            (document_id,),
        )
        document = cursor.fetchone()

        if document is None:
            raise VersionNotFoundError("Document not found.")

        cursor.execute(
            "DELETE FROM documents WHERE document_id = %s",
            (document_id,),
        )

        if document["policy_key"]:
            _rebuild_policy_chain(cursor, document["policy_key"])

        write_audit_log(
            "document.delete",
            actor_user_id=actor_user_id,
            target_type="document",
            target_id=document_id,
            details=f"filename={document['filename']}",
            cursor=cursor,
        )

    return {
        "filename": document["filename"],
        "file_path": document["file_path"],
        "policy_key": document["policy_key"],
    }


# ----------------------------------------------------------------------
# Daily status synchronisation
# ----------------------------------------------------------------------

_last_sync_date: date | None = None


def sync_version_statuses(force: bool = False) -> int:
    """Recalculate every policy's chain so date changes take effect.

    A version dated in the future becomes active when its day arrives; this
    function applies that. It runs at most once per calendar day per process
    unless ``force`` is True, so it is cheap to call before answering.
    Returns the number of policies processed.
    """

    global _last_sync_date

    today = date.today()

    if not force and _last_sync_date == today:
        return 0

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute("SELECT DISTINCT policy_key FROM document_versions")
        policy_keys = [row["policy_key"] for row in cursor.fetchall()]

        for policy_key in policy_keys:
            try:
                _rebuild_policy_chain(cursor, policy_key, today)
            except VersionConflictError:
                logger.warning(
                    "Policy '%s' has versions with the same effective date.",
                    policy_key,
                )

    _last_sync_date = today
    return len(policy_keys)
