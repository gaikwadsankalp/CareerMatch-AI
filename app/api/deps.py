"""Authenticate opaque bearer credentials using the existing users primary key and hash."""

import hashlib
import re
import secrets
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_session
from app.api.limits import RateLimiter, get_limiter
from app.db.models import User

KEY_FORMAT = re.compile(r"cmk_([a-f0-9]{32})\.[A-Za-z0-9_-]{43}")


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode("ascii")).hexdigest()


def unauthorized():
    return HTTPException(
        401, detail={"code": "user_context_required"}, headers={"WWW-Authenticate": "Bearer"}
    )


class APIKeyBearer(HTTPBearer):
    async def __call__(self, request: Request) -> SecretStr | None:
        values = request.headers.getlist("authorization")
        if not values:
            return None
        scheme, _, key = values[0].partition(" ")
        if len(values) != 1 or scheme.lower() != "bearer":
            raise unauthorized()
        return SecretStr(key)


bearer = APIKeyBearer(auto_error=False, scheme_name="CareerMatchKey")


def trusted_user_id(
    token: SecretStr | None = Depends(bearer),
    session: Session = Depends(get_session),
) -> UUID | None:
    if token is None:
        return None
    key = token.get_secret_value()
    match = KEY_FORMAT.fullmatch(key)
    if match is None:
        raise unauthorized()
    uid = UUID(hex=match[1])
    try:
        with session.begin():
            digest = session.scalar(select(User.api_key_hash).where(User.id == uid))
    except SQLAlchemyError:
        raise HTTPException(503, detail={"code": "authentication_unavailable"}) from None
    actual = key_hash(key)
    # Older fixture rows can have arbitrary text in this column.
    verified = secrets.compare_digest(actual.encode(), (digest or "").encode())
    if not verified:
        raise unauthorized()
    return uid


def require_user_id(user_id: UUID | None = Depends(trusted_user_id)) -> UUID:
    if user_id is None:
        raise unauthorized()
    return user_id


def authenticated_request(
    user_id: UUID = Depends(require_user_id), limiter: RateLimiter = Depends(get_limiter)
) -> UUID:
    limiter.check("authenticated", user_id)
    return user_id
