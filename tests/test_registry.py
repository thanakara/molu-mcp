"""No server, no network: these tests exercise the @tool, @resource and @prompt
decorators and the registry's lookups in isolation."""

import enum
import uuid
import datetime

from typing import Any, Literal, Optional, Annotated, TypedDict
from unittest import mock

import pytest

from molu import Message, Attachment, tool, prompt, registry, resource


@pytest.fixture(autouse=True)
def clean_registry():
    """Give each test an empty registry"""
    with mock.patch("molu.registry._STORE", new=registry._Store()):
        yield


### Tools
def test_tool_bare_decorator_uses_function_name_and_docstring():
    @tool
    def greet(name: str) -> str:
        """Greet someone by name.

        Args:
            name: Who to greet
        """
        return f"Hello, {name}!"

    entry = registry.get_tool("greet")
    assert entry is not None
    assert entry.description == "Greet someone by name."
    assert entry.input_schema == {
        "type": "object",
        "properties": {"name": {"type": "string", "description": "Who to greet"}},
        "required": ["name"],
    }


def test_tool_options_override_inferred_metadata():
    @tool(name="say-hi", title="Say hi", description="Custom")
    def greet() -> str:
        """Ignored docstring."""
        return "hi"

    entry = registry.get_tool("say-hi")
    assert entry is not None
    assert entry.title == "Say hi"
    assert entry.description == "Custom"
    assert registry.get_tool("greet") is None


def test_tool_defaults_are_optional_and_annotated_descriptions_win():
    @tool
    def search(
        query: Annotated[str, "What to look for"],
        limit: Annotated[int, {"minimum": 1}] = 10,
    ) -> str:
        """Search.

        Args:
            query: overridden by Annotated
        """
        return query

    entry = registry.get_tool("search")
    assert entry is not None
    props = entry.input_schema["properties"]
    assert props["query"] == {"type": "string", "description": "What to look for"}
    assert props["limit"] == {"type": "integer", "minimum": 1, "default": 10}
    assert entry.input_schema["required"] == ["query"]


def test_tool_timeout():
    def fn() -> str:
        return ""

    tool(name="default")(fn)
    tool(name="short", timeout=0.5)(fn)
    tool(name="never", timeout=None)(fn)

    timeouts = {entry.name: entry.timeout for entry in registry.list_tools()}
    assert timeouts == {"default": 30, "short": 0.5, "never": None}

    for bad in (0, -1):
        with pytest.raises(ValueError, match="timeout must be more than 0"):
            tool(name="bad", timeout=bad)(fn)


def test_to_mcp_dict_hides_internal_fields():
    @tool(timeout=5, annotations={"readOnlyHint": True})
    def shape(x: str) -> str:
        """Dict shape"""
        return x

    mcp_dict = registry.get_tool("shape").to_mcp_dict()

    assert set(mcp_dict) == {"name", "description", "inputSchema", "annotations"}
    assert mcp_dict["annotations"] == {"readOnlyHint": True}


def test_text_tool_has_no_output_schema():
    @tool
    def text() -> str:
        return "plain text"

    entry = registry.get_tool("text")
    assert entry.output_schema is None
    assert entry.to_result("plain text") == {
        "content": [{"type": "text", "text": "plain text"}]
    }


def test_object_return_type_gives_structured_output():
    class Weather(TypedDict):
        city: str
        celsius: float

    @tool
    def weather(city: str) -> Weather:
        return {"city": city, "celsius": 21.5}

    entry = registry.get_tool("weather")
    assert entry.output_schema == {
        "type": "object",
        "properties": {"city": {"type": "string"}, "celsius": {"type": "number"}},
        "required": ["city", "celsius"],
    }

    result = entry.to_result({"city": "Athens", "celsius": 21.5})
    assert result["structuredContent"] == {"city": "Athens", "celsius": 21.5}
    assert result["content"][0]["text"] == '{"city": "Athens", "celsius": 21.5}'


