
import os
from datetime import datetime, timedelta, timezone
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel
from dotenv import load_dotenv

from app.auth_service import get_user_by_email
from app.security import verify_password
from app.token_service import is_token_revoked, token_issue_time_ms

load_dotenv()

JWT_SECRET = os.getenv("JWT_SECRET")
if not JWT_SECRET:
    raise RuntimeError("JWT_SECRET is missing from your .env file.")

JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30

router = APIRouter(prefix="/auth", tags=["Authentication"])

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str


def create_access_token(user_id: int, role_name: str) -> str:
    now = datetime.now(timezone.utc)

    payload = {
        "sub": str(user_id),
        "role": role_name,
        "iat": now,
        # Millisecond issue time, used to revoke tokens precisely.
        "iat_ms": int(now.timestamp() * 1000),
        "exp": now + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
    }

    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


@router.post("/login", response_model=TokenResponse)
def login(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
):
    user = get_user_by_email(form_data.username)

    if not user or not user["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not verify_password(form_data.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user["role_name"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No role is assigned to this account.",
        )

    token = create_access_token(
        user_id=user["user_id"],
        role_name=user["role_name"],
    )

    return {
        "access_token": token,
        "token_type": "bearer",
    }


def get_current_user(
    token: Annotated[str, Depends(oauth2_scheme)],
):
    credentials_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired access token",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],
        )

        user_id = int(payload["sub"])

    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        raise credentials_error

    user = get_user_by_id(user_id)

    if not user or not user["is_active"] or not user["role_name"]:
        raise credentials_error

    # Tokens issued before a password change/reset (or role change or
    # deactivation) are no longer accepted.
    if is_token_revoked(user_id, token_issue_time_ms(payload)):
        raise credentials_error

    return user


def get_user_by_id(user_id: int):
    from app.database import get_db_connection

    connection = get_db_connection()

    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT
                u.user_id,
                u.full_name,
                u.email,
                u.is_active,
                r.role_name
            FROM users AS u
            LEFT JOIN user_roles AS ur ON u.user_id = ur.user_id
            LEFT JOIN roles AS r ON ur.role_id = r.role_id
            WHERE u.user_id = %s
            """,
            (user_id,),
        )
        return cursor.fetchone()

    finally:
        if connection.is_connected():
            cursor.close()
            connection.close()


@router.get("/me")
def read_current_user(
    current_user: Annotated[dict, Depends(get_current_user)],
):
    return {
        "user_id": current_user["user_id"],
        "full_name": current_user["full_name"],
        "email": current_user["email"],
        "role": current_user["role_name"],
    }
