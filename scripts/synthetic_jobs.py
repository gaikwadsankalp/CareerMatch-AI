"""Original C8 acceptance fixtures. Salaries are annual USD; all employers are fictional."""

from typing import NamedTuple


class Posting(NamedTuple):
    title: str
    company: str
    location: str
    work_type: str
    seniority: str
    salary_min: int
    salary_max: int
    skills: tuple[str, ...]
    description: str


POSTINGS = (
    Posting(
        "Java Backend Developer",
        "Parcel Loom Works",
        "Raleigh, NC",
        "Full-time",
        "Mid-level",
        112000,
        134000,
        ("Java", "SQL", "Information Technology"),
        "Build Java services that reconcile package scans when a depot loses its connection.",
    ),
    Posting(
        "Java Backend Engineer",
        "Reed Kiln Instruments",
        "Madison, WI",
        "Full-time",
        "Senior",
        128000,
        155000,
        ("Java", "PostgreSQL", "Information Technology"),
        "Design a Java backend for kiln telemetry and test how delayed readings affect alerts.",
    ),
    Posting(
        "Contract Java Backend Developer",
        "Tally Kettle Studio",
        "Austin, TX",
        "Contract",
        "Senior",
        140000,
        164000,
        ("Java", "Spring", "SQL"),
        "Replace a batch invoice importer with a Java service that explains every rejected row.",
    ),
    Posting(
        "Junior Java Developer",
        "Cone Orchard Devices",
        "Boise, ID",
        "Full-time",
        "Entry-level",
        72000,
        90000,
        ("Java", "Information Technology"),
        "Maintain the backend for a seed inventory terminal and add tests for its barcode reader.",
    ),
    Posting(
        "Full Stack Software Engineer",
        "Blue Spindle Ledger",
        "Denver, CO",
        "Full-time",
        "Mid-level",
        115000,
        139000,
        ("React", "Python", "Information Technology"),
        "Build a full stack planning board where repair crews can reschedule work orders.",
    ),
    Posting(
        "Full Stack Engineer",
        "Mica Slope Press",
        "Portland, OR",
        "Contract",
        "Mid-level",
        104000,
        120000,
        ("TypeScript", "SQL"),
        "Connect a print shop's proofing interface to a queue that batches color corrections.",
    ),
    Posting(
        "Platform Software Engineer",
        "Turnstone Gauge Lab",
        "Albany, NY",
        "Full-time",
        "Senior",
        119000,
        147000,
        ("Python", "Linux", "Information Technology"),
        "Design a replayable software pipeline for comparing a fleet of calibration gauges.",
    ),
    Posting(
        "Warehouse Systems Analyst",
        "Elm Shuttle Supply",
        "Toledo, OH",
        "Part-time",
        "Associate",
        50000,
        65000,
        ("SQL", "Spreadsheets"),
        "Study missed handoffs between packing shifts and prototype checks for tote labels.",
    ),
)