def test_non_object_return_type_is_wrapped():
    @tool
    def add(a: int, b: int) -> int:
        return a + b

    entry = registry.get_tool("add")
    assert entry.output_schema == {
        "type": "object",
        "properties": {"result": {"type": "integer"}},
        "required": ["result"],
    }
    assert entry.to_result(5)["structuredContent"] == {"result": 5}


def test_registered_function_still_callable():
    """The decorator returns the function unchanged"""

    @tool
    def double(n: int) -> int:
        return n * 2

    assert double(4) == 8
    assert registry.get_tool("double").fn(n=4) == 8


def test_duplicate_tool_name_raises():
    @tool
    def twice() -> str:
        return ""

    with pytest.raises(ValueError, match="already registered"):

        @tool(name="twice")
        def other() -> str:
            return ""


@pytest.mark.parametrize("bad_name", ["", "has space", "x" * 129, "emoji🙂"])
def test_invalid_tool_name_raises(bad_name):
    with pytest.raises(ValueError, match="tool name"):

        @tool(name=bad_name)
        def fn() -> str:
            return ""


def test_async_tool_registers():
    @tool
    async def later() -> str:
        return ""

    assert registry.get_tool("later") is not None


def test_get_tool_returns_none_for_unknown_tool():
    assert registry.get_tool("this_tool_doesnt_exist") is None


def test_list_tools_keeps_registration_order():
    @tool
    def tool_a() -> str:
        return "a"

    @tool
    def tool_b() -> str:
        return "b"

    assert [e.name for e in registry.list_tools()] == ["tool_a", "tool_b"]


### Resources
def test_fixed_resource_infers_mime_type_and_reads():
    @resource("config://app")
    def app_config() -> dict[str, str]:
        """App configuration."""
        return {"env": "dev"}

    [entry] = registry.list_resources()
    assert entry.to_mcp_dict() == {
        "uri": "config://app",
        "name": "app_config",
        "description": "App configuration.",
        "mimeType": "application/json",
    }

    found, params = registry.find_resource("config://app")
    assert found.to_contents("config://app", found.fn(**params)) == [
        {
            "uri": "config://app",
            "mimeType": "application/json",
            "text": '{"env": "dev"}',
        }
    ]


def test_bytes_resource_is_base64_blob():
    @resource("data://logo", mime_type="image/png")
    def logo() -> bytes:
        return b"\x89PNG"

    found, params = registry.find_resource("data://logo")
    [contents] = found.to_contents("data://logo", found.fn(**params))
    assert contents == {
        "uri": "data://logo",
        "mimeType": "image/png",
        "blob": "iVBORw==",
    }


def test_resource_template_matches_and_passes_variables():
    @resource("notes://{folder}/{+path}")
    def note(folder: str, path: str) -> str:
        return f"{folder}:{path}"

    assert registry.list_resources() == []
    [template] = registry.list_resource_templates()
    assert template.to_mcp_dict()["uriTemplate"] == "notes://{folder}/{+path}"
    assert template.mime_type == "text/plain"

    found, params = registry.find_resource("notes://work/2026/plan%20b.md")
    assert params == {"folder": "work", "path": "2026/plan b.md"}
    assert (
        found.to_contents("notes://work/x", found.fn(**params))[0]["text"]
        == "work:2026/plan b.md"
    )

    assert registry.find_resource("notes://work") is None


@pytest.mark.parametrize(
    "value",
    [
        "..%2F..%2Fsecret",
        "a%2fb",
        "..%5Csecret",
        "..\\secret",
        "..",
        "%2E%2e",
        ".",
        "%00",
    ],
)
def test_template_variable_is_one_path_segment(value):
    @resource("notes://{name}")
    def note(name: str) -> str:
        return name

    assert registry.find_resource(f"notes://{value}") is None


