import base64
import hashlib
import hmac
import json
import os

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app import care, sales
from app.config import DEMO_CLINIC, ROOT, Settings
from app.dispatch import jobs
from app.main import create_app

SHOP, CLINIC, SENDER = "101", "102", "33600000001"
VOICE = b"OggS-audio-note"
MEDIA = {
    "11": VOICE,
    "12": (ROOT / "fixtures/bilan-P01.pdf").read_bytes(),
    "13": (ROOT / "fixtures/bilan-P02.pdf").read_bytes(),
}


def inbound(mid, text="Catalogue", *, media=None, sender=SENDER, checksum=None):
    kind = "text" if media is None else "audio" if media == "11" else "document"
    data = {"body": text} if media is None else {"id": media, "sha256": checksum}
    return {"id": mid, "from": sender, "type": kind, kind: data}


class Sandbox:
    def __init__(self):
        self.requests = []
        self.sent = []
        self.uploads = []
        self.metadata = {}
        self.suggestion = {}
        self.timeout = False

    def respond(self, request):
        self.requests.append(request)
        host = request.url.host
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if host == "api.openai.com":
            assert request.headers["authorization"] == "Bearer fake-ai"
            if endpoint == "transcriptions":
                assert VOICE in request.content
                return httpx.Response(
                    200, json={"text": "Il me faut sept mètres carrés de plaques standard."}
                )
            assert endpoint == "responses"
            output = {"type": "output_text", "text": json.dumps(self.suggestion)}
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "output": [{"type": "message", "content": [output]}],
                },
            )
        assert request.headers["authorization"] == "Bearer fake-meta"
        if host == "lookaside.fbsbx.com":
            return httpx.Response(200, content=MEDIA[endpoint])
        assert host == "graph.facebook.com"
        if endpoint == "messages":
            self.sent.append(json.loads(request.content))
            if self.timeout:
                raise httpx.ReadTimeout("Lost acknowledgment")
            return httpx.Response(200, json={"messages": [{"id": "outbound-id"}]})
        if endpoint == "media":
            assert request.url.path.endswith(f"/{CLINIC}/media")
            self.uploads.append(request.content)
            return httpx.Response(200, json={"id": "42"})
        audio = endpoint == "11"
        assert request.url.params["phone_number_id"] == (SHOP if audio else CLINIC)
        return httpx.Response(
            200,
            json={
                "url": f"https://lookaside.fbsbx.com/{endpoint}",
                "mime_type": "audio/ogg; codecs=opus" if audio else "application/pdf",
                "file_size": len(MEDIA[endpoint]),
                "sha256": hashlib.sha256(MEDIA[endpoint]).hexdigest(),
                **self.metadata,
            },
        )

    def post(self, body, secret=b"fake-signature"):
        signature = "sha256=" + hmac.digest(secret, body, "sha256").hex()
        return self.http.post("/webhook", content=body, headers={"X-Hub-Signature-256": signature})

    def receive(self, *items, phone=SHOP):
        value = {"metadata": {"phone_number_id": phone}, "messages": items}
        change = {"field": "messages", "value": value}
        data = {"object": "whatsapp_business_account", "entry": [{"changes": [change]}]}
        assert self.post(json.dumps(data).encode()).json() == {"ok": True}

    def rows(self):
        with self.dispatcher.engine.connect() as conn:
            return conn.execute(select(jobs).order_by(jobs.c.seq)).all()

    def drain(self, expected="accepted"):
        for _ in range(32):
            if not self.dispatcher.step():
                rows = self.rows()
                assert all(row.stage == expected and row.body is None for row in rows)
                return [row.event for row in rows]
        pytest.fail("Dispatcher did not reach idle")


@pytest.fixture
def bot(tmp_path, monkeypatch, queue_url, request):
    for key in list(os.environ):
        if key.lower() in Settings.model_fields:
            monkeypatch.delenv(key)
    config = json.loads(DEMO_CLINIC.read_text())
    config["phone_number_id"] = CLINIC
    for entry in config["patients"].values():
        entry["prescription"] = str((DEMO_CLINIC.parent / entry["prescription"]).resolve())
    clinic = tmp_path / "clinic.json"
    clinic.write_text(json.dumps(config))
    settings = Settings(
        _env_file=None,
        mode="whatsapp",
        database_url=queue_url,
        wa_sales_phone_id=SHOP,
        wa_test_recipient=getattr(request, "param", None),
        clinic_config=clinic,
        wa_verify_token="test-token",
        wa_app_secret="fake-signature",
        wa_access_token="fake-meta",
        openai_api_key="fake-ai",
        queue_key=Fernet.generate_key().decode(),
    )
    sandbox = Sandbox()
    app = create_app(settings, start_worker=False, transport=httpx.MockTransport(sandbox.respond))
    sandbox.dispatcher = app.state.dispatcher
    with TestClient(app) as client:
        sandbox.http = client
        yield sandbox


