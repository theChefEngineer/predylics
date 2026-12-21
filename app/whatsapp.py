import base64
import hashlib
import hmac
from collections.abc import Iterator
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.config import Settings

AUDIO = {
    "audio/ogg": "ogg",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "audio/webm": "webm",
    "audio/wav": "wav",
}
PDF = "application/pdf"


class Message(BaseModel):
    phone: str = Field(pattern=r"^[0-9]{1,32}$")
    sender: str = Field(pattern=r"^[1-9][0-9]{6,14}$")
    id: str = Field(min_length=1, max_length=512)
    kind: str = Field(max_length=32)
    text: str = Field(default="", max_length=4096)
    media_id: str | None = Field(default=None, pattern=r"^[0-9]{1,64}$")
    checksum: str | None = Field(default=None, max_length=128)


def signed(body: bytes, signature: str, secret: str) -> bool:
    expected = "sha256=" + hmac.digest(secret.encode(), body, "sha256").hex()
    return signature.isascii() and hmac.compare_digest(expected, signature)


def messages(payload: dict[str, Any], numbers: set[str]) -> Iterator[Message]:
    if payload.get("object") != "whatsapp_business_account":
        return
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            phone = value.get("metadata", {}).get("phone_number_id")
            if change.get("field") != "messages" or phone not in numbers:
                continue
            for raw in value.get("messages", []):
                try:
                    kind = raw["type"]
                    content = raw.get(kind, {})
                    yield Message(
                        phone=phone,
                        sender=raw["from"],
                        id=raw["id"],
                        kind=kind,
                        text=content.get("body", "") if kind == "text" else "",
                        media_id=content.get("id") if kind in {"audio", "document"} else None,
                        checksum=content.get("sha256") if kind in {"audio", "document"} else None,
                    )
                except (ValidationError, KeyError, TypeError, AttributeError):
                    continue


class WhatsApp:
    def __init__(self, settings: Settings, client: httpx.Client):
        self.base = f"https://graph.facebook.com/{settings.wa_graph_version}"
        self.headers = {"Authorization": f"Bearer {settings.wa_access_token.get_secret_value()}"}
        self.client = client

    def download(self, message: Message, allowed: set[str], limit: int) -> tuple[bytes, str]:
        if not message.media_id:
            raise ValueError("Missing media")
        metadata = (
            self.client.get(
                f"{self.base}/{message.media_id}",
                params={"phone_number_id": message.phone},
                headers=self.headers,
            )
            .raise_for_status()
            .json()
        )
        url = httpx.URL(metadata["url"])
        if url.scheme != "https" or url.host != "lookaside.fbsbx.com" or url.port is not None:
            raise ValueError("Untrusted media host")
        mime = metadata["mime_type"].split(";")[0].strip().lower()
        if mime not in allowed or int(metadata["file_size"]) > limit:
            raise ValueError("Unsupported media")
        data = bytearray()
        with self.client.stream("GET", url, headers=self.headers) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes(65536):
                if len(data) + len(chunk) > limit:
                    raise ValueError("Media too large")
                data.extend(chunk)
        digest = hashlib.sha256(data)
        expected = {digest.hexdigest(), base64.b64encode(digest.digest()).decode()}
        if any(
            value and value not in expected for value in (metadata.get("sha256"), message.checksum)
        ):
            raise ValueError("Media digest mismatch")
        return bytes(data), mime

    def upload(self, phone: str, pdf: bytes) -> str:
        response = self.client.post(
            f"{self.base}/{phone}/media",
            headers=self.headers,
            data={"messaging_product": "whatsapp", "type": PDF},
            files={"file": ("ordonnance.pdf", pdf, PDF)},
        )
        return response.raise_for_status().json()["id"]

    def send(self, phone: str, recipient: str, text: str, media_id: str | None) -> str:
        content = {"messaging_product": "whatsapp", "to": recipient}
        if media_id:
            content.update(
                type="document",
                document={
                    "id": media_id,
                    "caption": text,
                    "filename": "ordonnance.pdf",
                },
            )
        else:
            content.update(type="text", text={"body": text, "preview_url": False})
        response = self.client.post(
            f"{self.base}/{phone}/messages",
            headers=self.headers,
            json=content,
        )
        return response.raise_for_status().json()["messages"][0]["id"]
