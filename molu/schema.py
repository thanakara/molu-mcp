"""Build JSON Schemas (2020-12) from Python type hints and Google-style docstrings,
and convert the arguments clients send to those types.

Supported annotations: str, int, float, bool, None, bytes, datetime/date/time,
UUID, Path, list/tuple/set/frozenset, dict, Literal, Enum, unions (`X | Y`,
Optional), TypedDict, dataclasses, and `Annotated[T, ...]` where a `str` adds a
description and a `dict` is merged into the schema (e.g. `{"minimum": 0}`)."""

import re
import enum
import json
import math
import uuid
import types
import base64
import typing
import inspect
import pathlib
import datetime
import dataclasses
import collections.abc

from typing import (
    Any,
    Union,
    Literal,
    Required,
    Annotated,
    NotRequired,
    get_args,
    get_origin,
    is_typeddict,
    get_type_hints,
)
from collections.abc import Mapping, Callable

type JsonSchema = dict[str, Any]
type Converter = Callable[[Any], Any]  # raises ValueError if the value doesn't fit

_EMPTY = inspect.Parameter.empty

_SIMPLE: dict[Any, JsonSchema] = {
    str: {"type": "string"},
    int: {"type": "integer"},
    float: {"type": "number"},
    bool: {"type": "boolean"},
    type(None): {"type": "null"},
    bytes: {"type": "string", "contentEncoding": "base64"},
    datetime.datetime: {"type": "string", "format": "date-time"},
    datetime.date: {"type": "string", "format": "date"},
    datetime.time: {"type": "string", "format": "time"},
    uuid.UUID: {"type": "string", "format": "uuid"},
    pathlib.Path: {"type": "string"},
    list: {"type": "array"},
    tuple: {"type": "array"},
    set: {"type": "array", "uniqueItems": True},
    frozenset: {"type": "array", "uniqueItems": True},
    dict: {"type": "object"},
}

# TypedDict key qualifiers; ReadOnly exists from Python 3.13
_QUALIFIERS = {Required, NotRequired, getattr(typing, "ReadOnly", Required)}
_ARRAYS = {list, collections.abc.Sequence, collections.abc.Iterable}
_SETS = {set, frozenset, collections.abc.Set}
_MAPPINGS = {dict, collections.abc.Mapping}


def _json_type(value: Any) -> str | None:
    match value:
        case bool():
            return "boolean"
        case int():
            return "integer"
        case float():
            return "number"
        case str():
            return "string"
        case None:
            return "null"
    return None


def _enum_schema(values: list[Any]) -> JsonSchema:
    schema: JsonSchema = {"enum": values}
    kinds = {_json_type(v) for v in values}
    if len(kinds) == 1 and None not in kinds:
        schema["type"] = kinds.pop()
    return schema


def _object_schema(hints: Mapping[str, Any], required: list[str]) -> JsonSchema:
    return {
        "type": "object",
        "properties": {name: type_schema(tp) for name, tp in hints.items()},
        "required": required,
    }


def _unsupported(tp: Any) -> TypeError:
    return TypeError(f"cannot build a JSON Schema for type {tp!r}")


def _class_schema(tp: Any) -> JsonSchema:
    """Plain (non-generic) types: builtins, Enum, TypedDict, dataclasses."""

    if tp in _SIMPLE:
        return dict(_SIMPLE[tp])
    if inspect.isclass(tp) and issubclass(tp, enum.Enum):
        return _enum_schema([member.value for member in tp])
    if is_typeddict(tp):
        hints = get_type_hints(tp, include_extras=True)
        return _object_schema(hints, [k for k in hints if k in tp.__required_keys__])
    if dataclasses.is_dataclass(tp) and isinstance(tp, type):
        hints = get_type_hints(tp, include_extras=True)
        fields = dataclasses.fields(tp)
        required = [
            f.name
            for f in fields
            if f.default is dataclasses.MISSING
            and f.default_factory is dataclasses.MISSING
        ]
        return _object_schema({f.name: hints[f.name] for f in fields}, required)
    raise _unsupported(tp)


def _annotated_schema(args: tuple[Any, ...]) -> JsonSchema:
    """Annotated[T, ...]: a str adds a description, a mapping is merged in."""

    schema = type_schema(args[0])
    for meta in args[1:]:
        if isinstance(meta, str):
            schema["description"] = meta
        elif isinstance(meta, Mapping):
            schema.update(meta)
    return schema


