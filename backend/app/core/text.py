"""Unicode rules shared by input schemas (DESIGN §14.2)."""

import re

WHITE_SPACE = (
    "\t\n\v\f\r \u0085\u00a0\u1680"
    + "".join(chr(point) for point in range(0x2000, 0x200B))
    + "\u2028\u2029\u202f\u205f\u3000"
)
TITLE_LINE_BREAKS = "\n\r\u0085\u2028\u2029"


def trim_white_space(value: str) -> str:
    return value.strip(WHITE_SPACE)


def validate_length(value: str, minimum: int, maximum: int) -> None:
    """Python str length counts code points. Surrogates are invalid text."""
    if not minimum <= len(value) <= maximum:
        raise ValueError(f"Expected {minimum} to {maximum} Unicode code points")
    if re.search(r"[\ud800-\udfff]", value):
        raise ValueError("Invalid Unicode text")


def normalize_description_newlines(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n")