@pytest.mark.parametrize(
    ("value", "name"),
    [
        ("..hidden", "..hidden"),
        ("a..b", "a..b"),
        ("%252F", "%2F"),
        ("caf%C3%A9", "café"),
    ],
)
def test_harmless_template_values_still_match(value, name):
    @resource("notes://{name}")
    def note(name: str) -> str:
        return name

    assert registry.find_resource(f"notes://{value}")[1] == {"name": name}


def test_reserved_template_variable_may_contain_slashes():
    @resource("files://{+path}")
    def file(path: str) -> str:
        return path

    for uri in ("files://a/b", "files://a%2Fb"):
        assert registry.find_resource(uri)[1] == {"path": "a/b"}


def test_fixed_resource_wins_over_template():
    @resource("notes://{name}")
    def any_note(name: str) -> str:
        return "template"

    @resource("notes://readme")
    def readme() -> str:
        return "fixed"

    found, _ = registry.find_resource("notes://readme")
    assert found.fn is readme


def test_template_variables_must_match_parameters():
    with pytest.raises(ValueError, match="must match"):

        @resource("notes://{name}")
        def note(title: str) -> str:
            return title


def test_fixed_resource_with_parameters_raises():
    with pytest.raises(ValueError, match="takes no parameters"):

        @resource("config://app")
        def app_config(env: str) -> str:
            return env


@pytest.mark.parametrize(
    "uri",
    [
        "shop::/config",
        "shop:/config",
        "shop:config",
        "shop//config",
        "config",
        "",
        "://config",
        "1shop://config",
        "my shop://config",
        "shop://my config",
        "shop://config\n",
        "{scheme}://config",
        "notes://{note-name}",
        "notes://{name",
        "notes://{name}/{}",
    ],
)
def test_wrong_resource_uri_raises(uri):
    with pytest.raises(ValueError, match="must look like"):
        resource(uri)


def test_resource_without_a_uri_raises():
    with pytest.raises(TypeError, match="needs a URI"):

        @resource
        def app_config() -> str:
            return ""


@pytest.mark.parametrize(
    "uri", ["notes://", "a+b.c-1://x", "file:///etc/hosts", "https://a.b/c?d=e#f"]
)
def test_unusual_resource_uris_are_fine(uri):
    resource(uri)(lambda: "")
    assert registry.find_resource(uri) is not None


class Size(enum.Enum):
    SMALL = "s"
    TEN = 10


ID = "12345678-1234-5678-1234-567812345678"


@pytest.mark.parametrize(
    ("hint", "text", "value"),
    [
        (str, "7", "7"),
        (Any, "7", "7"),
        (int, "7", 7),
        (int, "-7", -7),
        (float, "1.5", 1.5),
        (bool, "true", True),
        (bool, "false", False),
        (datetime.date, "2026-12-24", datetime.date(2026, 12, 24)),
        (datetime.time, "09:30", datetime.time(9, 30)),
        (
            datetime.datetime,
            "2026-12-24T09:30:00%2B00:00",
            datetime.datetime(2026, 12, 24, 9, 30, tzinfo=datetime.UTC),
        ),
        (uuid.UUID, ID, uuid.UUID(ID)),
        (Literal["a", 1], "a", "a"),
        (Literal["a", 1], "1", 1),
        (Size, "s", Size.SMALL),
        (Size, "10", Size.TEN),
        (int | None, "7", 7),
        (Optional[int], "7", 7),  # noqa: UP045
        (Annotated[int, "a page"], "7", 7),
        (Annotated[int | None, "a page"], "7", 7),
    ],
)
def test_template_variable_is_converted_to_its_type(hint, text, value):
    def fn(x):
        return ""

    fn.__annotations__["x"] = hint
    resource("a://{x}")(fn)
    _, params = registry.find_resource(f"a://{text}")
    assert params == {"x": value}
    assert type(params["x"]) is type(value)


def test_template_variable_without_a_type_is_text():
    resource("a://{x}")(lambda x: x)
    assert registry.find_resource("a://7")[1] == {"x": "7"}


