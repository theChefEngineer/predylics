import json
import sys
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from pypdf import PdfWriter
from sqlalchemy import create_engine, select

from app import care

ROOT = Path(__file__).resolve().parents[1]
CLINIC = ROOT / "config/clinic.example.json"
SENDER = "33600000001"
OTHER = "33600000002"


def pdf(name):
    return (ROOT / "fixtures" / f"{name}.pdf").read_bytes()


@pytest.fixture
def engine(tmp_path):
    db = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    care.deliveries.create(db)
    yield db
    db.dispose()


@pytest.fixture
def conn(engine):
    with engine.begin() as connection:
        yield connection


@pytest.fixture
def config(tmp_path):
    conf = json.loads(CLINIC.read_text())
    for entry in conf["patients"].values():
        entry["prescription"] = str((CLINIC.parent / entry["prescription"]).resolve())
    return tmp_path / "clinic.json", conf


def test_routes_authorized_file_for_each_sender_and_stores_only_opaque_tickets(conn):
    assert care.phone_number_id(CLINIC) == "demo-clinic"
    for sender, patient in [(SENDER, "P01"), (OTHER, "P02")]:
        result = care.handle(conn, "clinic", sender, pdf(f"bilan-{patient}"), CLINIC)
        assert result["event"] == "prescription_sent"
        assert result["document"] == pdf(f"ordonnance-{patient}")
        assert result["filename"] == "ordonnance.pdf"
        entry = json.loads(CLINIC.read_text())["patients"][sender]
        assert result["authorization_id"] == entry["authorization_id"]
        assert patient not in result["text"]
    rows = conn.execute(select(care.deliveries)).all()
    assert len(rows) == 2
    assert all(len(row) == 1 and len(row.ticket) == 64 for row in rows)


def test_wrong_sender_wrong_type_and_malformed_input_give_no_identity_hints(conn):
    responses = []
    for sender, data in [
        ("33100000000", pdf("bilan-P01")),
        (SENDER, pdf("bilan-P02")),
        (SENDER, pdf("ordonnance-P01")),
        (SENDER, b""),
        (SENDER, b"%PDF-1.4\n%%EOF"),
        (SENDER, pdf("bilan-P01") + bytes(care.MAX_PDF_BYTES)),
        (SENDER, pdf("bilan-P01") + pdf("bilan-P02")),
        (SENDER, pdf("bilan-P01") + b"unexpected payload"),
    ]:
        result = care.handle(conn, "clinic", sender, data, CLINIC)
        assert result["event"] == "document_rejected"
        assert result["document"] is result["filename"] is None
        responses.append(result["text"])
    assert len(set(responses)) == 1
    assert conn.execute(select(care.deliveries)).first() is None


@pytest.mark.parametrize("kind", ["multiple", "encrypted", "mixed"])
def test_ambiguous_documents_require_manual_review(conn, kind):
    writer = PdfWriter()
    writer.append(BytesIO(pdf("bilan-P01")))
    if kind == "multiple":
        writer.append(BytesIO(pdf("bilan-P02")))
    elif kind == "encrypted":
        writer.encrypt("secret")
    else:
        writer.pages[0].merge_page(writer.pages[0])
    out = BytesIO()
    writer.write(out)
    result = care.handle(conn, "clinic", SENDER, out.getvalue(), CLINIC)
    assert result["event"] == "document_rejected"
    assert result["document"] is None


@pytest.mark.parametrize("issue", ["missing", "digest", "wrong_patient"])
def test_checks_preapproved_file_before_claiming_the_authorization(conn, config, issue):
    path, conf = config
    entry = conf["patients"][SENDER]
    if issue == "missing":
        entry["prescription"] = "missing.pdf"
    elif issue == "digest":
        entry["sha256"] = "0" * 64
    else:
        other = conf["patients"][OTHER]
        entry.update(prescription=other["prescription"], sha256=other["sha256"])
    path.write_text(json.dumps(conf))
    result = care.handle(conn, "clinic", SENDER, pdf("bilan-P01"), path)
    assert result["event"] == "authorization_unavailable"
    assert result["document"] is None
    assert care.handle(conn, "clinic", SENDER, pdf("bilan-P01"), CLINIC)["document"]