def test_challenge_and_signed_webhook_filtering(bot):
    params = {"hub.mode": "subscribe", "hub.verify_token": "test-token", "hub.challenge": "00042"}
    assert bot.http.get("/webhook", params=params).text == "00042"
    params["hub.verify_token"] = "wrong"
    assert bot.http.get("/webhook", params=params).status_code == 403
    assert bot.http.get("/").status_code == 404
    assert bot.post(b"{}", b"wrong").status_code == 403
    assert bot.post(b"{").status_code == 400
    assert bot.post(b"0" * (1024 * 1024 + 1)).status_code == 413
    assert bot.post(b'{"object":"other"}').status_code == 200
    bot.receive(inbound("1"), phone="999")
    bot.receive(inbound("2", sender="invalid"), {}, {"type": "text"})
    assert bot.drain() == []
    assert not bot.requests


@pytest.mark.parametrize("bot", [SENDER], indirect=True)
def test_only_configured_test_contact_is_queued_and_answered(bot):
    assert SENDER not in repr(bot.dispatcher.ai.settings)
    other = "33600000002"
    bot.receive(inbound("1", media="11", sender=other), inbound("2", "5 HYD"))
    bot.receive(inbound("3", media="13", sender=other), phone=CLINIC)
    assert len(bot.rows()) == 1
    assert bot.drain() == ["quote_created"]
    assert len(bot.requests) == 1
    assert bot.sent[0]["to"] == SENDER


def test_restricted_contact_is_rechecked_before_processing_and_sending(bot):
    bot.receive(inbound("1"), inbound("2", media="11"))
    assert bot.dispatcher.step()
    assert [row.stage for row in bot.rows()] == ["ready", "pending"]
    bot.dispatcher.test_recipient = "33600000002"
    assert bot.drain(expected="review") == ["catalog", None]
    assert not bot.requests


def test_voice_quote_replacement_and_delivery_retries(bot):
    digest = base64.b64encode(hashlib.sha256(VOICE).digest()).decode()
    batch = [
        inbound("a", media="11", checksum=digest),
        inbound("b", "Non, finalement cinq plaques hydrofuges grand format."),
        inbound("c", "Je valide le devis 1"),
        inbound("d", "Je valide le devis 2"),
    ]
    bot.receive(*batch)
    bot.receive(*batch)
    pending = bot.rows()
    assert len(pending) == 4
    assert all(row.stage == "pending" and SENDER.encode() not in row.body for row in pending)
    assert b"finalement" not in pending[1].body
    assert bot.dispatcher.step()
    ready = bot.rows()[0]
    assert ready.stage == "ready" and b"Devis" not in ready.body
    assert json.loads(bot.dispatcher.cipher.decrypt(ready.body))["to"] == SENDER
    assert bot.drain() == ["quote_created", "quote_created", "stale_quote", "order_confirmed"]
    bot.receive(*batch)
    assert not bot.dispatcher.step()
    assert len(bot.sent) == 4
    assert all(m["to"] == SENDER and m["type"] == "text" for m in bot.sent)
    texts = [m["text"]["body"] for m in bot.sent]
    assert "27,60 €" in texts[0] and "74,00 €" in texts[1]
    assert "Votre commande est confirmée" in texts[3]
    assert sum(r.url.host == "api.openai.com" for r in bot.requests) == 1
    with bot.dispatcher.engine.connect() as conn:
        assert conn.scalar(select(sales.inventory.c.available).filter_by(sku="HYD")) == 7
        assert SENDER not in conn.scalars(select(sales.quotes.c.sender)).all()


def test_structured_suggestions_and_rejected_extra_fields(bot):
    text = "Il me faut trois panneaux courts pour pièce humide."
    bot.suggestion = {"sku": "MINI", "quantity": 3, "unit": "pieces"}
    bot.receive(inbound("1", text))
    assert bot.drain() == ["quote_created"]
    assert "26,70 €" in bot.sent[0]["text"]["body"]
    request = json.loads(bot.requests[0].content)
    assert request["input"] == text and request["store"] is False
    assert request["text"]["format"]["strict"] is True
    bot.suggestion["confirm"] = True
    bot.receive(inbound("2", text, sender="33600000002"))
    assert bot.drain()[-1] == "clarification_needed"


