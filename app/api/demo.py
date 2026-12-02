import os
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Job
from app.db.session import engine

router = APIRouter(include_in_schema=False)
ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


@router.get("/")
def workspace():
    return FileResponse(STATIC / "index.html", headers=HEADERS)


@router.get("/demo/assets/style.css")
def styles():
    return FileResponse(STATIC / "style.css", media_type="text/css", headers=HEADERS)


@router.get("/demo/assets/workspace.js")
def script():
    return FileResponse(STATIC / "workspace.js", media_type="text/javascript", headers=HEADERS)


@router.get("/demo/evaluation")
def evaluation():
    return FileResponse(
        ROOT.parent / "evals" / "results" / "summary.json",
        media_type="application/json",
        headers=HEADERS,
    )


@router.get("/demo/corpus")
def corpus():
    if (
        os.getenv("APP_ENV") != "local-production"
        or os.getenv("POSTGRES_DB") != "careermatch_demo"
        or os.getenv("DATABASE_URL")
    ):
        return {"synthetic": False, "posting_count": 0}
    with Session(engine) as session:
        count = session.scalar(
            select(func.count()).select_from(Job).where(Job.is_active, Job.source_id.like("demo:%"))
        )
    return {"synthetic": count == 8, "posting_count": count}
