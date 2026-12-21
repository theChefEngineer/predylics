import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet

from app import voice
from app.config import ROOT


def initialize(folder: Path) -> bool:
    target = folder / ".env"
    template = (ROOT / ".env.example").read_text()
    model = Path.home() / ".cache/whisper/ggml-small.bin"
    values = {
        "QUEUE_KEY": Fernet.generate_key().decode(),
        "WA_VERIFY_TOKEN": secrets.token_urlsafe(32),
        "LOCAL_WHISPER_MODEL": str(model) if voice.available(model) else "",
    }
    for key, value in values.items():
        template = template.replace(f"{key}=\n", f"{key}={value}\n")
    try:
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w") as file:
        file.write(template)
    return True


if __name__ == "__main__":
    print(
        "Fichier .env créé."
        if initialize(ROOT)
        else "Le fichier .env existe déjà. Aucun changement."
    )