@pytest.mark.parametrize("field", ["patient_id", "authorization_id", "duplicate_key"])
def test_invalid_or_ambiguous_configuration_fails_closed(conn, config, field):
    path, conf = config
    patients = conf["patients"]
    if field == "duplicate_key":
        path.write_text(json.dumps(conf).replace(OTHER, SENDER))
    else:
        patients[OTHER][field] = patients[SENDER][field]
        path.write_text(json.dumps(conf))
    with pytest.raises(ValueError, match="Configuration du cabinet"):
        care.phone_number_id(path)
    assert care.handle(conn, "clinic", SENDER, pdf("bilan-P01"), path)["document"] is None


def test_new_message_and_edited_metadata_cannot_bypass_authorization(conn, config):
    path, conf = config
    path.write_text(json.dumps(conf))
    assert care.handle(conn, "clinic", SENDER, pdf("bilan-P01"), path)["document"]
    writer = PdfWriter()
    writer.append(BytesIO(pdf("bilan-P01")))
    writer.add_metadata({"/Title": "Nouvel envoi"})
    out = BytesIO()
    writer.write(out)
    report = out.getvalue()
    retry = care.handle(conn, "clinic", SENDER, report, path)
    assert retry["event"] == "prescription_duplicate"
    assert retry["document"] is None
    conf["patients"][SENDER]["authorization_id"] = str(uuid4())
    path.write_text(json.dumps(conf))
    assert care.handle(conn, "clinic", SENDER, report, path)["document"] == pdf("ordonnance-P01")


def test_rollback_leaves_authorization_available_for_retry(engine):
    with engine.connect() as conn:
        assert care.handle(conn, "clinic", SENDER, pdf("bilan-P01"), CLINIC)["document"]
        conn.rollback()
    with engine.begin() as conn:
        assert care.handle(conn, "clinic", SENDER, pdf("bilan-P01"), CLINIC)["document"]


def test_concurrent_requests_claim_only_one_document_per_scope(engine):
    def request(scope):
        with engine.begin() as conn:
            return care.handle(conn, scope, SENDER, pdf("bilan-P01"), CLINIC)["event"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        events = list(pool.map(request, ["clinic"] * 4))
    assert events.count("prescription_sent") == 1
    assert events.count("prescription_duplicate") == 3
    assert request("sandbox") == "prescription_sent"


def test_approval_cli_prints_a_matching_entry_and_refuses_wrong_patient(monkeypatch, capsys):
    argv = [
        "app.care",
        "approve",
        "P01",
        str(ROOT / "fixtures/ordonnance-P01.pdf"),
        "--clinic",
        str(CLINIC),
    ]
    monkeypatch.setattr(sys, "argv", argv)
    care.main()
    printed = json.loads(capsys.readouterr().out)
    expected = json.loads(CLINIC.read_text())["patients"][SENDER]
    assert printed.pop("authorization_id") != expected.pop("authorization_id")
    assert printed == expected
    argv[2] = "P02"
    with pytest.raises(SystemExit) as exc:
        care.main()
    assert exc.value.code == 2
    assert not capsys.readouterr().out


def test_reloads_allowlist_and_document_before_delivery(config):
    path, conf = config
    entry = conf["patients"][SENDER]
    digest = entry["sha256"]
    authorization_id = entry["authorization_id"]
    path.write_text(json.dumps(conf))
    assert care.authorized_sender(path, SENDER)
    assert not care.authorized_sender(path, "33100000000")
    assert care.authorized_prescription(path, SENDER, digest, authorization_id) == pdf(
        "ordonnance-P01"
    )
    assert care.authorized_prescription(path, OTHER, digest, authorization_id) is None
    entry["authorization_id"] = str(uuid4())
    path.write_text(json.dumps(conf))
    assert care.authorized_prescription(path, SENDER, digest, authorization_id) is None
    entry["authorization_id"] = authorization_id
    entry["prescription"] = conf["patients"][OTHER]["prescription"]
    path.write_text(json.dumps(conf))
    assert care.authorized_prescription(path, SENDER, digest, authorization_id) is None
    del conf["patients"][SENDER]
    path.write_text(json.dumps(conf))
    assert not care.authorized_sender(path, SENDER)
    assert care.authorized_prescription(path, SENDER, digest, authorization_id) is None
    path.write_text("{")
    assert not care.authorized_sender(path, OTHER)
    assert care.authorized_prescription(path, OTHER, digest, authorization_id) is None
