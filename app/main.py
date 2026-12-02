from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.chat import router as chat_router
from app.api.demo import router as demo_router
from app.api.feedback import router as feedback_router
from app.api.prefs import router as prefs_router
from app.api.search import router as search_router
from app.api.users import router as users_router
from app.observability import RequestLogging

app = FastAPI(title="CareerMatch AI")
app.add_middleware(RequestLogging)
app.include_router(demo_router)
app.include_router(feedback_router)
app.include_router(users_router)
app.include_router(chat_router)
app.include_router(search_router)
app.include_router(prefs_router)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    # Raw validation inputs and user-controlled field names may contain credentials.
    details = []
    for error in exc.errors():
        location = error.get("loc", ())[:1]
        details.append({"type": error["type"], "msg": "Invalid request value", "loc": location})
    return JSONResponse(status_code=422, content={"detail": details})


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