def _tuple_schema(args: tuple[Any, ...]) -> JsonSchema:
    if len(args) == 2 and args[1] is Ellipsis:  # noqa: PLR2004 — tuple[T, ...]
        return {"type": "array", "items": type_schema(args[0])}
    return {
        "type": "array",
        "prefixItems": [type_schema(arg) for arg in args],
        "minItems": len(args),
        "maxItems": len(args),
    }


def _container_schema(tp: Any, origin: Any, args: tuple[Any, ...]) -> JsonSchema:
    """Parameterised collections: list[T], set[T], tuple[...], dict[K, V]."""

    if origin is tuple:
        return _tuple_schema(args)
    if origin in _ARRAYS or origin in _SETS:
        schema: JsonSchema = {"type": "array"}
        if origin in _SETS:
            schema["uniqueItems"] = True
        if args:
            schema["items"] = type_schema(args[0])
        return schema
    if origin in _MAPPINGS:
        schema = {"type": "object"}
        if args:
            schema["additionalProperties"] = type_schema(args[1])
        return schema
    raise _unsupported(tp)


def type_schema(tp: Any) -> JsonSchema:
    """JSON Schema for a single type annotation. Raises TypeError if unsupported."""

    if tp is Any or tp is _EMPTY:
        return {}
    if tp is None:
        tp = type(None)

    origin, args = get_origin(tp), get_args(tp)

    if origin is None:
        return _class_schema(tp)
    if origin is Annotated or origin in _QUALIFIERS:  # NotRequired[T] has no metadata
        return _annotated_schema(args)
    if origin is Literal:
        return _enum_schema(list(args))
    if origin is Union or origin is types.UnionType:
        return {"anyOf": [type_schema(arg) for arg in args]}
    return _container_schema(tp, origin, args)


### Docstrings
_SECTION = re.compile(r"^(\w+(?: \w+)?):\s*$")
_ARG_SECTIONS = {"Args", "Arguments", "Parameters", "Params"}
_PARAM = re.compile(r"^\*{0,2}(\w+)\s*(?:\([^)]*\))?\s*:\s*(.*)$")


def parse_docstring(doc: str | None) -> tuple[str, dict[str, str]]:
    """Split a Google-style docstring into (description, {param: description}).

    The description is everything before the first section header
    (`Args:`, `Returns:`, `Raises:`, ...)."""

    if not doc:
        return "", {}

    summary: list[str] = []
    params: dict[str, str] = {}
    section: str | None = None
    param_indent: int | None = None
    current: str | None = None

    for line in inspect.cleandoc(doc).splitlines():
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())

        if indent == 0 and (header := _SECTION.match(stripped)):
            section, param_indent, current = header.group(1), None, None
            continue
        if section is None:
            summary.append(line)
            continue
        if section not in _ARG_SECTIONS or not stripped:
            continue

        if param_indent is None:
            param_indent = indent
        if indent == param_indent and (match := _PARAM.match(stripped)):
            current = match.group(1)
            params[current] = match.group(2).strip()
        elif current is not None and indent > param_indent:
            params[current] = f"{params[current]} {stripped}".strip()

    return "\n".join(summary).strip(), params


### Functions
def _json_default(value: Any) -> tuple[bool, Any]:
    if isinstance(value, enum.Enum):
        value = value.value
    try:
        json.dumps(value)
    except (TypeError, ValueError):
        return False, None
    return True, value


def parameters(fn: Callable[..., Any]) -> list[tuple[str, JsonSchema, bool]]:
    """(name, schema, required) for each parameter of `fn`.

    Annotated descriptions win over docstring `Args:` descriptions."""

    hints = get_type_hints(fn, include_extras=True)
    _, docs = parse_docstring(inspect.getdoc(fn))
    params = []

    for name, param in inspect.signature(fn).parameters.items():
        if param.kind not in (param.POSITIONAL_OR_KEYWORD, param.KEYWORD_ONLY):
            raise TypeError(
                f"{fn.__name__}(): parameter {name!r} must be a regular or "
                "keyword-only parameter; *args, **kwargs and positional-only "
                "parameters are not supported"
            )

        schema = type_schema(hints.get(name, Any))
        if name in docs and docs[name]:
            schema.setdefault("description", docs[name])

        required = param.default is _EMPTY
        if not required:
            ok, default = _json_default(param.default)
            if ok:
                schema["default"] = default
        params.append((name, schema, required))

    return params


