from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_session
from app.api.deps import KEY_FORMAT, authenticated_request
from app.db.models import Feedback, MatchEvent

router = APIRouter()


class FeedbackInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    match_event_id: Annotated[int, Field(gt=0, le=2**63 - 1)]
    rating: Annotated[int, Field(ge=-1, le=1)]
    note: str | None = Field(default=None, max_length=500)

    @field_validator("rating")
    @classmethod
    def nonzero(cls, value):
        if value == 0:
            raise ValueError("rating must be positive or negative")
        return value

    @field_validator("note")
    @classmethod
    def valid_note(cls, value):
        if value is None:
            return None
        if not value.strip() or not value.isprintable() or KEY_FORMAT.search(value):
            raise ValueError("invalid feedback note")
        return value.strip()


class FeedbackReceipt(BaseModel):
    id: int
    match_event_id: int
    rating: int


@router.post("/v1/feedback", status_code=201, response_model=FeedbackReceipt)
def submit(
    body: FeedbackInput,
    user_id: UUID = Depends(authenticated_request),
    session: Session = Depends(get_session),
):
    try:
        with session.begin():
            # Serialize competing submissions on their common, owner-scoped parent.
            parent = session.scalar(
                select(MatchEvent.id)
                .where(MatchEvent.id == body.match_event_id, MatchEvent.user_id == user_id)
                .with_for_update()
            )
            if parent is None:
                raise HTTPException(404, detail={"code": "match_unavailable"})
            if session.scalar(
                select(Feedback.id).where(Feedback.match_event_id == parent).limit(1)
            ):
                raise HTTPException(409, detail={"code": "feedback_exists"})
            item = Feedback(**body.model_dump())
            session.add(item)
            session.flush()
            receipt = FeedbackReceipt(id=item.id, match_event_id=parent, rating=item.rating)
        return receipt
    except SQLAlchemyError:
        raise HTTPException(503, detail={"code": "feedback_unavailable"}) from None