@pytest.mark.parametrize(
    ("hint", "text"),
    [
        (int, "x"),
        (int, "1.5"),
        (float, "nan"),
        (float, "inf"),
        (bool, "yes"),
        (datetime.date, "tomorrow"),
        (uuid.UUID, "7"),
        (Literal["a"], "b"),
        (Size, "SMALL"),
        (int | None, "None"),
    ],
)
def test_a_value_of_the_wrong_type_does_not_match(hint, text):
    def fn(x):
        return ""

    fn.__annotations__["x"] = hint
    resource("a://{x}")(fn)
    assert registry.find_resource(f"a://{text}") is None


def test_templates_can_differ_by_type_only():
    @resource("notes://{number}")
    def by_number(number: int) -> str:
        return ""

    @resource("notes://{name}")
    def by_name(name: str) -> str:
        return ""

    assert registry.find_resource("notes://7")[0].fn is by_number
    assert registry.find_resource("notes://todo")[0].fn is by_name


@pytest.mark.parametrize("hint", [list[int], dict, bytes, int | str, None])
def test_template_variable_of_another_type_raises(hint):
    def fn(x):
        return ""

    fn.__annotations__["x"] = hint
    with pytest.raises(TypeError, match=r"fn\(\): parameter 'x' arrives as text"):
        resource("a://{x}")(fn)
    assert registry.list_resource_templates() == []


### Prompts
def test_prompt_arguments_from_signature():
    @prompt
    def review(code: str, language: str = "python") -> str:
        """Ask for a code review.

        Args:
            code: The code to review
            language: Programming language of the code
        """
        return f"Review this {language} code:\n{code}"

    entry = registry.get_prompt("review")
    assert entry.to_mcp_dict() == {
        "name": "review",
        "description": "Ask for a code review.",
        "arguments": [
            {"name": "code", "description": "The code to review", "required": True},
            {
                "name": "language",
                "description": "Programming language of the code",
                "required": False,
            },
        ],
    }
    assert entry.to_messages(entry.fn(code="x = 1")) == [
        {
            "role": "user",
            "content": {"type": "text", "text": "Review this python code:\nx = 1"},
        }
    ]


def test_prompt_can_return_a_conversation():
    @prompt(name="chat")
    def conversation() -> list[Message]:
        return [Message("user", "Hi"), Message("assistant", "Hello!")]

    messages = registry.get_prompt("chat").to_messages(conversation())
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["content"] == {"type": "text", "text": "Hello!"}


@pytest.mark.parametrize("hint", [list[str], dict, int | str])
def test_prompt_argument_of_another_type_raises(hint):
    def fn(x):
        return ""

    fn.__annotations__["x"] = hint
    with pytest.raises(TypeError, match=r"fn\(\): parameter 'x' arrives as text"):
        prompt(fn)
    assert registry.list_prompts() == []


@pytest.mark.parametrize("role", ["system", "User", "", None])
@pytest.mark.parametrize("kind", [Message, Attachment])
def test_wrong_message_role_raises(kind, role):
    with pytest.raises(ValueError, match="must be 'user' or 'assistant'"):
        kind(role, "a://b")


@pytest.mark.parametrize("message", [{"role": "system"}, {}])
def test_wrong_role_in_a_raw_message_raises(message):
    prompt(name="raw")(lambda: "")
    message = {**message, "content": {"type": "text", "text": "Hi"}}
    with pytest.raises(ValueError, match="must be 'user' or 'assistant'"):
        registry.get_prompt("raw").to_messages([message])


def test_raw_messages_are_sent_as_they_are():
    prompt(name="raw")(lambda: "")
    message = {"role": "user", "content": {"type": "image", "data": "", "mimeType": ""}}
    entry = registry.get_prompt("raw")
    assert entry.to_messages([message]) == [message]
    assert entry.to_messages(message) == [message]