def input_schema(fn: Callable[..., Any]) -> JsonSchema:
    """The `inputSchema` object for a tool function."""

    props, required = {}, []
    for name, schema, is_required in parameters(fn):
        props[name] = schema
        if is_required:
            required.append(name)
    return {"type": "object", "properties": props, "required": required}


def _mentions_path(tp: Any) -> bool:
    if tp is pathlib.Path:
        return True
    parts = get_args(tp)
    if isinstance(tp, type) and (dataclasses.is_dataclass(tp) or is_typeddict(tp)):
        parts = tuple(get_type_hints(tp, include_extras=True).values())
    return any(_mentions_path(part) for part in parts)


def path_parameters(fn: Callable[..., Any]) -> tuple[frozenset[str], frozenset[str]]:
    """The parameters of `fn` that are paths, and those that only contain paths.

    `Path` and `Path | None` are paths; `list[Path]` contains them, and so does a
    dataclass or TypedDict with a `Path` field."""

    paths, containers = set(), set()
    hints = get_type_hints(fn, include_extras=True)
    for name in inspect.signature(fn).parameters:
        tp = _unwrap_optional(hints.get(name, Any))
        if tp is pathlib.Path:
            paths.add(name)
        elif _mentions_path(tp):
            containers.add(name)
    return frozenset(paths), frozenset(containers)


def return_annotation(fn: Callable[..., Any]) -> Any:
    return get_type_hints(fn, include_extras=True).get("return", _EMPTY)


def _unwrap(tp: Any) -> Any:
    """Strip Annotated[...] to get at the underlying type."""

    while get_origin(tp) is Annotated:
        tp = get_args(tp)[0]
    return tp


def _unwrap_optional(tp: Any) -> Any:
    """The same, and `T | None` becomes T. Other unions stay as they are."""

    tp = _unwrap(tp)
    if get_origin(tp) in (Union, types.UnionType):
        members = [_unwrap(arg) for arg in get_args(tp)]
        members = [arg for arg in members if arg is not type(None)]
        if len(members) == 1:
            return members[0]
    return tp


def output_schema(fn: Callable[..., Any]) -> tuple[JsonSchema | None, bool]:
    """(outputSchema, wrapped) for a tool function.

    Functions returning `str`, `None`, `Any` or nothing annotated produce plain
    text and get no output schema. Anything else is structured output. MCP
    clients before 2026-07-28 require structured output to be a JSON object, so
    non-object results are wrapped as `{"result": value}` and `wrapped` is True."""

    ret = return_annotation(fn)
    if _unwrap(ret) in (_EMPTY, Any, str, None, type(None)):
        return None, False

    schema = type_schema(ret)
    if schema.get("type") == "object":
        return schema, False
    return {
        "type": "object",
        "properties": {"result": schema},
        "required": ["result"],
    }, True


### Arguments
class ArgumentError(ValueError):
    """An argument that doesn't fit its type. The message says which, and where in it:
    `trip.days[2]: ...`."""

    def __init__(self, where: str, reason: str) -> None:
        super().__init__(f"{where}: {reason}")
        self.where = where
        self.reason = reason


def _convert_at(where: str, converter: Converter, value: Any) -> Any:
    try:
        return converter(value)
    except ArgumentError as e:
        raise ArgumentError(where + e.where, e.reason) from None
    except ValueError as e:
        raise ArgumentError(where, str(e)) from None


def convert_arguments(
    converters: Mapping[str, Converter], values: Mapping[str, Any]
) -> dict[str, Any]:
    """Convert each value. Raises ArgumentError for the first one that doesn't fit."""

    return {k: _convert_at(k, converters[k], value) for k, value in values.items()}


### Arguments: from a string, for URI templates and prompts
def _wrong_type(expected: str, value: Any) -> ValueError:
    other = "object" if isinstance(value, Mapping) else "array"
    return ValueError(f"must be {expected}, not {_json_type(value) or other}")


def _string(value: Any) -> str:
    if not isinstance(value, str):
        raise _wrong_type("a string", value)
    return value


