import csv
from io import StringIO

import pytest

from app.services.ingest import HEADERS, InvalidInput, read_jobs


def csv_text(*rows):
    buf = StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=HEADERS)
    writer.writeheader()
    for row in rows:
        writer.writerow({"job_id": "21", "title": " Specialist ", **row})
    return buf.getvalue()


def parse(*rows):
    return read_jobs(StringIO(csv_text(*rows)))


def test_normalized_hash():
    raw = dict(
        description=' Line one, "quote"\nsecond ',
        currency="USD",
        pay_period="YEARLY",
        min_salary="12000.00",
        listed_time="1700000000000",
        skills_json='["SQL"," Python ","SQL"]',
    )
    (a,) = parse(raw)
    assert a["title"] == "Specialist" and a["company"] is None
    assert a["description"] == 'Line one, "quote"\nsecond'
    assert a["skills"] == ["Python", "SQL"]
    assert a["posted_at"].isoformat() == "2023-11-14T22:13:20+00:00"
    assert a["salary_min"] == 12000 and len(a["content_hash"]) == 64
    (b,) = parse(dict(raw, min_salary="12000", skills_json='["Python","SQL"]'))
    assert a == b
    (c,) = parse(dict(raw, title="Different"))
    assert a["content_hash"] != c["content_hash"]
    (d,) = parse(dict(raw, pay_period="HOURLY"))
    assert d["salary_min"] is None


@pytest.mark.parametrize(
    "rows",
    [
        [{"title": " "}],
        [{"job_id": ""}],
        [{}, {}],
        [{}, {"title": "Conflict"}],
        [{"listed_time": "yesterday"}],
        [{"skills_json": "{}"}],
    ],
)
def test_invalid_rows_abort(rows):
    with pytest.raises(InvalidInput):
        parse(*rows)