def test_clinic_checks_patient_before_upload_and_sends_once(bot):
    report = inbound("2", media="12")
    bot.receive(inbound("1", media="13"), report, report, inbound("3", media="12"), phone=CLINIC)
    assert bot.drain() == ["document_rejected", "prescription_sent", "prescription_duplicate"]
    assert [m["type"] for m in bot.sent] == ["text", "document", "text"]
    assert len(bot.uploads) == 1
    assert (ROOT / "fixtures/ordonnance-P01.pdf").read_bytes() in bot.uploads[0]
    assert bot.sent[1]["document"]["id"] == "42"
    assert bot.sent[1]["document"]["filename"] == "ordonnance.pdf"
    assert all(m["to"] == SENDER for m in bot.sent)
    assert all(r.url.host != "api.openai.com" for r in bot.requests)


def test_unknown_sender_and_clinic_audio_do_not_fetch_media(bot):
    bot.receive(
        inbound("1", media="12", sender="33600000009"), inbound("2", media="11"), phone=CLINIC
    )
    assert bot.drain() == ["input_rejected", "input_rejected"]
    assert all(r.url.path.endswith(f"/{CLINIC}/messages") for r in bot.requests)
    assert len(bot.sent) == 2


@pytest.mark.parametrize("change", ["revoked", "phone"])
def test_clinic_change_between_validation_and_submission_stops_delivery(bot, change):
    bot.receive(inbound("1", media="12"), phone=CLINIC)
    assert bot.dispatcher.step()
    queued = bot.rows()[0]
    assert queued.stage == "ready"
    reply = json.loads(bot.dispatcher.cipher.decrypt(queued.body))
    assert "digest" in reply and "document" not in reply
    path = bot.dispatcher.clinic
    config = json.loads(path.read_text())
    if change == "revoked":
        del config["patients"][SENDER]
    else:
        config["phone_number_id"] = "999"
    path.write_text(json.dumps(config))
    bot.drain(expected="review")
    assert not bot.sent and not bot.uploads


@pytest.mark.parametrize(
    "meta",
    [
        {"url": "https://lookaside.fbsbx.com.invalid/file"},
        {"url": "http://lookaside.fbsbx.com/file"},
        {"file_size": care.MAX_PDF_BYTES + 1},
        {"mime_type": "application/zip"},
    ],
)
def test_untrusted_or_invalid_media_never_downloaded(bot, meta):
    bot.metadata = meta
    bot.receive(inbound("1", media="12"), phone=CLINIC)
    assert bot.drain() == ["input_rejected"]
    assert all(r.url.host == "graph.facebook.com" for r in bot.requests)
    assert not bot.uploads


def test_bad_audio_digest_never_reaches_transcription(bot):
    bot.receive(inbound("1", media="11", checksum="0" * 64))
    assert bot.drain() == ["input_rejected"]
    assert all(r.url.host != "api.openai.com" for r in bot.requests)


def test_uncertain_send_is_scrubbed_and_not_retried(bot):
    bot.timeout = True
    bot.receive(inbound("1"))
    assert bot.drain(expected="review") == ["catalog"]
    bot.receive(inbound("1"))
    assert not bot.dispatcher.step()
    assert len(bot.sent) == 1


def test_interrupted_send_is_flagged_after_grace_period(bot):
    bot.receive(inbound("1"))
    with bot.dispatcher.engine.begin() as conn:
        conn.execute(update(jobs).values(stage="sending", body=None))
    assert not bot.dispatcher.step()
    with bot.dispatcher.engine.begin() as conn:
        conn.execute(update(jobs).values(updated=0))
    bot.drain(expected="review")
    assert not bot.requests


def test_reassigning_clinic_number_does_not_expose_pending_audio_to_ai(bot):
    bot.receive(inbound("1", media="11"), phone=CLINIC)
    bot.dispatcher.sales_phone, bot.dispatcher.clinic_phone = CLINIC, SHOP
    assert bot.drain(expected="review") == [None]
    assert not bot.requests


def test_download_limit_applies_even_if_metadata_understates_size(bot, monkeypatch):
    monkeypatch.setitem(MEDIA, "12", bytes(care.MAX_PDF_BYTES + 1))
    bot.metadata = {"file_size": 1}
    bot.receive(inbound("1", media="12"), phone=CLINIC)
    assert bot.drain() == ["input_rejected"]
    assert not bot.uploads


def test_worker_resumes_pending_job_after_restart(bot):
    import time

    bot.receive(inbound("queued", "5 HYD"))
    assert bot.rows()[0].stage == "pending"
    app = create_app(bot.dispatcher.ai.settings, transport=httpx.MockTransport(bot.respond))
    with TestClient(app):
        limit = time.monotonic() + 5
        while bot.rows()[0].stage != "accepted" and time.monotonic() < limit:
            time.sleep(0.05)
    assert bot.rows()[0].stage == "accepted"
    assert len(bot.sent) == 1
    assert "74,00 €" in bot.sent[0]["text"]["body"]
