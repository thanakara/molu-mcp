"""Type hints and docstrings → JSON Schema"""

import enum
import uuid
import datetime
import dataclasses

from typing import Any, Literal, Optional, Annotated, TypedDict, NotRequired
from pathlib import Path
from collections.abc import Set as AbstractSet
from collections.abc import Mapping, Iterable, Sequence

import pytest

from molu.schema import (
    ArgumentError,
    type_schema,
    input_schema,
    output_schema,
    json_converters,
    parse_docstring,
    convert_arguments,
)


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


### Arguments
ID = "12345678-1234-5678-1234-567812345678"
DAY = datetime.date(2026, 12, 24)


class Level(enum.IntEnum):
    LOW = 1


@dataclasses.dataclass
class Trip:
    days: list[datetime.date]
    box: Box | None = None

    def __post_init__(self):
        if not self.days:
            raise KeyError("no days")


def convert(tp, value):
    def fn(x):
        pass

    fn.__annotations__["x"] = tp
    type_schema(tp)  # what can be described can be converted
    return convert_arguments(json_converters(fn), {"x": value})["x"]


@pytest.mark.parametrize(
    ("tp", "value", "expected"),
    [
        (Any, {"a": [1]}, {"a": [1]}),
        (str, "5", "5"),
        (int, 5, 5),
        (int, 5.0, 5),
        (float, 1.5, 1.5),
        (float, 5, 5.0),
        (bool, False, False),
        (None, None, None),
        (bytes, "aGk=", b"hi"),
        (datetime.date, "2026-12-24", DAY),
        (datetime.time, "09:30", datetime.time(9, 30)),
        (
            datetime.datetime,
            "2026-12-24T09:30:00Z",
            datetime.datetime(2026, 12, 24, 9, 30, tzinfo=datetime.UTC),
        ),
        (uuid.UUID, ID, uuid.UUID(ID)),
        (Path, "a/b", Path("a/b")),
        (Color, "red", Color.RED),
        (Level, 1, Level.LOW),
        (Literal["a", 1, None], 1, 1),
        (Literal["a", 1, None], None, None),
        (Literal[1, True], True, True),
        (list, [1, "a"], [1, "a"]),
        (tuple, [1, "a"], (1, "a")),
        (set, [1, 1], {1}),
        (frozenset, [1], frozenset({1})),
        (dict, {"a": 1}, {"a": 1}),
        (list[datetime.date], ["2026-12-24"], [DAY]),
        (Sequence[float], [1], [1.0]),
        (Iterable[int], [1.0], [1]),
        (set[Color], ["red", "red"], {Color.RED}),
        (frozenset[int], [1], frozenset({1})),
        (AbstractSet[int], [1], {1}),
        (tuple[int, ...], [1, 2], (1, 2)),
        (tuple[int, datetime.date], [1, "2026-12-24"], (1, DAY)),
        (dict[str, Path], {"a": "b"}, {"a": Path("b")}),
        (Mapping[int, Color], {"5": "red"}, {5: Color.RED}),
        (datetime.date | None, None, None),
        (datetime.date | None, "2026-12-24", DAY),
        (Optional[int], 5, 5),  # noqa: UP045
        (Annotated[datetime.date, "When"], "2026-12-24", DAY),
        (datetime.date | str, "2026-12-24", DAY),
        (datetime.date | str, "soon", "soon"),
        (str | datetime.date, "2026-12-24", "2026-12-24"),
        (int | list[int], [1], [1]),
        (Point, {"x": 1.0}, {"x": 1}),
        (Point, {"x": 1, "label": "a"}, {"x": 1, "label": "a"}),
        (Box, {"width": 2}, Box(2.0)),
        (list[Box], [{"width": 2, "tags": ["a"]}], [Box(2.0, ["a"])]),
        (
            Trip,
            {"days": ["2026-12-24"], "box": {"width": 1}},
            Trip([DAY], Box(1.0)),
        ),
    ],
)
def test_json_is_converted(tp, value, expected):
    converted = convert(tp, value)
    assert converted == expected
    assert type(converted) is type(expected)


@pytest.mark.parametrize(
    ("tp", "value", "message"),
    [
        (str, 5, "x: must be a string, not integer"),
        (int, "5", "x: must be an integer, not string"),
        (int, 5.5, "x: must be an integer, not number"),
        (int, True, "x: must be an integer, not boolean"),
        (int, None, "x: must be an integer, not null"),
        (float, "5", "x: must be a number, not string"),
        (float, True, "x: must be a number, not boolean"),
        (float, float("nan"), "x: must be a finite number"),
        (float, 10**400, "x: must be a finite number"),
        (bool, "false", "x: must be a boolean, not string"),
        (bool, 0, "x: must be a boolean, not integer"),
        (None, 0, "x: must be null, not integer"),
        (bytes, "?", "x: "),
        (datetime.date, "soon", "x: Invalid isoformat string: 'soon'"),
        (datetime.date, 5, "x: must be a string, not integer"),
        (uuid.UUID, "5", "x: badly formed"),
        (Path, ["a"], "x: must be a string, not array"),
        (Color, "RED", "x: must be one of 'red', 'blue'"),
        (Level, True, "x: must be one of 1"),
        (Literal["a", 1], "1", "x: must be one of 'a', 1"),
        (list, "abc", "x: must be an array, not string"),
        (list[int], {"a": 1}, "x: must be an array, not object"),
        (list[int], [1, "a"], "x[1]: must be an integer, not string"),
        (set[Any], [[1]], "x: has items that can't be in a set"),
        (tuple[int, str], [1], "x: must have 2 items, not 1"),
        (tuple[int, str], [1, 2], "x[1]: must be a string, not integer"),
        (dict[str, int], {"a": "b"}, "x['a']: must be an integer, not string"),
        (dict[int, int], {"a": 1}, "x['a']: invalid literal"),
        (dict, [], "x: must be an object, not array"),
        (int | None, "a", "x: must be an integer, not string"),
        (int | bool, "a", "x: must be int | bool"),
        (Point, [], "x: must be an object, not array"),
        (Point, {}, "x: is missing x"),
        (Point, {"x": 1, "y": 2}, "x: has no field y"),
        (Box, {"width": "a"}, "x.width: must be a number, not string"),
        (Trip, {"days": ["2026-12-24", "soon"]}, "x.days[1]: Invalid isoformat"),
        (list[Trip], [{"days": [], "box": None}], "x[0]: KeyError: 'no days'"),
        (Trip, {"days": [], "box": {"width": []}}, "x.box.width: must be a number"),
    ],
)
def test_json_that_does_not_fit_is_named(tp, value, message):
    with pytest.raises(ArgumentError) as raised:
        convert(tp, value)
    assert str(raised.value).startswith(message)
