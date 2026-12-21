from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app import care

ROOT = Path(__file__).resolve().parent.parent
DEMO_CLINIC = ROOT / "config" / "clinic.example.json"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_ignore_empty=True, hide_input_in_errors=True, extra="ignore"
    )

    mode: Literal["demo", "whatsapp"] = "demo"
    database_url: SecretStr = SecretStr("sqlite:///predylics.sqlite")
    wa_sales_phone_id: str | None = Field(default=None, pattern=r"^[0-9]{1,32}$")
    wa_test_recipient: str | None = Field(default=None, pattern=r"^[1-9][0-9]{6,14}$", repr=False)
    clinic_config: Path | None = None
    wa_access_token: SecretStr | None = None
    wa_verify_token: SecretStr | None = None
    wa_app_secret: SecretStr | None = None
    queue_key: SecretStr | None = None
    wa_graph_version: str = Field(default="v25.0", pattern=r"^v[0-9]+\.[0-9]+$")
    openai_api_key: SecretStr | None = None
    local_whisper_model: Path | None = None
    text_model: str = "gpt-4.1-mini"
    transcription_model: str = "gpt-transcribe"

    @model_validator(mode="after")
    def check_live(self):
        if self.mode == "whatsapp":
            if not all(
                [self.wa_access_token, self.wa_verify_token, self.wa_app_secret, self.queue_key]
            ):
                raise ValueError("Missing WhatsApp secrets or QUEUE_KEY")
            Fernet(self.queue_key.get_secret_value())
            if not self.wa_sales_phone_id and not self.clinic_config:
                raise ValueError("Configure WA_SALES_PHONE_ID or CLINIC_CONFIG")
            if self.clinic_config:
                clinic_id = care.phone_number_id(self.clinic_config)
                if (
                    not clinic_id.isascii()
                    or not clinic_id.isdigit()
                    or clinic_id == self.wa_sales_phone_id
                ):
                    raise ValueError(
                        "Use a separate numeric WhatsApp phone number ID for the clinic"
                    )
        return self
