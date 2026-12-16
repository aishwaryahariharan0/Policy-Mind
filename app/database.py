
import os
from contextlib import contextmanager

import mysql.connector
from mysql.connector import Error
from dotenv import load_dotenv

load_dotenv()


def get_db_connection():
    """Create and return a MySQL database connection."""
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_NAME", "policymind_db"),
    )


@contextmanager
def db_session(dictionary: bool = False):
    """Yield ``(connection, cursor)`` inside one database transaction.

    The transaction is committed when the ``with`` block finishes normally
    and rolled back if any exception escapes. The cursor and connection are
    always closed. Use this for new code that needs several statements to
    succeed or fail together.
    """

    connection = get_db_connection()
    cursor = None

    try:
        cursor = connection.cursor(dictionary=dictionary)
        yield connection, cursor
        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        if cursor is not None:
            cursor.close()
        connection.close()


if __name__ == "__main__":
    try:
        connection = get_db_connection()

        if connection.is_connected():
            print("Successfully connected to PolicyMind MySQL database!")

            cursor = connection.cursor()
            cursor.execute("SELECT DATABASE(), VERSION()")
            result = cursor.fetchone()

            print("Database:", result[0])
            print("MySQL version:", result[1])

            cursor.close()
            connection.close()

    except Error as error:
        print("MySQL connection failed:", error)
