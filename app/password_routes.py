"""HTTP endpoints for password management.

POST /auth/change-password   logged-in user changes own password
POST /auth/forgot-password   public; starts an e-mail reset (generic answer)
POST /auth/reset-password    public; sets a new password with a reset token
"""

import logging
import threading
import time
from collections import defaultdict, deque
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.auth import create_access_token, get_current_user
from app.password_service import (
    InvalidCurrentPasswordError,
    InvalidResetTokenError,
    PasswordPolicyError,
    UserLookupError,
    change_password,
    request_password_reset,
    reset_password,
)

logger = logging.getLogger("policymind.password")

router = APIRouter(prefix="/auth", tags=["Password Management"])


# ----------------------------------------------------------------------
# Small in-memory rate limiter (per process)
# ----------------------------------------------------------------------

class RateLimiter:
    """Allow at most ``limit`` events per ``window_seconds`` for each key.

    State lives in memory, so it resets when the server restarts and is not
    shared between several server processes. It is a brake against
    guessing, not a replacement for a reverse proxy / WAF in production.
    """

    def __init__(self, limit: int, window_seconds: int):
        self.limit = limit
        self.window_seconds = window_seconds
        self._events: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque:
        events = self._events[key]

        while events and now - events[0] > self.window_seconds:
            events.popleft()

        return events

    def is_blocked(self, key: str) -> bool:
        with self._lock:
            now = time.monotonic()
            return len(self._prune(key, now)) >= self.limit

    def record(self, key: str) -> None:
        with self._lock:
            now = time.monotonic()
            self._prune(key, now).append(now)

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._events.clear()
            else:
                self._events.pop(key, None)


# Public endpoints: per client IP.
public_limiter = RateLimiter(limit=10, window_seconds=15 * 60)
# Wrong "current password" attempts: per user.
change_password_limiter = RateLimiter(limit=5, window_seconds=15 * 60)


def client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# ----------------------------------------------------------------------
# Request models
# ----------------------------------------------------------------------

class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


GENERIC_FORGOT_MESSAGE = (
    "If an account exists for that e-mail address, a password reset "
    "link has been sent."
)


# ----------------------------------------------------------------------
# Endpoints
# ----------------------------------------------------------------------

@router.post("/change-password")
def change_own_password(
    body: ChangePasswordRequest,
    current_user: Annotated[dict, Depends(get_current_user)],
):
    key = f"user:{current_user['user_id']}"

    if change_password_limiter.is_blocked(key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed attempts. Please try again later.",
        )

    try:
        change_password(
            user_id=current_user["user_id"],
            current_password=body.current_password,
            new_password=body.new_password,
        )

    except InvalidCurrentPasswordError as error:
        change_password_limiter.record(key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect.",
        ) from error

    except PasswordPolicyError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from error

    except UserLookupError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
        ) from error

    change_password_limiter.reset(key)

    # All older tokens were just revoked, so hand back a fresh one and the
    # user stays logged in on this device.
    return {
        "message": "Password changed successfully.",
        "access_token": create_access_token(
            user_id=current_user["user_id"],
            role_name=current_user["role_name"],
        ),
        "token_type": "bearer",
    }


@router.post("/forgot-password")
def forgot_password(body: ForgotPasswordRequest, request: Request):
    key = f"forgot:{client_key(request)}"

    if public_limiter.is_blocked(key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
        )

    public_limiter.record(key)

    try:
        request_password_reset(body.email)

    except Exception:  # noqa: BLE001
        # Same answer on failure, so errors cannot be used to probe accounts.
        logger.exception("Password reset request failed.")

    return {"message": GENERIC_FORGOT_MESSAGE}


@router.post("/reset-password")
def reset_password_with_token(body: ResetPasswordRequest, request: Request):
    key = f"reset:{client_key(request)}"

    if public_limiter.is_blocked(key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
        )

    try:
        reset_password(body.token, body.new_password)

    except InvalidResetTokenError as error:
        public_limiter.record(key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This reset link is invalid or has expired.",
        ) from error

    except PasswordPolicyError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from error

    return {
        "message": (
            "Password has been reset. You can now log in with the new password."
        )
    }
