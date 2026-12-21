from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import ROOT, Settings
from app.main import create_app


@pytest.fixture
def browser(tmp_path):
    settings = Settings(
        mode="demo", database_url=f"sqlite:///{tmp_path}/demo.sqlite", _env_file=None
    )
    with TestClient(create_app(settings)) as client:
        yield client


def test_demo_is_local_and_sessions_do_not_share_stock(browser):
    assert browser.get("/").status_code == 200
    assert browser.get("/health").json() == {"status": "ok", "mode": "demo"}
    assert browser.get("/webhook").status_code == 404
    session = str(uuid4())

    def send(text, user=session):
        return browser.post(
            "/demo/message", json={"session": user, "channel": "sales", "text": text}
        ).json()

    first = send("7 m² standard")["state"]
    assert first["requested_m2"] == 7
    assert first["quote"]["total_cents"] == 2760
    assert send("5 plaques HYD")["state"]["requested_m2"] is None
    assert send("Je valide le devis 1")["event"] == "stale_quote"
    result = send("Je valide le devis 2")
    assert result["state"]["quote"]["total_cents"] == 7400
    assert result["state"]["stock"][1]["available"] == 7
    assert send("", str(uuid4()))["state"]["stock"][1]["available"] == 12
    lines = send("4 STD et 1,5 m² MINI", str(uuid4()))["state"]["lines"]
    assert [(line["sku"], line["quantity"]) for line in lines] == [("STD", 4), ("MINI", 1)]


def test_demo_pdf_routing_and_bad_inputs(browser):
    user = {"channel": "care", "session": str(uuid4()), "sender": "P02"}
    assert browser.post("/demo/message", json=user).status_code == 422
    for sample, event in [
        ("P01", "document_rejected"),
        ("P02", "prescription_sent"),
        ("P02", "prescription_duplicate"),
    ]:
        response = browser.post("/demo/message", json={**user, "sample": sample}).json()
        assert response["event"] == event
        if event == "prescription_sent":
            pdf = browser.get(response["document"])
            assert pdf.content == (ROOT / "fixtures/ordonnance-P02.pdf").read_bytes()
        else:
            assert response["document"] is None
    assert browser.get("/demo/ordonnance/unlisted").status_code == 422


def test_live_mode_requires_secrets():
    with pytest.raises(ValidationError, match="Missing WhatsApp secrets"):
        Settings(mode="whatsapp", wa_access_token=None, _env_file=None)
