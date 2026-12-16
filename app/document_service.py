"""Database operations for policy documents.

The first five functions (create/get/list/archive/activate) are the
original implementation; they keep their names and behaviour. Version
metadata, role permissions and deletion were added around them.

Versioned documents (policy key, version label, effective dates) are
handled by ``document_version_service``; this module deals with the plain
``documents`` and ``role_document_permissions`` tables.
"""

import mysql.connector

from app.database import db_session, get_db_connection

ALLOWED_ROLES = ("Employee", "HR", "Admin")
DEFAULT_DOCUMENT_ROLES = ("HR", "Admin")


def normalise_roles(role_names) -> list[str]:
    """Validate role names and always include Admin.

    Returns the roles in a fixed order (Employee, HR, Admin) without
    duplicates. Raises ValueError for an unknown role.
    """

    requested = set(role_names or DEFAULT_DOCUMENT_ROLES)
    unknown = requested - set(ALLOWED_ROLES)

    if unknown:
        raise ValueError(
            "Unknown role(s): " + ", ".join(sorted(unknown)) + "."
        )

    requested.add("Admin")  # Administrators must always be able to read.

    return [role for role in ALLOWED_ROLES if role in requested]


def grant_roles(cursor, document_id: int, role_names) -> list[str]:
    """Replace the roles allowed to read a document (inside a transaction)."""

    roles = normalise_roles(role_names)

    cursor.execute(
        "DELETE FROM role_document_permissions WHERE document_id = %s",
        (document_id,),
    )

    cursor.executemany(
        """
        INSERT INTO role_document_permissions (document_id, role_id)
        SELECT %s, role_id FROM roles WHERE role_name = %s
        """,
        [(document_id, role) for role in roles],
    )

    return roles


def create_document(
    filename: str,
    title: str,
    file_path: str,
    uploaded_by: int = None,
    description: str = None,
    role_names=None,
) -> int:
    """
    Register a policy document in the database.

    The roles that may read it default to HR and Admin; Admin is always
    included.

    Returns:
        The newly created document ID.

    Raises:
        ValueError: If required information is missing
                    or the filename already exists.
    """

    filename = filename.strip()
    title = title.strip()
    file_path = file_path.strip()

    if not filename or not title or not file_path:
        raise ValueError(
            "Filename, title and file path are required."
        )

    connection = get_db_connection()
    cursor = None

    try:
        cursor = connection.cursor()

        cursor.execute(
            """
            INSERT INTO documents (
                filename,
                title,
                description,
                file_path,
                uploaded_by
            )
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                filename,
                title,
                description,
                file_path,
                uploaded_by,
            ),
        )

        document_id = cursor.lastrowid

        grant_roles(cursor, document_id, role_names)

        connection.commit()

        return document_id

    except mysql.connector.IntegrityError as error:
        connection.rollback()

        if error.errno == 1062:
            raise ValueError(
                "A document with this filename already exists."
            ) from error

        raise

    except Exception:
        connection.rollback()
        raise

    finally:
        if cursor:
            cursor.close()

        connection.close()


DOCUMENT_SELECT = """
    SELECT
        d.document_id,
        d.filename,
        d.title,
        d.description,
        d.file_path,
        d.uploaded_by,
        d.is_active,
        d.created_at,
        d.updated_at,
        u.full_name AS uploaded_by_name,
        dv.policy_key,
        dv.version_label,
        dv.effective_from,
        dv.effective_to,
        dv.status AS version_status,
        dv.page_count,
        (
            SELECT GROUP_CONCAT(r.role_name ORDER BY r.role_id)
            FROM role_document_permissions AS rdp
            JOIN roles AS r ON r.role_id = rdp.role_id
            WHERE rdp.document_id = d.document_id
        ) AS roles
    FROM documents AS d
    LEFT JOIN users AS u
        ON d.uploaded_by = u.user_id
    LEFT JOIN document_versions AS dv
        ON dv.document_id = d.document_id
"""


def _split_roles(row: dict) -> dict:
    """Turn the GROUP_CONCAT roles string into a list."""

    roles = row.get("roles")
    row["roles"] = roles.split(",") if roles else []
    return row


def get_document_by_id(document_id: int):
    """
    Retrieve one document using its document ID.
    """

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            DOCUMENT_SELECT + " WHERE d.document_id = %s",
            (document_id,),
        )
        row = cursor.fetchone()

    return _split_roles(row) if row else None


def get_document_by_filename(filename: str):
    """Retrieve one document using its stored filename."""

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            DOCUMENT_SELECT + " WHERE d.filename = %s",
            (filename,),
        )
        row = cursor.fetchone()

    return _split_roles(row) if row else None


def list_documents(
    include_archived: bool = False,
):
    """
    Retrieve all policy documents.

    If include_archived is False,
    only active documents are returned.
    """

    query = DOCUMENT_SELECT

    if not include_archived:
        query += " WHERE d.is_active = TRUE"

    query += " ORDER BY d.created_at DESC, d.document_id DESC"

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(query)
        rows = cursor.fetchall()

    return [_split_roles(row) for row in rows]


def archive_document(document_id: int) -> bool:
    """
    Archive a document without deleting its database record.

    Returns:
        True if a document was archived.
        False if the document does not exist (or is already archived).
    """

    with db_session() as (_, cursor):
        cursor.execute(
            """
            UPDATE documents
            SET is_active = FALSE
            WHERE document_id = %s
              AND is_active = TRUE
            """,
            (document_id,),
        )
        return cursor.rowcount > 0


def activate_document(document_id: int) -> bool:
    """
    Activate an archived document.

    Returns:
        True if a document was activated.
        False if the document does not exist (or is already active).
    """

    with db_session() as (_, cursor):
        cursor.execute(
            """
            UPDATE documents
            SET is_active = TRUE
            WHERE document_id = %s
              AND is_active = FALSE
            """,
            (document_id,),
        )
        return cursor.rowcount > 0


def get_document_roles(document_id: int) -> list[str]:
    """Return the roles that may read a document."""

    with db_session() as (_, cursor):
        cursor.execute(
            """
            SELECT r.role_name
            FROM role_document_permissions AS rdp
            JOIN roles AS r ON r.role_id = rdp.role_id
            WHERE rdp.document_id = %s
            ORDER BY r.role_id
            """,
            (document_id,),
        )
        return [row[0] for row in cursor.fetchall()]


def set_document_roles(document_id: int, role_names) -> list[str] | None:
    """Replace the roles allowed to read a document.

    Returns the saved role list, or ``None`` if the document does not
    exist. Raises ValueError for an unknown role. Admin is always kept.
    """

    with db_session() as (_, cursor):
        cursor.execute(
            "SELECT document_id FROM documents WHERE document_id = %s FOR UPDATE",
            (document_id,),
        )

        if cursor.fetchone() is None:
            return None

        return grant_roles(cursor, document_id, role_names)


def role_can_read_document(role_name: str, document_id: int) -> bool:
    """True if the role is allowed to read the document and it is active."""

    with db_session() as (_, cursor):
        cursor.execute(
            """
            SELECT 1
            FROM documents AS d
            JOIN role_document_permissions AS rdp
                ON rdp.document_id = d.document_id
            JOIN roles AS r ON r.role_id = rdp.role_id
            WHERE d.document_id = %s
              AND r.role_name = %s
              AND d.is_active = TRUE
            """,
            (document_id, role_name),
        )
        return cursor.fetchone() is not None
