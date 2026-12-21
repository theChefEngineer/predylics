import hmac
import json
from contextlib import asynccontextmanager
from threading import Event, Thread

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from starlette.concurrency import run_in_threadpool

from app import demo
from app.config import Settings
from app.db import database
from app.dispatch import Dispatcher
from app.whatsapp import messages, signed


def create_app(settings: Settings | None = None, *, start_worker: bool = True, transport=None):
    config = settings or Settings()
    engine = database(config.database_url.get_secret_value())
    stop = Event()
    client = httpx.Client(timeout=25, transport=transport)
    dispatcher = Dispatcher(engine, config, client) if config.mode == "whatsapp" else None

    @asynccontextmanager
    async def lifespan(app):
        worker = None
        if dispatcher and start_worker:
            worker = Thread(target=dispatcher.run, args=(stop,), daemon=True)
            worker.start()
        try:
            yield
        finally:
            stop.set()
            if worker:
                await run_in_threadpool(worker.join, 30)
            client.close()
            engine.dispose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.dispatcher = dispatcher
    app.state.engine = engine

    @app.get("/health")
    def health():
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT 1")
        return {"status": "ok", "mode": config.mode}

    if not dispatcher:
        demo.install(app, engine, config.local_whisper_model)
        return app

    @app.get("/webhook")
    def verify(request: Request):
        params = request.query_params
        token = params.get("hub.verify_token", "").encode()
        expected = config.wa_verify_token.get_secret_value().encode()
        challenge = params.get("hub.challenge")
        if (
            params.get("hub.mode") != "subscribe"
            or not challenge
            or not hmac.compare_digest(token, expected)
        ):
            raise HTTPException(403)
        return PlainTextResponse(challenge)

    @app.post("/webhook")
    async def receive(request: Request):
        body = bytearray()
        async for part in request.stream():
            if len(body) + len(part) > 1024 * 1024:
                raise HTTPException(413)
            body.extend(part)
        signature = request.headers.get("x-hub-signature-256", "")
        if not signed(body, signature, config.wa_app_secret.get_secret_value()):
            raise HTTPException(403)
        try:
            batch = list(messages(json.loads(body), dispatcher.numbers))
        except (ValueError, AttributeError, TypeError, RecursionError):
            raise HTTPException(400) from None
        if batch:
            await run_in_threadpool(dispatcher.enqueue, batch)
        return {"ok": True}

    return app
