from fastapi import FastAPI

app = FastAPI(title="CareerMatch AI")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
