"""Ingest the managed Kaggle LinkedIn sample using the existing jobs schema."""

import csv
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import any_, bindparam, func, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY, TEXT, insert

from app.db.models import Job

PREFIX = "kaggle:arshkon:linkedin-job-postings:sample:"
HEADERS = (
    "job_id",
    "title",
    "company_name",
    "location",
    "formatted_work_type",
    "formatted_experience_level",
    "min_salary",
    "max_salary",
    "currency",
    "pay_period",
    "description",
    "listed_time",
    "skills_json",
)


class InvalidInput(ValueError):
    pass


@dataclass
class Stats:
    rows_read: int = 0
    valid: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    reactivated: int = 0
    deactivated: int = 0
    rejected: int = 0


def salary(value):
    if not value:
        return None
    number = Decimal(value)
    if (
        not number.is_finite()
        or number < 0
        or number.adjusted() >= 131072
        or number.as_tuple().exponent < -16383
    ):
        raise ValueError("invalid annual salary")
    return number


def normalize(row):
    cells = {k: row[k].strip() or None for k in HEADERS}
    if not re.fullmatch(r"[1-9][0-9]*", cells["job_id"] or "") or not cells["title"]:
        raise ValueError("positive integer job_id and nonblank title required")
    annual = cells["currency"] == "USD" and cells["pay_period"] == "YEARLY"
    posted = None
    if cells["listed_time"]:
        millis = Decimal(cells["listed_time"])
        if not millis.is_finite() or millis != millis.to_integral_value() or abs(millis) > 10**15:
            raise ValueError("invalid listed_time milliseconds")
        posted = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(millis))
    skills = None
    if cells["skills_json"]:
        skills = json.loads(cells["skills_json"])
        if not isinstance(skills, list) or not all(
            isinstance(s, str) and s.strip() for s in skills
        ):
            raise ValueError("skills_json must be an array of nonblank strings")
        skills = sorted({s.strip() for s in skills})
    job = dict(
        title=cells["title"],
        company=cells["company_name"],
        location=cells["location"],
        work_type=cells["formatted_work_type"],
        seniority=cells["formatted_experience_level"],
        salary_min=salary(cells["min_salary"]) if annual else None,
        salary_max=salary(cells["max_salary"]) if annual else None,
        description=cells["description"],
        skills=skills,
        posted_at=posted,
    )
    canonical = job.copy()
    for key in ("salary_min", "salary_max"):
        if job[key] is not None:
            integral, _, fraction = format(job[key], "f").partition(".")
            canonical[key] = (integral + "." + fraction.rstrip("0")).rstrip(".")
            if job[key] == 0:
                canonical[key] = "0"
    canonical["posted_at"] = posted.isoformat() if posted else None
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {
        **job,
        "source_id": PREFIX + cells["job_id"],
        "content_hash": hashlib.sha256(encoded.encode()).hexdigest(),
    }


def read_jobs(stream):
    reader = csv.DictReader(stream, strict=True)
    seen = set()
    jobs = []
    try:
        headers = reader.fieldnames or []
        if not set(HEADERS).issubset(headers) or len(set(headers)) != len(headers):
            raise InvalidInput("missing or repeated CSV header; use the prepared postings file")
        for i, row in enumerate(reader, 1):
            try:
                if None in row or None in row.values() or any("\x00" in v for v in row.values()):
                    raise ValueError("invalid field count or NUL character")
                job = normalize(row)
                if job["source_id"] in seen:
                    raise ValueError("duplicate job_id")
            except (ValueError, InvalidOperation, OverflowError) as exc:
                raise InvalidInput(f"rows_read={i} valid={i - 1} rejected=1: {exc}") from exc
            seen.add(job["source_id"])
            jobs.append(job)
    except csv.Error as exc:
        raise InvalidInput(f"CSV error at line {reader.line_num}: {exc}") from exc
    if not jobs:
        raise InvalidInput("empty input")
    return jobs


def ingest(engine, stream, *, expected_rows=None):
    jobs = read_jobs(stream)
    if expected_rows is not None and len(jobs) != expected_rows:
        raise InvalidInput(f"expected {expected_rows} distinct rows; received {len(jobs)}")
    stats = Stats(rows_read=len(jobs), valid=len(jobs))
    table = Job.__table__
    with engine.begin() as conn:
        # Serialize job writers while comparing hashes, counting and applying the snapshot.
        conn.execute(text("LOCK TABLE jobs IN SHARE ROW EXCLUSIVE MODE"))
        prior = {
            row.source_id: row
            for row in conn.execute(
                select(Job.source_id, Job.content_hash, Job.is_active).where(
                    Job.source_id.startswith(PREFIX)
                )
            )
        }
        writes = []
        activate = []
        for job in jobs:
            old = prior.pop(job["source_id"], None)
            if old is None:
                stats.inserted += 1
            elif not old.is_active:
                stats.reactivated += 1
                if old.content_hash == job["content_hash"]:
                    activate.append(old.source_id)
                    continue
            elif old.content_hash == job["content_hash"]:
                stats.unchanged += 1
                continue
            else:
                stats.updated += 1
            writes.append(job)
        for start in range(0, len(writes), 500):
            stmt = insert(table).values(writes[start : start + 500])
            values = {key: stmt.excluded[key] for key in writes[start] if key != "source_id"}
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=[table.c.source_id],
                    set_={**values, "is_active": True, "updated_at": func.clock_timestamp()},
                )
            )
        membership = Job.source_id == any_(bindparam("ids", type_=ARRAY(TEXT)))
        if activate:
            conn.execute(
                update(table)
                .where(membership)
                .values(is_active=True, updated_at=func.clock_timestamp()),
                {"ids": activate},
            )
        if expected_rows is not None:
            missing = [key for key, row in prior.items() if row.is_active]
            if missing:
                stats.deactivated = conn.execute(
                    update(table)
                    .where(membership)
                    .values(is_active=False, updated_at=func.clock_timestamp()),
                    {"ids": missing},
                ).rowcount
    return stats
