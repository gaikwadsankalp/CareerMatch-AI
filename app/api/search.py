from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_session
from app.api.deps import require_user_id, trusted_user_id
from app.api.limits import RateLimiter, get_limiter, peer
from app.db.models import MatchEvent
from app.schemas.search import PersonalizedResponse, SearchRequest, SearchResponse
from app.services.embeddings import EmbeddingClient, LocalEmbeddingClient
from app.services.memory import UnknownUser
from app.services.ranking import UnsupportedRemote, personalized_search
from app.services.retrieval import EmbeddingUnavailable, hybrid_search

router = APIRouter()
_client = LocalEmbeddingClient()


def get_embedding_client():
    return _client


@router.post(
    "/v1/search",
    response_model=PersonalizedResponse | SearchResponse,
    openapi_extra={"security": [{}]},
)
def search(
    request: SearchRequest,
    http: Request,
    limiter: RateLimiter = Depends(get_limiter),
    session: Session = Depends(get_session),
    client: EmbeddingClient = Depends(get_embedding_client),
    user_id: UUID | None = Depends(trusted_user_id),
):
    if request.use_preferences:
        require_user_id(user_id)
    if user_id is None:
        limiter.check("anonymous", peer(http))
    else:
        limiter.check("authenticated", user_id)
    try:
        if request.use_preferences:
            result = personalized_search(session, request, client, user_id)
            if request.record_matches and result.results:
                # The ranking snapshot is deliberately read-only. Record its returned order
                # together in a fresh transaction, before returning any feedback handles.
                session.commit()
                with session.begin():
                    events = [
                        MatchEvent(
                            user_id=user_id,
                            job_id=row.id,
                            query=request.query,
                            rank=row.rank,
                            score=row.personalized_score,
                            reason=row.reason,
                        )
                        for row in result.results
                    ]
                    session.add_all(events)
                    session.flush()
                    for row, event in zip(result.results, events, strict=True):
                        row.match_event_id = event.id
            return result
        return SearchResponse(results=hybrid_search(session, request, client))
    except UnknownUser:
        raise HTTPException(404, detail={"code": "unknown_user"}) from None
    except UnsupportedRemote:
        raise HTTPException(422, detail={"code": "unsupported_remote_constraint"}) from None
    except EmbeddingUnavailable:
        raise HTTPException(503, detail={"code": "embedding_unavailable"}) from None
    except (SQLAlchemyError, ValidationError):
        raise HTTPException(503, detail={"code": "retrieval_unavailable"}) from None
