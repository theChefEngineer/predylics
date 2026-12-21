import argparse
import json
import os
import re
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from pydantic import UUID4, BaseModel, Field
from pypdf import PdfReader
from sqlalchemy import Column, Connection, String, Table
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.db import metadata

MAX_PDF_BYTES = 2 * 1024 * 1024
Phone = Annotated[str, Field(pattern=r"^[1-9][0-9]{6,14}$")]
deliveries = Table("care_deliveries", metadata, Column("ticket", String(64), primary_key=True))


class Authorization(BaseModel, extra="forbid", hide_input_in_errors=True):
    patient_id: str = Field(pattern=r"^P[0-9]{2,12}$")
    authorization_id: UUID4
    prescription: Path
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Clinic(BaseModel, extra="forbid", hide_input_in_errors=True):
    phone_number_id: str = Field(pattern=r"^(demo-clinic|[0-9]{1,32})$")
    patients: dict[Phone, Authorization]


def _unique_keys(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _load(path: Path) -> Clinic:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)
        clinic = Clinic.model_validate(raw)
        entries = clinic.patients.values()
        if len({x.patient_id for x in entries}) != len(entries):
            raise ValueError
        if len({x.authorization_id for x in entries}) != len(entries):
            raise ValueError
        return clinic
    except (OSError, ValueError):
        raise ValueError("Configuration du cabinet invalide ou inaccessible.") from None


def phone_number_id(clinic: Path) -> str:
    return _load(clinic).phone_number_id


def _entry(clinic: Path, sender: str) -> Authorization | None:
    try:
        return _load(clinic).patients.get(sender)
    except ValueError:
        return None


def authorized_sender(clinic: Path, sender: str) -> bool:
    return _entry(clinic, sender) is not None


def _matches(pdf: bytes, kind: str, patient_id: str) -> bool:
    if len(pdf) > MAX_PDF_BYTES or not pdf.startswith(b"%PDF-"):
        return False
    if pdf.count(b"%%EOF") != 1 or not pdf.rstrip().endswith(b"%%EOF"):
        return False
    try:
        reader = PdfReader(BytesIO(pdf), strict=True)
        if reader.is_encrypted or len(reader.pages) != 1:
            return False
        text = reader.pages[0].extract_text()
    except Exception:
        return False
    lines = [line.strip() for line in text.splitlines()]
    titles = [line for line in lines if line.startswith(("Bilan", "Ordonnance"))]
    identities = [line for line in lines if line.startswith("Identifiant patient")]
    return (
        titles == [f"{kind} • {patient_id}"]
        and identities == [f"Identifiant patient fictif / {patient_id}"]
        and set(re.findall(r"\bP[0-9]+\b", text)) == {patient_id}
    )


def _read_prescription(path: Path, patient_id: str) -> bytes:
    with path.open("rb") as file:
        data = file.read(MAX_PDF_BYTES + 1)
    if not _matches(data, "Ordonnance fictive", patient_id):
        raise ValueError
    return data


def _verified_file(clinic: Path, entry: Authorization) -> bytes | None:
    try:
        data = _read_prescription(clinic.parent / entry.prescription, entry.patient_id)
    except (ValueError, OSError):
        return None
    return data if sha256(data).hexdigest() == entry.sha256 else None


def authorized_prescription(
    clinic: Path, sender: str, digest: str, authorization_id: str
) -> bytes | None:
    entry = _entry(clinic, sender)
    if entry is None or entry.sha256 != digest or str(entry.authorization_id) != authorization_id:
        return None
    return _verified_file(clinic, entry)


def _decline(event: str) -> dict:
    return {
        "text": (
            "Demande déjà prise en compte. Aucun nouvel envoi."
            if event == "prescription_duplicate"
            else "Envoi automatique impossible. Veuillez contacter le cabinet."
        ),
        "event": event,
        "document": None,
        "filename": None,
    }


def handle(conn: Connection, scope: str, sender: str, pdf: bytes, clinic: Path) -> dict:
    entry = _entry(clinic, sender)
    if not entry or not _matches(pdf, "Bilan fictif", entry.patient_id):
        return _decline("document_rejected")
    data = _verified_file(clinic, entry)
    if data is None:
        return _decline("authorization_unavailable")

    ticket = sha256(f"{scope}:{entry.authorization_id}".encode()).hexdigest()
    insert = pg_insert if conn.dialect.name == "postgresql" else sqlite_insert
    claim = insert(deliveries).values(ticket=ticket).on_conflict_do_nothing()
    if conn.scalar(claim.returning(deliveries.c.ticket)) is None:
        return _decline("prescription_duplicate")
    return {
        "text": "Voici l’ordonnance autorisée par le cabinet.",
        "event": "prescription_sent",
        "document": data,
        "filename": "ordonnance.pdf",
        "authorization_id": str(entry.authorization_id),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Préparer une autorisation à usage unique.")
    parser.add_argument("command", choices=["approve"])
    parser.add_argument("patient_id")
    parser.add_argument("prescription", type=Path)
    parser.add_argument("--clinic", type=Path, default=Path("config/clinic.json"))
    args = parser.parse_args()
    try:
        data = _read_prescription(args.prescription, args.patient_id)
        entry = Authorization(
            patient_id=args.patient_id,
            authorization_id=uuid4(),
            prescription=Path(os.path.relpath(args.prescription, args.clinic.parent)),
            sha256=sha256(data).hexdigest(),
        )
    except (OSError, ValueError):
        parser.error("Ordonnance illisible, invalide ou incompatible avec ce patient.")
    print(entry.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
