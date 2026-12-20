import pytest
from pydantic import ValidationError

from app.schemas.todo import TodoCreateInput, TodoPatchInput


@pytest.mark.parametrize("title", ["a", "😀" * 100, "e\u0301" * 50, "a  b", "\u200b"])
def test_title_trim_and_default_description(title: str) -> None:
    todo = TodoCreateInput(title="\u3000" + title + "\t")
    assert todo.title == title
    assert todo.description == ""


@pytest.mark.parametrize("line_break", ["\r", "\n", "\x85", "\u2028", "\u2029"])
@pytest.mark.parametrize("template", ["{}ab", "a{}b", "ab{}"])
def test_title_rejects_line_break_before_trim(line_break: str, template: str) -> None:
    with pytest.raises(ValidationError):
        TodoCreateInput(title=template.format(line_break))


@pytest.mark.parametrize("value", ["", "\u3000\t", "😀" * 101, "a\x00b", "\ud800"])
def test_invalid_title(value: str) -> None:
    with pytest.raises(ValidationError):
        TodoCreateInput(title=value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", ""),
        (" a\r\nb\rc\n ", " a\nb\nc\n "),
        ("😀" * 999 + "\r\n", "😀" * 999 + "\n"),
    ],
)
def test_description_normalizes_before_counting(value: str, expected: str) -> None:
    assert TodoCreateInput(title="a", description=value).description == expected


@pytest.mark.parametrize("value", ["😀" * 1000 + "\r\n", "a\x00b", "\udfff"])
def test_invalid_description(value: str) -> None:
    with pytest.raises(ValidationError):
        TodoCreateInput(title="a", description=value)


@pytest.mark.parametrize("field", ["title", "description"])
@pytest.mark.parametrize("value", [None, 1, [], True, b"title"])
def test_strict_strings_for_create_and_patch(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        TodoCreateInput.model_validate({"title": "ok", field: value})
    with pytest.raises(ValidationError):
        TodoPatchInput.model_validate({field: value})


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"title": "ok", "status": "incomplete"},
        {"title": "ok", "id": "ignored"},
    ],
)
def test_create_field_set(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TodoCreateInput.model_validate(payload)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"status": "other"},
        {"status": None},
        {"status": 1},
        {"status": "completed", "title": None},
        {"description": "\x00"},
        {"title": "\na"},
    ],
)
def test_patch_rejects_invalid_changes(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TodoPatchInput.model_validate(payload)


def test_patch_rejects_unknown_field_with_valid_change() -> None:
    with pytest.raises(ValidationError) as error:
        TodoPatchInput.model_validate({"title": "ok", "user_id": "1"})

    assert [(item["loc"], item["type"]) for item in error.value.errors()] == [
        (("user_id",), "extra_forbidden")
    ]


def test_patch_json_schema_matches_partial_update_rules() -> None:
    schema = TodoPatchInput.model_json_schema()
    assert schema["minProperties"] == 1
    assert schema["additionalProperties"] is False
    assert not schema.get("required")
    properties = schema["properties"]
    assert set(properties) == {"title", "description", "status"}
    for field in properties.values():
        assert field["type"] == "string"
        assert "default" not in field
    assert set(properties["status"]["enum"]) == {"incomplete", "completed"}


@pytest.mark.parametrize(
    ("payload", "changes"),
    [
        ({"title": " a "}, {"title": "a"}),
        ({"description": ""}, {"description": ""}),
        ({"status": "incomplete"}, {"status": "incomplete"}),
        (
            {"description": "a\rb", "status": "completed"},
            {"description": "a\nb", "status": "completed"},
        ),
    ],
)
def test_patch_emits_only_supplied_fields(
    payload: dict[str, str], changes: dict[str, str]
) -> None:
    assert (
        TodoPatchInput.model_validate(payload).model_dump(exclude_unset=True) == changes
    )
