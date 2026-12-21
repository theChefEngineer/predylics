from pathlib import Path
from subprocess import CompletedProcess

import httpx
import pytest
from fastapi.testclient import TestClient

from app import setup, voice
from app.config import Settings
from app.intelligence import Intelligence
from app.main import create_app


def test_setup_preserves_existing_keys(tmp_path):
    assert setup.initialize(tmp_path)
    path = tmp_path / ".env"
    previous = path.read_bytes()
    assert b"QUEUE_KEY=\n" not in previous
    assert path.stat().st_mode & 0o077 == 0
    assert not setup.initialize(tmp_path)
    assert path.read_bytes() == previous


def test_demo_dictation_is_optional_and_local(monkeypatch, tmp_path):
    config = Settings(
        _env_file=None,
        mode="demo",
        database_url=f"sqlite:///{tmp_path}/voice.db",
        local_whisper_model=tmp_path / "model.bin",
    )
    with TestClient(create_app(config)) as browser:
        assert browser.post("/demo/transcribe", content=b"").status_code == 404

    def fake_run(command, **kwargs):
        if command[0] == "ffmpeg":
            assert "pipe:0" in command
            Path(command[-1]).write_bytes(b"wav")
        assert kwargs["timeout"] > 0
        return CompletedProcess(command, 0, stdout=b"5 plaques HYD")

    monkeypatch.setattr(voice, "available", lambda model: True)
    monkeypatch.setattr(voice.subprocess, "run", fake_run)
    with TestClient(create_app(config)) as browser:
        route = "/demo/transcribe"
        assert browser.post(route, content=b"???").status_code == 415
        headers = {"Content-Type": "audio/webm;codecs=opus"}
        assert browser.post(route, headers=headers, content=b"").status_code == 422
        result = browser.post(route, headers=headers, content=b"clip")
        assert result.json() == {"text": "5 plaques HYD"}
    with httpx.Client() as client:
        local = Intelligence(config, client)
        assert local.supports_voice
        assert local.transcribe(b"clip", "audio/ogg", "ogg") == "5 plaques HYD"


def test_decode_error_is_generic(monkeypatch, tmp_path):
    def missing_decoder(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(voice.subprocess, "run", missing_decoder)
    with pytest.raises(ValueError, match="Voice processing failed"):
        voice.transcribe(b"invalid", "audio/ogg", tmp_path / "model")
