"""Administrator-only user management endpoints (/users).

Every route requires a valid login AND the Admin role, checked on the
server for each request.
"""

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.auth import get_current_user
from app.password_service import UserLookupError, issue_reset_link_for_user
from app.user_service import (
    UserConflictError,
    UserNotFoundError,
    UserValidationError,
    create_user_account,
    get_user,
    list_users,
    set_user_active,
    set_user_role,
    update_user_profile,
)

router = APIRouter(prefix="/users", tags=["User Management"])


def require_admin(
    current_user: Annotated[dict, Depends(get_current_user)],
):
    """Allow only active users whose role is Admin."""

    if current_user.get("role_name") != "Admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access is required.",
        )

    return current_user


AdminUser = Annotated[dict, Depends(require_admin)]


class UserCreateRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=150)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=200)
    role: str = Field(default="Employee", max_length=50)


class UserUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(default=None, max_length=150)
    email: Optional[str] = Field(default=None, max_length=254)


class UserRoleRequest(BaseModel):
    role: str = Field(min_length=1, max_length=50)


def _http_error(error: Exception) -> HTTPException:
    """Translate a service error into the matching HTTP error."""

    if isinstance(error, UserNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(error))

    if isinstance(error, UserConflictError):
        return HTTPException(status.HTTP_409_CONFLICT, str(error))

    if isinstance(error, UserValidationError):
        return HTTPException(status.HTTP_400_BAD_REQUEST, str(error))

    raise error


@router.get("")
def get_users(
    admin: AdminUser,
    search: Optional[str] = Query(default=None, max_length=100),
    role: Optional[str] = Query(default=None, max_length=50),
    is_active: Optional[bool] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    try:
        return list_users(
            search=search,
            role=role,
            is_active=is_active,
            limit=limit,
            offset=offset,
        )
    except UserValidationError as error:
        raise _http_error(error) from error


@router.post("", status_code=status.HTTP_201_CREATED)
def add_user(body: UserCreateRequest, admin: AdminUser):
    try:
        return create_user_account(
            full_name=body.full_name,
            email=body.email,
            password=body.password,
            role_name=body.role,
            actor_user_id=admin["user_id"],
        )
    except (UserConflictError, UserValidationError) as error:
        raise _http_error(error) from error


@router.get("/{user_id}")
def read_user(user_id: int, admin: AdminUser):
    try:
        return get_user(user_id)
    except UserNotFoundError as error:
        raise _http_error(error) from error


@router.put("/{user_id}")
def edit_user(user_id: int, body: UserUpdateRequest, admin: AdminUser):
    try:
        return update_user_profile(
            user_id=user_id,
            actor_user_id=admin["user_id"],
            full_name=body.full_name,
            email=body.email,
        )
    except (UserNotFoundError, UserConflictError, UserValidationError) as error:
        raise _http_error(error) from error


@router.patch("/{user_id}/role")
def change_role(user_id: int, body: UserRoleRequest, admin: AdminUser):
    try:
        return set_user_role(
            user_id=user_id,
            role_name=body.role,
            actor_user_id=admin["user_id"],
        )
    except (UserNotFoundError, UserConflictError, UserValidationError) as error:
        raise _http_error(error) from error


@router.patch("/{user_id}/activate")
def activate_user(user_id: int, admin: AdminUser):
    try:
        return set_user_active(user_id, True, admin["user_id"])
    except (UserNotFoundError, UserConflictError) as error:
        raise _http_error(error) from error


@router.patch("/{user_id}/deactivate")
def deactivate_user(user_id: int, admin: AdminUser):
    try:
        return set_user_active(user_id, False, admin["user_id"])
    except (UserNotFoundError, UserConflictError) as error:
        raise _http_error(error) from error


@router.post("/{user_id}/password-reset-link")
def create_password_reset_link(user_id: int, admin: AdminUser):
    """Create a one-time password reset link for a user.

    For installations without e-mail. The link is returned only in this
    response; give it to the employee through a trusted channel.
    """

    try:
        link = issue_reset_link_for_user(user_id, admin["user_id"])
    except UserLookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error

    return {
        "reset_link": link,
        "message": "Share this link with the user. It works once and expires.",
    }
