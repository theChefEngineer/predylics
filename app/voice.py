import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

VOCABULARY = "En m², il me faut des plaques standard, hydrofuges grand format ou compactes."
LIMIT = BoundedSemaphore(1)
FORMATS = {
    "audio/ogg": "ogg",
    "audio/webm": "webm",
    "audio/mp4": "mov",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
}


def available(model: Path | None) -> bool:
    return bool(
        model and model.is_file() and shutil.which("whisper-cli") and shutil.which("ffmpeg")
    )


def transcribe(audio: bytes, mime: str, model: Path) -> str:
    if mime not in FORMATS or not audio or len(audio) > 8 * 1024 * 1024:
        raise ValueError("Invalid voice note")
    with LIMIT, TemporaryDirectory() as folder:
        wav = str(Path(folder) / "voice.wav")
        try:
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "pipe",
                    "-f",
                    FORMATS[mime],
                    "-i",
                    "pipe:0",
                    "-vn",
                    "-t",
                    "31",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    wav,
                ],
                input=audio,
                capture_output=True,
                check=True,
                timeout=10,
            )
            if Path(wav).stat().st_size > 30 * 32000 + 1024:
                raise ValueError("Voice note exceeds 30 seconds")
            result = subprocess.run(
                [
                    "whisper-cli",
                    "-ng",
                    "-m",
                    str(model),
                    "-l",
                    "fr",
                    "-nt",
                    "-np",
                    "--prompt",
                    VOCABULARY,
                    "-f",
                    wav,
                ],
                capture_output=True,
                check=True,
                timeout=45,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError("Voice processing failed") from error
    text = result.stdout.decode().strip()
    if not text or len(text) > 1000:
        raise ValueError("Unusable transcription")
    return text
