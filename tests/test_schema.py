"""Type hints and docstrings → JSON Schema"""

import enum
import datetime
import dataclasses

from typing import Any, Literal, Optional, Annotated, TypedDict, NotRequired

import pytest

from molu.schema import type_schema, input_schema, output_schema, parse_docstring


class Color(enum.Enum):
    RED = "red"
    BLUE = "blue"


class Point(TypedDict):
    x: int
    label: NotRequired[str]


@dataclasses.dataclass
class Box:
    width: float
    tags: list[str] = dataclasses.field(default_factory=list)


@pytest.mark.parametrize(
    ("tp", "expected"),
    [
        (str, {"type": "string"}),
        (int, {"type": "integer"}),
        (float, {"type": "number"}),
        (bool, {"type": "boolean"}),
        (None, {"type": "null"}),
        (Any, {}),
        (datetime.date, {"type": "string", "format": "date"}),
        (list[int], {"type": "array", "items": {"type": "integer"}}),
        (set[str], {"type": "array", "uniqueItems": True, "items": {"type": "string"}}),
        (tuple[str, ...], {"type": "array", "items": {"type": "string"}}),
        (
            tuple[str, int],
            {
                "type": "array",
                "prefixItems": [{"type": "string"}, {"type": "integer"}],
                "minItems": 2,
                "maxItems": 2,
            },
        ),
        (
            dict[str, float],
            {"type": "object", "additionalProperties": {"type": "number"}},
        ),
        (Literal["a", "b"], {"enum": ["a", "b"], "type": "string"}),
        (Literal[1, "a"], {"enum": [1, "a"]}),
        (Color, {"enum": ["red", "blue"], "type": "string"}),
        (int | None, {"anyOf": [{"type": "integer"}, {"type": "null"}]}),
        (Optional[str], {"anyOf": [{"type": "string"}, {"type": "null"}]}),  # noqa: UP045
        (
            Annotated[int, "Count", {"minimum": 0}],
            {"type": "integer", "description": "Count", "minimum": 0},
        ),
        (
            Point,
            {
                "type": "object",
                "properties": {"x": {"type": "integer"}, "label": {"type": "string"}},
                "required": ["x"],
            },
        ),
        (
            Box,
            {
                "type": "object",
                "properties": {
                    "width": {"type": "number"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["width"],
            },
        ),
    ],
)
def test_type_schema(tp, expected):
    assert type_schema(tp) == expected


def test_unsupported_type_raises():
    class Opaque:
        pass

    with pytest.raises(TypeError, match="cannot build"):
        type_schema(Opaque)


def test_parse_docstring():
    doc = """Fetch a page.

    Longer explanation
    over two lines.

    Args:
        url (str): The URL to fetch
        timeout: Seconds to wait,
            including redirects

    Returns:
        The body.
    """
    summary, params = parse_docstring(doc)

    assert summary == "Fetch a page.\n\nLonger explanation\nover two lines."
    assert params == {
        "url": "The URL to fetch",
        "timeout": "Seconds to wait, including redirects",
    }


def test_parse_docstring_empty():
    assert parse_docstring(None) == ("", {})


def test_input_schema_skips_unserializable_defaults():
    sentinel = object()

    def fn(a: str, b: Color = Color.RED, c: Any = sentinel) -> str:
        return a

    schema = input_schema(fn)
    assert schema["required"] == ["a"]
    assert schema["properties"]["b"]["default"] == "red"
    assert "default" not in schema["properties"]["c"]


def test_input_schema_rejects_var_args():
    def fn(*args: str) -> str:
        return ""

    with pytest.raises(TypeError, match="not supported"):
        input_schema(fn)


@pytest.mark.parametrize("ret", [str, None, Any])
def test_output_schema_none_for_text_returns(ret):
    def fn() -> ret:  # type: ignore[valid-type]
        return None

    assert output_schema(fn) == (None, False)


def test_output_schema_absent_annotation():
    def fn():  # noqa: ANN202
        return None

    assert output_schema(fn) == (None, False)
