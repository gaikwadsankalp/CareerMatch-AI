"""Original synthetic evaluation corpus, seeded only in a fresh disposable database."""

import hashlib
import json
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Job
from app.services.embeddings import embed_jobs
from scripts.synthetic_jobs import POSTINGS, Posting

JOBS = (
    *POSTINGS,
    Posting(
        "Frontend Accessibility Engineer",
        "Lantern Reed Design",
        "Boston, MA",
        "Full-time",
        "Mid-level",
        105000,
        132000,
        ("React", "CSS", "Accessibility"),
        "Test keyboard navigation and rebuild the frontend component library for screen readers.",
    ),
    Posting(
        "Data Pipeline Engineer",
        "Copper Index Foods",
        "Chicago, IL",
        "Full-time",
        "Senior",
        121000,
        146000,
        ("SQL", "Python", "Engineering"),
        "Build data warehouse pipelines that reconcile changes in cold-storage inventory.",
    ),
    Posting(
        "Software Engineering Intern",
        "Moss Window Tools",
        "Boston, MA",
        "Internship",
        "Internship",
        42000,
        50000,
        ("Python", "Testing"),
        "Pair with a software engineer to test a sensor dashboard during a summer internship.",
    ),
    Posting(
        "Forecasting Data Scientist",
        "Signal Thimble Lab",
        "Albany, NY",
        "Full-time",
        "Mid-level",
        108000,
        139000,
        ("Python", "Statistics"),
        "Build demand forecasting models and compare prediction errors across weekly routes.",
    ),
)


def seed(database, encoder):
    with Session(database) as session, session.begin():
        name = session.scalar(select(func.current_database()))
        if not re.fullmatch(r"careermatch_test_[0-9a-f]{32}", name) or session.scalar(
            select(func.count()).select_from(Job)
        ):
            raise ValueError("evaluation fixtures require an empty disposable database")
        for i, row in enumerate(JOBS, 1):
            fields = row._asdict()
            digest = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
            session.add(Job(id=i, source_id=f"fixture:{i}", **fields, content_hash=digest))
    stats = embed_jobs(database, encoder)
    if stats.embedded != len(JOBS) or stats.failed or stats.deferred:
        raise RuntimeError("incomplete synthetic embedding build")
