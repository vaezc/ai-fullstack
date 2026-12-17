import uuid
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Response
from pwdlib import PasswordHash

from app.core.config import Settings, get_settings

password_hash = PasswordHash.recommended()


class InvalidTokenError(Exception):
    """Raised when a JWT access token is missing, malformed, or expired."""


def hash_password(plain: str) -> str:
    """Hash a plaintext password using Argon2."""
    return password_hash.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash."""
    return password_hash.verify(plain, hashed)


def create_access_token(
    user_id: uuid.UUID,
    settings: Settings | None = None,
) -> tuple[str, int]:
    """Create a signed HS256 access token and return (token, expires_in_seconds)."""
    s = settings or get_settings()
    now = datetime.now(timezone.utc)
    expires_in = s.jwt_expire_minutes * 60
    exp = now + timedelta(seconds=expires_in)
    payload = {
        "sub": str(user_id),
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, s.jwt_secret, algorithm=s.jwt_algorithm)
    return token, expires_in


def decode_access_token(
    token: str,
    settings: Settings | None = None,
) -> uuid.UUID:
    """Verify and decode an access token into the subject user UUID."""
    s = settings or get_settings()
    try:
        payload = jwt.decode(
            token,
            s.jwt_secret,
            algorithms=[s.jwt_algorithm],
            options={"require": ["sub", "exp", "type"]},
        )
        if payload.get("type") != "access":
            raise InvalidTokenError("Invalid token type.")
        return uuid.UUID(str(payload["sub"]))
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise InvalidTokenError("Invalid or expired access token.") from exc


def set_auth_cookie(
    response: Response,
    token: str,
    max_age: int,
    settings: Settings | None = None,
) -> None:
    """Attach the signed JWT as an HttpOnly SameSite=Lax cookie."""
    s = settings or get_settings()
    response.set_cookie(
        key=s.auth_cookie_name,
        value=token,
        max_age=max_age,
        httponly=True,
        samesite=s.auth_cookie_samesite,
        secure=s.auth_cookie_secure,
        path="/",
    )


def clear_auth_cookie(
    response: Response,
    settings: Settings | None = None,
) -> None:
    """Remove the authentication cookie from the client."""
    s = settings or get_settings()
    response.delete_cookie(
        key=s.auth_cookie_name,
        httponly=True,
        samesite=s.auth_cookie_samesite,
        secure=s.auth_cookie_secure,
        path="/",
    )
