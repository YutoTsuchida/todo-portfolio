from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    field_validator,
    model_validator,
)
from pydantic.json_schema import JsonSchemaValue, SkipJsonSchema

from app.core.text import (
    TITLE_LINE_BREAKS,
    normalize_description_newlines,
    trim_white_space,
    validate_length,
)


def validate_title(value: str) -> str:
    if "\x00" in value or any(char in value for char in TITLE_LINE_BREAKS):
        raise ValueError("Title contains a null or line break")
    value = trim_white_space(value)
    validate_length(value, 1, 100)
    return value


def validate_description(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Description contains a null")
    value = normalize_description_newlines(value)
    validate_length(value, 0, 1000)
    return value


Title = Annotated[str, AfterValidator(validate_title)]
Description = Annotated[str, AfterValidator(validate_description)]
Status = Literal["incomplete", "completed"]


class TodoCreateInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    title: Title
    description: Description = ""


def _patch_json_schema(schema: JsonSchemaValue) -> None:
    schema["minProperties"] = 1
    # None marks omitted fields internally, but clients cannot send null.
    for field in schema["properties"].values():
        if field.get("default") is None:
            field.pop("default", None)


class TodoPatchInput(BaseModel):
    """Use model_dump(exclude_unset=True) to obtain only requested changes."""

    model_config = ConfigDict(
        strict=True, extra="forbid", json_schema_extra=_patch_json_schema
    )

    title: Title | SkipJsonSchema[None] = None
    description: Description | SkipJsonSchema[None] = None
    status: Status | SkipJsonSchema[None] = None

    @field_validator("title", "description", "status", mode="before")
    @classmethod
    def reject_explicit_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("A supplied field cannot be null")
        return value

    @model_validator(mode="after")
    def require_changes(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Supply at least one field to update")
        return self
