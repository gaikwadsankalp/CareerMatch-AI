from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_session
from app.schemas.preferences import Preferences, PreferenceSnapshot
from app.services.memory import UnknownUser, get_latest, save_preferences


class PreferenceRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def checked(request):
            try:
                return await handle(request)
            except RequestValidationError as exc:
                # Omit raw preference values, including non-finite input that JSON cannot encode.
                errors = [
                    {key: error[key] for key in ("loc", "type", "msg")} for error in exc.errors()
                ]
                raise HTTPException(422, detail=errors) from None
            except UnknownUser:
                raise HTTPException(404, detail={"code": "unknown_user"}) from None
            except (SQLAlchemyError, ValidationError):
                raise HTTPException(503, detail={"code": "preferences_unavailable"}) from None

        return checked


router = APIRouter(route_class=PreferenceRoute)


def trusted_user_id() -> UUID | None:
    """C9 can supply verified identity here. Anonymous requests have no principal."""
    return None


def require_user_id(user_id: UUID | None = Depends(trusted_user_id)) -> UUID:
    if user_id is None:
        raise HTTPException(401, detail={"code": "user_context_required"})
    return user_id


@router.get("/v1/preferences", response_model=PreferenceSnapshot)
def read_preferences(
    user_id: UUID = Depends(require_user_id), session: Session = Depends(get_session)
):
    return get_latest(session, user_id)


@router.put("/v1/preferences", response_model=PreferenceSnapshot)
def replace_preferences(
    preferences: Preferences,
    user_id: UUID = Depends(require_user_id),
    session: Session = Depends(get_session),
):
    return save_preferences(session, user_id, preferences)
