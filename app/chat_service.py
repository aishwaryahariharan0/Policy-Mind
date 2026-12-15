"""Persistent chat history.

Every function takes the ``user_id`` of the logged-in user and puts it in
the SQL ``WHERE`` clause, so one user can never read, change or delete
another user's chats. A chat that belongs to someone else is reported as
"not found" (not "forbidden") so its existence is not revealed.
"""

import json
from datetime import datetime

from app.database import db_session

MAX_TITLE_LENGTH = 200
MAX_MESSAGE_LENGTH = 20000
MAX_PAGE_SIZE = 100
MAX_MESSAGES_PER_SESSION = 1000
DEFAULT_TITLE = "New chat"
AUTO_TITLE_LENGTH = 60


class ChatError(Exception):
    """Base class for chat errors."""


class ChatNotFoundError(ChatError):
    """The chat does not exist (or belongs to another user)."""


class ChatValidationError(ChatError, ValueError):
    """Input is invalid."""


def _clean_title(title: str | None) -> str:
    title = " ".join((title or "").split())

    if not title:
        return DEFAULT_TITLE

    return title[:MAX_TITLE_LENGTH]


def make_title_from_question(question: str) -> str:
    """Create a readable chat title from the first question."""

    text = " ".join((question or "").split())

    if len(text) <= AUTO_TITLE_LENGTH:
        return text or DEFAULT_TITLE

    return text[: AUTO_TITLE_LENGTH - 1].rstrip() + "…"


def create_session(user_id: int, title: str | None = None) -> dict:
    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            "INSERT INTO chat_sessions (user_id, title) VALUES (%s, %s)",
            (user_id, _clean_title(title)),
        )
        session_id = cursor.lastrowid

    return get_session(user_id, session_id)


def get_session(user_id: int, session_id: int) -> dict:
    """Return one chat header (id, title, dates, message count)."""

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            """
            SELECT
                s.session_id,
                s.title,
                s.created_at,
                s.updated_at,
                (
                    SELECT COUNT(*) FROM chat_messages AS m
                    WHERE m.session_id = s.session_id
                ) AS message_count
            FROM chat_sessions AS s
            WHERE s.session_id = %s AND s.user_id = %s
            """,
            (session_id, user_id),
        )
        session = cursor.fetchone()

    if session is None:
        raise ChatNotFoundError("Chat not found.")

    return session


def list_sessions(user_id: int, limit: int = 50, offset: int = 0) -> dict:
    """Return the user's chats, most recently used first."""

    limit = max(1, min(int(limit), MAX_PAGE_SIZE))
    offset = max(0, int(offset))

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            "SELECT COUNT(*) AS total FROM chat_sessions WHERE user_id = %s",
            (user_id,),
        )
        total = cursor.fetchone()["total"]

        cursor.execute(
            """
            SELECT
                s.session_id,
                s.title,
                s.created_at,
                s.updated_at,
                (
                    SELECT COUNT(*) FROM chat_messages AS m
                    WHERE m.session_id = s.session_id
                ) AS message_count
            FROM chat_sessions AS s
            WHERE s.user_id = %s
            ORDER BY s.updated_at DESC, s.session_id DESC
            LIMIT %s OFFSET %s
            """,
            (user_id, limit, offset),
        )
        sessions = cursor.fetchall()

    return {"total": total, "limit": limit, "offset": offset, "sessions": sessions}


def _decode_sources(raw: str | None) -> list:
    if not raw:
        return []

    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []

    return value if isinstance(value, list) else []


def get_messages(user_id: int, session_id: int) -> list[dict]:
    """Return all messages of one of the user's chats, oldest first."""

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            """
            SELECT m.message_id, m.role, m.content, m.sources_json, m.created_at
            FROM chat_messages AS m
            JOIN chat_sessions AS s ON s.session_id = m.session_id
            WHERE m.session_id = %s AND s.user_id = %s
            ORDER BY m.message_id
            """,
            (session_id, user_id),
        )
        rows = cursor.fetchall()

    if not rows:
        # An empty chat is fine, but a foreign/missing chat is not.
        get_session(user_id, session_id)

    for row in rows:
        row["sources"] = _decode_sources(row.pop("sources_json"))

    return rows


def get_chat(user_id: int, session_id: int) -> dict:
    """Return a chat header together with its messages."""

    session = get_session(user_id, session_id)
    session["messages"] = get_messages(user_id, session_id)
    return session


