"""Chat history endpoints (/chats). Every route requires a login and only
ever touches the caller's own chats."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from app.auth import get_current_user
from app.chat_service import (
    ChatNotFoundError,
    ChatValidationError,
    create_session,
    delete_all_sessions,
    delete_session,
    export_session_markdown,
    get_chat,
    list_sessions,
    rename_session,
)

router = APIRouter(prefix="/chats", tags=["Chat History"])

CurrentUser = Annotated[dict, Depends(get_current_user)]


class ChatCreateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class ChatRenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)


def _http_error(error: Exception) -> HTTPException:
    if isinstance(error, ChatNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(error))

    if isinstance(error, ChatValidationError):
        return HTTPException(status.HTTP_400_BAD_REQUEST, str(error))

    raise error


@router.get("")
def get_chats(
    current_user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    return list_sessions(current_user["user_id"], limit, offset)


@router.post("", status_code=status.HTTP_201_CREATED)
def new_chat(body: ChatCreateRequest, current_user: CurrentUser):
    return create_session(current_user["user_id"], body.title)


@router.delete("")
def remove_all_chats(current_user: CurrentUser):
    removed = delete_all_sessions(current_user["user_id"])
    return {"message": "All chats deleted.", "deleted": removed}


@router.get("/{session_id}")
def open_chat(session_id: int, current_user: CurrentUser):
    try:
        return get_chat(current_user["user_id"], session_id)
    except ChatNotFoundError as error:
        raise _http_error(error) from error


@router.patch("/{session_id}")
def rename_chat(
    session_id: int,
    body: ChatRenameRequest,
    current_user: CurrentUser,
):
    try:
        return rename_session(current_user["user_id"], session_id, body.title)
    except (ChatNotFoundError, ChatValidationError) as error:
        raise _http_error(error) from error


@router.delete("/{session_id}")
def remove_chat(session_id: int, current_user: CurrentUser):
    try:
        delete_session(current_user["user_id"], session_id)
    except ChatNotFoundError as error:
        raise _http_error(error) from error

    return {"message": "Chat deleted.", "session_id": session_id}


@router.get("/{session_id}/export")
def export_chat(
    session_id: int,
    current_user: CurrentUser,
    format: Literal["markdown", "json"] = Query(default="markdown"),
):
    try:
        if format == "json":
            return get_chat(current_user["user_id"], session_id)

        text = export_session_markdown(current_user["user_id"], session_id)

    except ChatNotFoundError as error:
        raise _http_error(error) from error

    return Response(
        content=text,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="chat-{session_id}.md"'
        },
    )
