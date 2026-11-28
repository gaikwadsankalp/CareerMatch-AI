from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.schemas.search import SearchRequest, SearchResponse
from app.services.embeddings import EmbeddingClient, LocalEmbeddingClient
from app.services.retrieval import EmbeddingUnavailable, hybrid_search

router = APIRouter()
_client = LocalEmbeddingClient()


def get_session():
    from app.db.session import get_session as database_session

    yield from database_session()


def get_embedding_client():
    return _client


@router.post("/v1/search", response_model=SearchResponse)
def search(
    request: SearchRequest,
    session: Session = Depends(get_session),
    client: EmbeddingClient = Depends(get_embedding_client),
):
    if request.use_preferences:
        raise HTTPException(422, detail={"code": "preferences_unavailable"})
    try:
        return SearchResponse(results=hybrid_search(session, request, client))
    except EmbeddingUnavailable:
        raise HTTPException(503, detail={"code": "embedding_unavailable"}) from None
    except SQLAlchemyError:
        raise HTTPException(503, detail={"code": "retrieval_unavailable"}) from None
