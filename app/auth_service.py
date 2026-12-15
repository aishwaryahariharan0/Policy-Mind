
import mysql.connector

from app.database import get_db_connection
from app.security import hash_password


def create_user(
    full_name: str,
    email: str,
    password: str,
    role_name: str = "Employee",
) -> int:
    """Create a user and assign an existing role.

    Returns the new user's ID.
    Raises ValueError for invalid input or an existing email.
    """

    full_name = full_name.strip()
    email = email.strip().lower()

    if not full_name or not email:
        raise ValueError("Full name and email are required.")

    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters.")

    allowed_roles = {"Employee", "HR", "Admin"}
    if role_name not in allowed_roles:
        raise ValueError("Invalid role.")

    hashed_password = hash_password(password)
    connection = get_db_connection()

    try:
        connection.start_transaction()
        cursor = connection.cursor()

        cursor.execute(
            "SELECT role_id FROM roles WHERE role_name = %s",
            (role_name,),
        )
        role = cursor.fetchone()

        if role is None:
            raise ValueError(
                f"Role '{role_name}' does not exist in the database."
            )

        cursor.execute(
            """
            INSERT INTO users (full_name, email, password_hash)
            VALUES (%s, %s, %s)
            """,
            (full_name, email, hashed_password),
        )
        user_id = cursor.lastrowid

        cursor.execute(
            """
            INSERT INTO user_roles (user_id, role_id)
            VALUES (%s, %s)
            """,
            (user_id, role[0]),
        )

        connection.commit()
        return user_id

    except mysql.connector.IntegrityError as error:
        connection.rollback()
        if error.errno == 1062:
            raise ValueError("An account with this email already exists.") from error
        raise

    except Exception:
        connection.rollback()
        raise

    finally:
        if connection.is_connected():
            cursor.close()
            connection.close()


def get_user_by_email(email: str):
    """Retrieve a user and their assigned role by email."""

    connection = get_db_connection()

    try:
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT
                u.user_id,
                u.full_name,
                u.email,
                u.password_hash,
                u.is_active,
                r.role_name
            FROM users AS u
            LEFT JOIN user_roles AS ur ON u.user_id = ur.user_id
            LEFT JOIN roles AS r ON ur.role_id = r.role_id
            WHERE u.email = %s
            """,
            (email.strip().lower(),),
        )

        return cursor.fetchone()

    finally:
        if connection.is_connected():
            cursor.close()
            connection.close()
