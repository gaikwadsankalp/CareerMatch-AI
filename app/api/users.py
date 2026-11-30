import secrets
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_serializer
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_session
from app.api.deps import key_hash
from app.api.limits import RateLimiter, get_limiter, peer
from app.db.models import User

router = APIRouter()


class ProvisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProvisionedUser(BaseModel):
    user_id: UUID
    api_key: SecretStr = Field(repr=False)

    @field_serializer("api_key", when_used="json")
    def reveal_on_creation(self, key: SecretStr) -> str:
        return key.get_secret_value()


@router.post("/v1/users", status_code=201, response_model=ProvisionedUser)
def provision(
    request: Request,
    response: Response,
    body: ProvisionRequest | None = None,
    limiter: RateLimiter = Depends(get_limiter),
    session: Session = Depends(get_session),
):
    limiter.check("provision", peer(request))
    uid = uuid4()
    key = "cmk_" + uid.hex + "." + secrets.token_urlsafe(32)
    try:
        with session.begin():
            session.add(User(id=uid, api_key_hash=key_hash(key)))
    except SQLAlchemyError:
        raise HTTPException(503, detail={"code": "provisioning_unavailable"}) from None
    response.headers["Cache-Control"] = "no-store"
    return ProvisionedUser(user_id=uid, api_key=SecretStr(key))
