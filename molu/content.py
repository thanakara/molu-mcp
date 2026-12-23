"""Convert Python values returned by user functions into MCP wire shapes."""

import enum
import json
import base64
import datetime
import dataclasses

from typing import Any, Literal
from collections.abc import Mapping, Iterable


@dataclasses.dataclass(frozen=True)
class Message:
    """One message of a prompt. Return a list of these from a `@prompt` function
    to build a conversation; a plain `str` becomes a single user message."""

    role: Literal["user", "assistant"]
    text: str

    def __post_init__(self) -> None:
        _check_role(self.role)


@dataclasses.dataclass(frozen=True)
class Attachment:
    """A prompt message that holds one of this server's resources, named by its URI:
    `Attachment("user", "notes://todo")`. molu reads the resource and sends its
    contents along, as text or binary data."""

    role: Literal["user", "assistant"]
    uri: str

    def __post_init__(self) -> None:
        _check_role(self.role)

    def to_message(self, contents: dict[str, Any]) -> dict[str, Any]:
        """The MCP message, given the resource's `resources/read` contents."""

        return {
            "role": self.role,
            "content": {"type": "resource", "resource": contents},
        }


class AttachmentError(Exception):
    """An `Attachment` that can't be read."""


def _check_role(role: Any) -> None:
    """Clients reject the whole prompt for any other role."""

    if role not in ("user", "assistant"):
        raise ValueError(f"message role must be 'user' or 'assistant', not {role!r}")


def to_jsonable(value: Any) -> Any:
    """Best-effort conversion of common Python values into JSON-compatible data."""

    result: Any
    match value:
        case None | bool() | int() | float() | str():
            result = value
        case enum.Enum():
            result = to_jsonable(value.value)
        case datetime.datetime() | datetime.date() | datetime.time():
            result = value.isoformat()
        case bytes():
            result = base64.b64encode(value).decode("ascii")
        case Mapping():
            result = {str(k): to_jsonable(v) for k, v in value.items()}
        case list() | tuple() | set() | frozenset():
            result = [to_jsonable(v) for v in value]
        case _ if dataclasses.is_dataclass(value) and not isinstance(value, type):
            result = {
                f.name: to_jsonable(getattr(value, f.name))
                for f in dataclasses.fields(value)
            }
        case _:  # UUID, Path and anything else: its string form
            result = str(value)
    return result


def dumps(value: Any) -> str:
    return json.dumps(to_jsonable(value), ensure_ascii=False)


def text_content(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def error_result(message: str) -> dict[str, Any]:
    """A `tools/call` result reporting a tool execution error to the model."""

    return {"content": [text_content(message)], "isError": True}


def resource_contents(uri: str, value: Any, mime_type: str) -> dict[str, Any]:
    """One entry of a `resources/read` result: text for str and structured
    values, base64 blob for bytes."""

    if isinstance(value, bytes):
        return {
            "uri": uri,
            "mimeType": mime_type,
            "blob": base64.b64encode(value).decode("ascii"),
        }
    text = value if isinstance(value, str) else dumps(value)
    return {"uri": uri, "mimeType": mime_type, "text": text}


def prompt_items(value: Any) -> list[Any]:
    """A `@prompt` return value as a list, also if it is a single message."""

    if isinstance(value, str | Message | Attachment | Mapping):
        return [value]
    if not isinstance(value, Iterable):
        raise TypeError(f"prompt returned unsupported type {type(value).__name__}")
    return list(value)


def prompt_message(item: Any) -> dict[str, Any]:
    """The MCP `PromptMessage` for one item of a prompt: a `str`, a `Message` or a raw
    MCP message dict (for image or audio content). An `Attachment` has to be read
    first, see `Attachment.to_message`."""

    match item:
        case str():
            return {"role": "user", "content": text_content(item)}
        case Message(role=role, text=text):
            return {"role": role, "content": text_content(text)}
        case Mapping():
            _check_role(item.get("role"))
            return dict(item)
    raise TypeError(f"prompt message has unsupported type {type(item).__name__}")
