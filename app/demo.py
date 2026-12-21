from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from app import care, sales, voice
from app.config import DEMO_CLINIC, ROOT
from app.db import transaction

Patient = Literal["P01", "P02"]
SENDERS = {"P01": "33600000001", "P02": "33600000002"}
STATIC = ROOT / "app" / "static"


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session: UUID
    channel: Literal["sales", "care"]
    sender: Patient = "P01"
    text: str | None = Field(default=None, max_length=1000)
    sample: Patient | None = None


def install(app, engine: Engine, model: Path | None):
    router = APIRouter()
    microphone = voice.available(model)

    @router.post("/demo/transcribe")
    async def dictate(request: Request):
        if not microphone:
            raise HTTPException(404)
        mime = request.headers.get("content-type", "").split(";")[0]
        if mime not in voice.FORMATS:
            raise HTTPException(415)
        data = bytearray()
        async for part in request.stream():
            if len(data) + len(part) > 8 * 1024 * 1024:
                raise HTTPException(413)
            data.extend(part)
        try:
            text = await run_in_threadpool(voice.transcribe, bytes(data), mime, model)
        except ValueError:
            raise HTTPException(422, "Note vocale illisible ou trop longue.") from None
        return {"text": text}

    @router.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @router.get("/demo/ordonnance/{patient}")
    def prescription(patient: Patient):
        return FileResponse(
            ROOT / "fixtures" / f"ordonnance-{patient}.pdf",
            media_type="application/pdf",
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/demo/message")
    def message(turn: Turn):
        scope = f"demo:{turn.session.hex}"
        sender = SENDERS[turn.sender]
        with transaction(engine, scope) as conn:
            if turn.channel == "sales":
                reply = (
                    sales.handle(conn, scope, sender, turn.text)
                    if turn.text
                    else {"text": "", "event": "start"}
                )
                return {
                    **reply,
                    "microphone": microphone,
                    "state": sales.snapshot(conn, scope, sender),
                    "document": None,
                }
            if not turn.sample:
                raise HTTPException(422, "Choisissez un bilan de démonstration.")
            pdf = (ROOT / "fixtures" / f"bilan-{turn.sample}.pdf").read_bytes()
            result = care.handle(conn, scope, sender, pdf, DEMO_CLINIC)
            link = f"/demo/ordonnance/{turn.sender}" if result.get("document") else None
            return {
                "text": result["text"],
                "event": result["event"],
                "document": link,
                "state": None,
            }

    app.include_router(router)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
