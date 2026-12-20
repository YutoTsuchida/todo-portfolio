import re

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from app.core.text import trim_white_space, validate_length


class CredentialsInput(BaseModel):
    """REQ-D-001: shared by registration and login."""

    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    username: str
    password: SecretStr = Field(exclude=True, repr=False)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value: str) -> str:
        value = trim_white_space(value)
        validate_length(value, 3, 30)
        if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
            raise ValueError("Expected ASCII letters, digits, underscore or hyphen")
        return value.lower()

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: SecretStr) -> SecretStr:
        validate_length(value.get_secret_value(), 12, 128)
        return value
