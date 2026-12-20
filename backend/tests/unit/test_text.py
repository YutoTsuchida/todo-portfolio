import pytest

from app.core.text import trim_white_space, validate_length


@pytest.mark.parametrize(
    "point",
    [
        *range(9, 14),
        32,
        0x85,
        0xA0,
        0x1680,
        *range(0x2000, 0x200B),
        0x2028,
        0x2029,
        0x202F,
        0x205F,
        0x3000,
    ],
)
def test_fixed_white_space(point: int) -> None:
    space = chr(point)
    assert trim_white_space(f"{space}a{space}b{space}") == f"a{space}b"


@pytest.mark.parametrize("char", ["\x1c", "\u200b", "\ufeff"])
def test_non_members_are_preserved(char: str) -> None:
    assert trim_white_space(char + "a" + char) == char + "a" + char


@pytest.mark.parametrize("value", ["\ud800", "\udfff"])
def test_surrogates_are_invalid(value: str) -> None:
    with pytest.raises(ValueError):
        validate_length(value, 1, 1)


def test_length_counts_code_points() -> None:
    validate_length("😀e\u0301👩‍💻", 6, 6)
