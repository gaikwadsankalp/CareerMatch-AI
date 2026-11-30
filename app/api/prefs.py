from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_session
from app.api.deps import KEY_FORMAT, authenticated_request
from app.api.deps import trusted_user_id as trusted_user_id
from app.schemas.preferences import Preferences, PreferenceSnapshot
from app.services.memory import UnknownUser, get_latest, save_preferences


class PreferenceRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def checked(request):
            try:
                return await handle(request)
            except UnknownUser:
                raise HTTPException(404, detail={"code": "unknown_user"}) from None
            except (SQLAlchemyError, ValidationError):
                raise HTTPException(503, detail={"code": "preferences_unavailable"}) from None

        return checked


router = APIRouter(route_class=PreferenceRoute)


@router.get("/v1/preferences", response_model=PreferenceSnapshot)
def read_preferences(
    user_id: UUID = Depends(authenticated_request), session: Session = Depends(get_session)
):
    return get_latest(session, user_id)


@router.put("/v1/preferences", response_model=PreferenceSnapshot)
def replace_preferences(
    preferences: Preferences,
    user_id: UUID = Depends(authenticated_request),
    session: Session = Depends(get_session),
):
    if KEY_FORMAT.search(preferences.model_dump_json()):
        raise HTTPException(422, detail={"code": "credential_in_preferences"})
    return save_preferences(session, user_id, preferences)
