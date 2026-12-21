import hashlib
import hmac
import json
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass
from threading import Event

import httpx
from cryptography.fernet import Fernet
from sqlalchemy import (
    Boolean,
    Column,
    Engine,
    Float,
    Integer,
    LargeBinary,
    String,
    Table,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app import care, sales
from app.config import Settings
from app.db import metadata, transaction
from app.intelligence import Intelligence
from app.whatsapp import AUDIO, PDF, Message, WhatsApp

log = logging.getLogger("uvicorn.error")
jobs = Table(
    "whatsapp_jobs",
    metadata,
    Column("seq", Integer, primary_key=True),
    Column("receipt", String(64), nullable=False, unique=True),
    Column("stage", String(16), nullable=False, index=True),
    Column("clinic", Boolean, nullable=False),
    Column("body", LargeBinary),
    Column("event", String(48)),
    Column("updated", Float, nullable=False),
)


@dataclass
class Input:
    text: str = ""
    pdf: bytes = b""
    suggestion: dict | None = None
    error: str = ""


class Dispatcher:
    def __init__(self, engine: Engine, settings: Settings, client: httpx.Client):
        self.engine = engine
        self.wa = WhatsApp(settings, client)
        self.ai = Intelligence(settings, client)
        self.sales_phone = settings.wa_sales_phone_id
        self.test_recipient = settings.wa_test_recipient
        self.clinic = settings.clinic_config
        self.clinic_phone = care.phone_number_id(self.clinic) if self.clinic else None
        self.numbers = {v for v in (self.sales_phone, self.clinic_phone) if v}
        self.key = settings.queue_key.get_secret_value().encode()
        self.cipher = Fernet(self.key)

    def _allowed(self, contact: str) -> bool:
        return self.test_recipient is None or contact == self.test_recipient

    def enqueue(self, batch: Iterable[Message]) -> None:
        insert = pg_insert if self.engine.dialect.name == "postgresql" else sqlite_insert
        with transaction(self.engine, "inbox") as conn:
            for msg in batch:
                if not self._allowed(msg.sender):
                    continue
                receipt = hashlib.sha256(f"{msg.phone}:{msg.id}".encode()).hexdigest()
                stmt = insert(jobs).values(
                    receipt=receipt,
                    updated=time.time(),
                    stage="pending",
                    clinic=msg.phone == self.clinic_phone,
                    body=self.cipher.encrypt(msg.model_dump_json().encode()),
                )
                conn.execute(stmt.on_conflict_do_nothing(index_elements=["receipt"]))

    def _read(self, msg: Message) -> Input:
        if msg.phone == self.clinic_phone:
            if msg.kind == "document" and care.authorized_sender(self.clinic, msg.sender):
                try:
                    pdf, _ = self.wa.download(msg, {PDF}, care.MAX_PDF_BYTES)
                    return Input(pdf=pdf)
                except (httpx.HTTPError, ValueError, KeyError):
                    pass
            return Input(error="Envoi automatique impossible. Veuillez contacter le cabinet.")
        if msg.phone != self.sales_phone:
            raise ValueError("Unconfigured number")
        text = msg.text
        if msg.kind == "audio" and self.ai.supports_voice:
            try:
                audio, mime = self.wa.download(msg, set(AUDIO), 8 * 1024 * 1024)
                text = self.ai.transcribe(audio, mime, AUDIO[mime])
            except (httpx.HTTPError, KeyError, ValueError, AttributeError):
                text = ""
        if not text or len(text) > 1000:
            return Input(error="Merci d’écrire votre demande en un court message texte.")
        return Input(text=text, suggestion=self.ai.suggest(text))

    def _prepare(self, row, msg: Message) -> None:
        data = self._read(msg)
        with transaction(self.engine, "live") as conn:
            claim = update(jobs).filter_by(seq=row.seq, stage="pending").values(stage="ready")
            if not conn.execute(claim).rowcount:
                return
            if data.error:
                result = {"text": data.error, "event": "input_rejected"}
            elif msg.phone == self.clinic_phone:
                result = care.handle(conn, "clinic", msg.sender, data.pdf, self.clinic)
            else:
                sender = hmac.digest(self.key, msg.sender.encode(), "sha256").hex()
                result = sales.handle(conn, "piolet", sender, data.text, suggestion=data.suggestion)
            reply = {"phone": msg.phone, "to": msg.sender, "text": result["text"]}
            if result.get("document"):
                reply["digest"] = hashlib.sha256(result["document"]).hexdigest()
                reply["authorization_id"] = result["authorization_id"]
            encrypted = self.cipher.encrypt(json.dumps(reply).encode())
            conn.execute(
                update(jobs)
                .filter_by(seq=row.seq)
                .values(body=encrypted, updated=time.time(), event=result["event"])
            )

    def _change(self, seq: int, before: str, after: str) -> bool:
        with self.engine.begin() as conn:
            stmt = (
                update(jobs)
                .filter_by(seq=seq, stage=before)
                .values(stage=after, body=None, updated=time.time())
            )
            return conn.execute(stmt).rowcount == 1

    def _send(self, seq: int, reply: dict) -> None:
        phone, recipient = reply["phone"], reply["to"]
        if phone not in self.numbers:
            raise ValueError("Unconfigured number")
        media = None
        if "digest" in reply:
            if phone != self.clinic_phone or care.phone_number_id(self.clinic) != phone:
                raise ValueError("Clinic changed")
            document = care.authorized_prescription(
                self.clinic, recipient, reply["digest"], reply["authorization_id"]
            )
            if not document:
                raise ValueError("Authorization changed")
            media = self.wa.upload(phone, document)
        if not self._change(seq, "ready", "sending"):
            return
        try:
            self.wa.send(phone, recipient, reply["text"], media)
        except Exception:
            self._change(seq, "sending", "review")
            raise
        self._change(seq, "sending", "accepted")

    def step(self) -> bool:
        active = jobs.c.stage.in_(["pending", "ready", "sending"])
        with self.engine.connect() as conn:
            row = conn.execute(select(jobs).where(active).order_by(jobs.c.seq).limit(1)).first()
        if row is None:
            return False
        if row.stage == "sending":
            if time.time() - row.updated < 120:
                return False
            self._change(row.seq, "sending", "review")
            log.error("WhatsApp job %s needs review after interruption", row.seq)
            return True
        try:
            payload = json.loads(self.cipher.decrypt(row.body, ttl=3600))
            if payload["phone"] != (self.clinic_phone if row.clinic else self.sales_phone):
                raise ValueError("Service reassigned")
            if not self._allowed(payload["sender" if row.stage == "pending" else "to"]):
                raise ValueError("Contact outside test scope")
            if row.stage == "pending":
                self._prepare(row, Message.model_validate(payload))
            else:
                self._send(row.seq, payload)
        except Exception as exc:
            self._change(row.seq, row.stage, "review")
            log.error("WhatsApp job %s needs review (%s)", row.seq, type(exc).__name__)
        return True

    def run(self, stop: Event):
        while not stop.is_set():
            try:
                if not self.step():
                    stop.wait(0.5)
            except Exception as exc:
                log.error("Queue temporarily unavailable (%s)", type(exc).__name__)
                stop.wait(2)
