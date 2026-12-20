import pytest
from pydantic import ValidationError

from app.schemas.auth import CredentialsInput


@pytest.mark.parametrize("name", ["AbC", "A" * 30, "A_1-b"])
def test_username_is_canonical(name: str) -> None:
    credentials = CredentialsInput.model_validate(
        {"username": f"\u3000{name}\n", "password": "x" * 12}
    )
    assert credentials.username == name.lower()


@pytest.mark.parametrize(
    "name", ["ab", "a" * 31, "a b", "abK", "全角a", "a.b", "\u200babc", "ab\ud800"]
)
def test_username_rejects_invalid_text(name: str) -> None:
    with pytest.raises(ValidationError):
        CredentialsInput.model_validate({"username": name, "password": "x" * 12})


@pytest.mark.parametrize(
    "password", [" " * 12, "😀" * 128, "  Ée\u0301Ab\r\n😀  ", "x" * 12]
)
def test_password_preserved_and_hidden(password: str) -> None:
    credentials = CredentialsInput.model_validate(
        {"username": "abc", "password": password}
    )
    assert credentials.password.get_secret_value() == password
    assert password not in repr(credentials)
    assert credentials.model_dump() == {"username": "abc"}


@pytest.mark.parametrize("password", ["x" * 11, "😀" * 129, "x" * 11 + "\udfff"])
def test_password_rejects_invalid_text(password: str) -> None:
    with pytest.raises(ValidationError) as error:
        CredentialsInput.model_validate({"username": "abc", "password": password})
    assert password not in str(error.value)


@pytest.mark.parametrize("field", ["username", "password"])
@pytest.mark.parametrize("bad", [None, 123, [], True, b"abcdefghijkl"])
def test_credentials_require_strings(field: str, bad: object) -> None:
    payload: dict[str, object] = {"username": "abc", "password": "x" * 12}
    payload[field] = bad
    with pytest.raises(ValidationError):
        CredentialsInput.model_validate(payload)


@pytest.mark.parametrize(
    "payload",
    [
        {"username": "abc"},
        {"password": "x" * 12},
        {"username": "abc", "password": "x" * 12, "admin": True},
    ],
)
def test_credentials_field_set(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        CredentialsInput.model_validate(payload)
