"""Fetch and prepare the pinned Kaggle archive. Run as python -m scripts.download_data."""

import argparse
import csv
import hashlib
import json
import shutil
import tempfile
import urllib.request
from collections import defaultdict
from contextlib import contextmanager
from io import TextIOWrapper
from pathlib import Path
from zipfile import ZipFile

from app.services.ingest import HEADERS

URL = (
    "https://www.kaggle.com/api/v1/datasets/download/arshkon/linkedin-job-postings"
    "?datasetVersionNumber=13"
)
SHA256 = "4890ecccfdbd6b7ec0e57af6012cae2e960ba74c10702f5957be365469acc7a4"


@contextmanager
def rows(archive, name):
    with archive.open(name) as raw, TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
        yield csv.DictReader(stream, strict=True)


def verify(path):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != SHA256:
            raise ValueError("Archive checksum differs from the pinned Kaggle v13 download")


def prepare(directory):
    directory.mkdir(exist_ok=True, parents=True)
    path = directory / "linkedin-v13.zip"
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        if not path.exists():
            downloaded = Path(temp) / path.name
            with urllib.request.urlopen(URL, timeout=120) as response, downloaded.open("wb") as out:
                shutil.copyfileobj(response, out)
            verify(downloaded)
            downloaded.replace(path)
        verify(path)
        with ZipFile(path) as archive:
            with rows(archive, "mappings/skills.csv") as labels:
                names = {r["skill_abr"]: r["skill_name"] for r in labels}
            skills = defaultdict(set)
            with rows(archive, "jobs/job_skills.csv") as edges:
                for row in edges:
                    skills[row["job_id"]].add(names[row["skill_abr"]])
            ids = set()
            total = 0
            with rows(archive, "postings.csv") as records:
                for row in records:
                    total += 1
                    key = int(row["job_id"])
                    if key in ids:
                        raise ValueError("duplicate job_id in pinned archive")
                    ids.add(key)
            selected = set(sorted(ids)[:20000])
            if len(selected) != 20000:
                raise ValueError("insufficient distinct source identifiers")
            output = Path(temp) / "sample.csv"
            with (
                rows(archive, "postings.csv") as records,
                output.open("w", encoding="utf-8", newline="") as stream,
            ):
                writer = csv.DictWriter(stream, fieldnames=HEADERS)
                writer.writeheader()
                for row in records:
                    if int(row["job_id"]) in selected:
                        linked = skills.get(row["job_id"])
                        row["skills_json"] = json.dumps(sorted(linked)) if linked else ""
                        writer.writerow({k: row[k] for k in HEADERS})
            output.replace(directory / output.name)
    print(f"archive postings={total}, distinct IDs={len(ids)}, sample={len(selected)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("data"))
    prepare(parser.parse_args().directory)
