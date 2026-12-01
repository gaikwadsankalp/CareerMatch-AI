"""Independent checks against the stored posting, separate from SQL candidate selection."""


def eligible(job, prefs, filters):
    if not job.is_active or prefs.remote is not None:
        return False
    for field in ("location", "work_type", "seniority"):
        wanted = getattr(filters, field)
        if wanted is not None and getattr(job, field) != wanted:
            return False
    for floor in (prefs.min_salary, filters.salary_min):
        if floor is not None and (job.salary_min is None or job.salary_min < floor):
            return False
    if filters.salary_max is not None and (
        job.salary_max is None or job.salary_max > filters.salary_max
    ):
        return False
    if not set(prefs.must_have_skills + filters.required_skills).issubset(job.skills or []):
        return False
    for term in prefs.dealbreakers:
        if term.field == "skill":
            if job.skills is None or None in job.skills or term.value in job.skills:
                return False
        else:
            value = getattr(job, "title" if term.field == "role" else term.field)
            if value is None or value == term.value:
                return False
    return True