def _parsed(parse: Callable[[str], Any]) -> Converter:
    return lambda value: parse(_string(value))


def _finite_float(value: str | int | float) -> float:
    try:
        number = float(value)
    except OverflowError:  # an int with hundreds of digits
        number = math.inf
    if not math.isfinite(number):  # JSON has no nan or inf
        raise ValueError("must be a finite number")
    return number


def _one_of(choices: Mapping[str, Any]) -> Converter:
    def convert(value: str) -> Any:
        if value not in choices:
            raise ValueError(f"must be one of {', '.join(choices)}")
        return choices[value]

    return convert


_PARSED: dict[Any, Converter] = {
    str: _string,
    datetime.datetime: _parsed(datetime.datetime.fromisoformat),
    datetime.date: _parsed(datetime.date.fromisoformat),
    datetime.time: _parsed(datetime.time.fromisoformat),
    uuid.UUID: _parsed(uuid.UUID),
}
_FROM_STRING: dict[Any, Converter] = _PARSED | {
    _EMPTY: _string,
    Any: _string,
    int: _parsed(int),
    float: _parsed(_finite_float),
    bool: _parsed(_one_of({"true": True, "false": False})),  # bool("false") is True
}


def _string_converter(tp: Any) -> Converter | None:
    tp = _unwrap_optional(tp)
    if get_origin(tp) is Literal:
        return _parsed(_one_of({str(value): value for value in get_args(tp)}))
    if inspect.isclass(tp) and issubclass(tp, enum.Enum):
        return _parsed(_one_of({str(member.value): member for member in tp}))
    return _FROM_STRING.get(tp)


def string_converters(fn: Callable[..., Any]) -> dict[str, Converter]:
    """How to turn a string into the type of each parameter of `fn`. Raises TypeError
    for a type that can't be made from one."""

    hints = get_type_hints(fn, include_extras=True)
    converters = {}
    for name in inspect.signature(fn).parameters:
        converter = _string_converter(hints.get(name, Any))
        if converter is None:
            raise TypeError(
                f"{fn.__name__}(): parameter {name!r} arrives as text, which can't be "
                f"turned into {inspect.formatannotation(hints[name])}; use str, int, "
                "float, bool, datetime, date, time, UUID, Literal or an Enum"
            )
        converters[name] = converter
    return converters


### Arguments: from JSON, for tools. Covers the types that `type_schema` does
def _anything(value: Any) -> Any:
    return value


def _null(value: Any) -> None:
    if value is not None:
        raise _wrong_type("null", value)


def _boolean(value: Any) -> bool:
    if not isinstance(value, bool):
        raise _wrong_type("a boolean", value)
    return value


def _integer(value: Any) -> int:
    if isinstance(value, float) and value.is_integer():  # JSON Schema: 5.0 is one too
        return int(value)
    if not isinstance(value, int) or isinstance(value, bool):
        raise _wrong_type("an integer", value)
    return value


def _number(value: Any) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise _wrong_type("a number", value)
    return _finite_float(value)


