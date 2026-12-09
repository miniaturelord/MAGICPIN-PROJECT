"""FastAPI transport for the judge and the isolated dataset replay console."""

from datetime import datetime, timezone
import os
from pathlib import Path
import time
from typing import Annotated, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from bot import instant
from service import APIError, JudgeService


ROOT = Path(__file__).resolve().parent
START = time.monotonic()
TEST = JudgeService()
UTC = timezone.utc
CAP = 500_000
Id = Annotated[str, Field(min_length=1, max_length=256)]
api = FastAPI(title="Vera | magicpin AI Challenge", version="1.0.0")


class Push(BaseModel):
    scope: str
    context_id: Id
    version: Annotated[int, Field(strict=True, ge=0)]
    payload: dict
    delivered_at: datetime


class Tick(BaseModel):
    now: datetime
    available_triggers: list[Id] | None = None


class Reply(BaseModel):
    conversation_id: Id
    merchant_id: Id | None = None
    customer_id: Id | None = None
    from_role: Literal["merchant", "customer"]
    message: Annotated[str, Field(max_length=8192)]
    received_at: datetime
    turn_number: Annotated[int, Field(strict=True, ge=1)]


@api.exception_handler(APIError)
async def handle_policy_error(_, exc):
    return JSONResponse(exc.body, status_code=exc.status)


@api.exception_handler(RequestValidationError)
async def handle_validation_error(_, exc):
    fields = ["/".join(str(part) for part in error["loc"]) for error in exc.errors()]
    return JSONResponse({"accepted": False, "reason": "invalid_request", "details": ", ".join(fields)}, status_code=400)


@api.middleware("http")
async def request_size(request: Request, call_next):
    if request.method == "POST":
        size = request.headers.get("content-length")
        if size and size.isdecimal() and int(size) > CAP:
            return JSONResponse({"accepted": False, "reason": "payload_too_large"}, status_code=413)
        if not size:
            # For chunked uploads let the endpoint consume the bounded body with a fresh receive.
            chunks = bytearray()
            async for chunk in request.stream():
                chunks.extend(chunk)
                if len(chunks) > CAP:
                    return JSONResponse({"accepted": False, "reason": "payload_too_large"}, status_code=413)
            body = bytes(chunks)

            async def receive():
                return {"type": "http.request", "body": body, "more_body": False}

            request = Request(request.scope, receive=receive)
    return await call_next(request)


@api.get("/v1/healthz")
def health():
    return {"status": "ok", "uptime_seconds": int(time.monotonic() - START), "contexts_loaded": TEST.counts()}


@api.get("/v1/metadata")
def metadata():
    return {
        "team_name": os.getenv("VERA_TEAM_NAME", "Vera Merchant Assistant"),
        "team_members": [member.strip() for member in os.getenv("VERA_TEAM_MEMBERS", "").split(",") if member.strip()],
        "model": "Deterministic four-context composer",
        "approach": "Trigger routing, source evidence, consent-aware scheduling, and stateful intent replay",
        "contact_email": os.getenv("VERA_CONTACT_EMAIL", ""),
        "version": "1.0.0",
        "submitted_at": os.getenv("VERA_SUBMITTED_AT") or None,
    }


@api.post("/v1/context")
def push(body: Push):
    return TEST.ingest(body.scope, body.context_id, body.version, body.payload, datetime.now(UTC).isoformat())


@api.post("/v1/tick")
def tick(body: Tick):
    return {"actions": TEST.tick(instant(body.now.isoformat()), body.available_triggers)}


@api.post("/v1/reply")
def reply(body: Reply):
    return TEST.inbound(body.conversation_id, body.merchant_id, body.customer_id, body.from_role, body.message,
                        instant(body.received_at.isoformat()), body.turn_number)


@api.post("/v1/teardown")
def teardown():
    TEST.reset()
    return {"status": "ok"}


from demo import router as demo_router

api.include_router(demo_router)
api.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@api.get("/", include_in_schema=False)
def index():
    return FileResponse(ROOT / "static" / "index.html")


@api.get("/download/submission.jsonl", include_in_schema=False)
def submission():
    return FileResponse(ROOT / "submission.jsonl", filename="submission.jsonl")


@api.get("/download/README.md", include_in_schema=False)
def readme():
    return FileResponse(ROOT / "README.md", media_type="text/markdown", filename="README.md")