def add_message(
    user_id: int,
    session_id: int,
    role: str,
    content: str,
    sources: list | None = None,
) -> dict:
    """Append a message to one of the user's chats.

    The first user message of a chat that still has the default title also
    becomes the chat's title.
    """

    if role not in ("user", "assistant"):
        raise ChatValidationError("Role must be 'user' or 'assistant'.")

    content = content if isinstance(content, str) else ""

    if not content.strip():
        raise ChatValidationError("Message content is required.")

    if len(content) > MAX_MESSAGE_LENGTH:
        raise ChatValidationError(
            f"A message may not exceed {MAX_MESSAGE_LENGTH} characters."
        )

    sources_json = (
        json.dumps(sources, default=str, ensure_ascii=False) if sources else None
    )

    with db_session(dictionary=True) as (_, cursor):
        cursor.execute(
            """
            SELECT title FROM chat_sessions
            WHERE session_id = %s AND user_id = %s
            FOR UPDATE
            """,
            (session_id, user_id),
        )
        session = cursor.fetchone()

        if session is None:
            raise ChatNotFoundError("Chat not found.")

        cursor.execute(
            "SELECT COUNT(*) AS total FROM chat_messages WHERE session_id = %s",
            (session_id,),
        )

        if cursor.fetchone()["total"] >= MAX_MESSAGES_PER_SESSION:
            raise ChatValidationError(
                "This chat is full. Please start a new chat."
            )

        cursor.execute(
            """
            INSERT INTO chat_messages (session_id, role, content, sources_json)
            VALUES (%s, %s, %s, %s)
            """,
            (session_id, role, content, sources_json),
        )
        message_id = cursor.lastrowid

        if role == "user" and session["title"] == DEFAULT_TITLE:
            cursor.execute(
                "UPDATE chat_sessions SET title = %s WHERE session_id = %s",
                (make_title_from_question(content), session_id),
            )
        else:
            # Touch the chat so it moves to the top of the list.
            cursor.execute(
                "UPDATE chat_sessions SET updated_at = CURRENT_TIMESTAMP "
                "WHERE session_id = %s",
                (session_id,),
            )

    return {"message_id": message_id, "session_id": session_id, "role": role}


def save_exchange(
    user_id: int,
    session_id: int,
    question: str,
    answer: str,
    sources: list | None = None,
) -> None:
    """Store one question and its answer (two messages) for a chat."""

    add_message(user_id, session_id, "user", question)
    add_message(user_id, session_id, "assistant", answer, sources)


def rename_session(user_id: int, session_id: int, title: str) -> dict:
    title = " ".join((title or "").split())

    if not title:
        raise ChatValidationError("A chat title is required.")

    with db_session() as (_, cursor):
        cursor.execute(
            """
            UPDATE chat_sessions
            SET title = %s
            WHERE session_id = %s AND user_id = %s
            """,
            (title[:MAX_TITLE_LENGTH], session_id, user_id),
        )

    # rowcount can be 0 when the title is unchanged, so confirm ownership.
    return get_session(user_id, session_id)


def delete_session(user_id: int, session_id: int) -> None:
    """Permanently delete a chat and its messages."""

    with db_session() as (_, cursor):
        cursor.execute(
            "DELETE FROM chat_sessions WHERE session_id = %s AND user_id = %s",
            (session_id, user_id),
        )

        if cursor.rowcount == 0:
            raise ChatNotFoundError("Chat not found.")


def delete_all_sessions(user_id: int) -> int:
    """Delete every chat of the user; returns how many were removed."""

    with db_session() as (_, cursor):
        cursor.execute(
            "DELETE FROM chat_sessions WHERE user_id = %s",
            (user_id,),
        )
        return cursor.rowcount


def export_session_markdown(user_id: int, session_id: int) -> str:
    """Render a chat as Markdown text for download."""

    chat = get_chat(user_id, session_id)
    lines = [f"# {chat['title']}", ""]

    for message in chat["messages"]:
        speaker = "You" if message["role"] == "user" else "PolicyMind"
        stamp = message["created_at"]
        stamp_text = (
            stamp.strftime("%Y-%m-%d %H:%M")
            if isinstance(stamp, datetime)
            else str(stamp)
        )
        lines.append(f"**{speaker}** ({stamp_text})")
        lines.append("")
        lines.append(message["content"])
        lines.append("")

        if message["sources"]:
            lines.append("Sources:")

            for source in message["sources"]:
                name = source.get("source", "document")
                page = source.get("page")
                lines.append(f"- {name}" + (f", page {page}" if page else ""))

            lines.append("")

    return "\n".join(lines).rstrip() + "\n"