def _array(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise _wrong_type("an array", value)
    return value


def _collection(kind: Callable[[list[Any]], Any], item: Converter) -> Converter:
    def convert(value: Any) -> Any:
        items = [_convert_at(f"[{i}]", item, v) for i, v in enumerate(_array(value))]
        try:
            return kind(items)
        except TypeError:  # a set of lists or dicts
            raise ValueError("has items that can't be in a set") from None

    return convert


def _fixed_tuple(items: list[Converter]) -> Converter:
    def convert(value: Any) -> tuple[Any, ...]:
        if len(_array(value)) != len(items):
            raise ValueError(f"must have {len(items)} items, not {len(value)}")
        pairs = enumerate(zip(items, value, strict=True))
        return tuple(_convert_at(f"[{i}]", item, v) for i, (item, v) in pairs)

    return convert


def _dict(key: Converter, item: Converter) -> Converter:
    def convert(value: Any) -> dict[Any, Any]:
        if not isinstance(value, Mapping):
            raise _wrong_type("an object", value)
        return {
            _convert_at(f"[{k!r}]", key, k): _convert_at(f"[{k!r}]", item, v)
            for k, v in value.items()
        }

    return convert


def _fields(tp: Any) -> Converter:
    """For a TypedDict or dataclass."""

    hints = get_type_hints(tp, include_extras=True)
    schema = _class_schema(tp)
    converters = {name: _json_converter(hints[name]) for name in schema["properties"]}

    def convert(value: Any) -> Any:
        if not isinstance(value, Mapping):
            raise _wrong_type("an object", value)
        if missing := [name for name in schema["required"] if name not in value]:
            raise ValueError(f"is missing {', '.join(missing)}")
        if unknown := [name for name in value if name not in converters]:
            raise ValueError(f"has no field {', '.join(unknown)}")
        fields = {k: _convert_at(f".{k}", converters[k], v) for k, v in value.items()}
        try:
            return tp(**fields)
        except Exception as e:  # the dataclass checks its own fields
            raise ValueError(f"{type(e).__name__}: {e}") from None

    return convert


def _constant(choices: list[tuple[Any, Any]]) -> Converter:
    """For Literal and Enum: (JSON value, Python value) pairs."""

    def convert(value: Any) -> Any:
        for json_value, choice in choices:
            if json_value == value and _json_type(json_value) == _json_type(value):
                return choice  # the types matter: True == 1
        allowed = ", ".join(repr(json_value) for json_value, _ in choices)
        raise ValueError(f"must be one of {allowed}")

    return convert


def _union(tp: Any, args: tuple[Any, ...]) -> Converter:
    """The first type that fits, from left to right."""

    optional = type(None) in args
    members = [_json_converter(arg) for arg in args if arg is not type(None)]

    def convert(value: Any) -> Any:
        if value is None and optional:
            return None
        if len(members) == 1:
            return members[0](value)  # its error says more than the one below
        for member in members:
            try:
                return member(value)
            except ValueError:
                continue
        raise ValueError(f"must be {inspect.formatannotation(tp)}")

    return convert


_FROM_JSON: dict[Any, Converter] = _PARSED | {
    _EMPTY: _anything,
    Any: _anything,
    None: _null,
    type(None): _null,
    int: _integer,
    float: _number,
    bool: _boolean,
    bytes: _parsed(lambda value: base64.b64decode(value, validate=True)),
    pathlib.Path: _parsed(pathlib.Path),
    list: _array,
    tuple: _collection(tuple, _anything),
    set: _collection(set, _anything),
    frozenset: _collection(frozenset, _anything),
    dict: _dict(_string, _anything),
}


def _container_converter(tp: Any, origin: Any, args: tuple[Any, ...]) -> Converter:
    if origin is tuple:
        if len(args) == 2 and args[1] is Ellipsis:  # noqa: PLR2004 — tuple[T, ...]
            return _collection(tuple, _json_converter(args[0]))
        return _fixed_tuple([_json_converter(arg) for arg in args])
    if origin in _ARRAYS:
        return _collection(list, _json_converter(args[0]))
    if origin in _SETS:
        kind = frozenset if origin is frozenset else set
        return _collection(kind, _json_converter(args[0]))
    if origin in _MAPPINGS and (key := _string_converter(args[0])) is not None:
        return _dict(key, _json_converter(args[1]))
    raise _unsupported(tp)


def _class_converter(tp: Any) -> Converter:
    if inspect.isclass(tp) and issubclass(tp, enum.Enum):
        return _constant([(member.value, member) for member in tp])
    if is_typeddict(tp) or dataclasses.is_dataclass(tp):
        return _fields(tp)
    if tp in _FROM_JSON:
        return _FROM_JSON[tp]
    raise _unsupported(tp)


def _json_converter(tp: Any) -> Converter:
    origin, args = get_origin(tp), get_args(tp)
    if origin is None:
        return _class_converter(tp)
    if origin is Annotated or origin in _QUALIFIERS:
        return _json_converter(args[0])
    if origin is Literal:
        return _constant([(value, value) for value in args])
    if origin is Union or origin is types.UnionType:
        return _union(tp, args)
    return _container_converter(tp, origin, args)


def json_converters(fn: Callable[..., Any]) -> dict[str, Converter]:
    """How to turn a JSON value into the type of each parameter of `fn`."""

    hints = get_type_hints(fn, include_extras=True)
    names = inspect.signature(fn).parameters
    return {name: _json_converter(hints.get(name, Any)) for name in names}
