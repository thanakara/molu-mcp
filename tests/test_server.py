"""server.dispatch(): parsed JSON-RPC in, Reply out. No transport, no network.

Tools defined here run through the real runner; nothing is mocked."""

import asyncio
import datetime

from typing import Any

import pytest

from molu import (
    Message,
    Attachment,
    tool,
    prompt,
    server,
    registry,
    resource,
    __version__,
)

MODERN = "2026-07-28"

# asyncio.run() needs a loopback socket pair on Windows; nothing else is allowed
pytestmark = [pytest.mark.enable_socket, pytest.mark.allow_hosts(["127.0.0.1"])]


@pytest.fixture(autouse=True)
def clean_registry():
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(registry, "_STORE", registry._Store())
        yield


### Helpers
def dispatch(message: dict) -> server.Reply | None:
    return asyncio.run(server.dispatch(message))


def legacy(method: str, params: dict | None = None, id: int = 1) -> dict:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def modern(method: str, params: dict | None = None, id: int = 1, **meta) -> dict:
    meta = {
        "io.modelcontextprotocol/protocolVersion": MODERN,
        "io.modelcontextprotocol/clientCapabilities": {},
    } | meta
    return legacy(method, {**(params or {}), "_meta": meta}, id)


def result(message: dict) -> dict:
    reply = dispatch(message)
    assert reply is not None
    assert "error" not in reply.body, reply.body
    return reply.body["result"]


def error(message: dict) -> tuple[dict, int]:
    reply = dispatch(message)
    assert reply is not None
    assert "error" in reply.body, reply.body
    return reply.body["error"], reply.status


### JSON-RPC envelope
def test_notification_gets_no_reply():
    assert dispatch({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_client_response_gets_no_reply():
    assert dispatch({"jsonrpc": "2.0", "id": 9, "result": {}}) is None


@pytest.mark.parametrize("message", [[], {"id": 1, "method": "ping"}, "ping"])
def test_invalid_envelope(message):
    reply = dispatch(message)
    assert reply.body["error"]["code"] == -32600
    assert reply.status == 400


def test_request_id_is_echoed():
    assert dispatch(legacy("ping", id="abc")).body["id"] == "abc"


def test_params_must_be_an_object():
    err, _ = error({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": [1]})
    assert err["code"] == -32602


### Legacy era
@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        ("2025-11-25", "2025-11-25"),
        ("2025-03-26", "2025-03-26"),
        ("2024-11-05", "2024-11-05"),
        ("1999-01-01", "2025-11-25"),
        (None, "2025-11-25"),
    ],
)
def test_initialize_negotiates_version(requested, expected):
    params = {} if requested is None else {"protocolVersion": requested}
    assert result(legacy("initialize", params))["protocolVersion"] == expected


def test_initialize_describes_server():
    init = result(legacy("initialize", {"protocolVersion": "2025-11-25"}))
    assert init["serverInfo"] == {"name": "molu", "version": __version__}
    assert set(init["capabilities"]) == {"tools", "resources", "prompts"}


def test_legacy_results_have_no_modern_fields():
    listed = result(legacy("tools/list"))
    assert "resultType" not in listed
    assert "ttlMs" not in listed


def test_legacy_errors_use_status_200():
    err, status = error(legacy("nope/nothing"))
    assert err["code"] == -32601
    assert "nope/nothing" in err["message"]
    assert status == 200


def test_ping():
    assert result(legacy("ping")) == {}


def test_legacy_version_in_meta_is_served_legacy():
    message = modern("tools/list")
    message["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] = "2025-11-25"
    assert "resultType" not in result(message)


### Modern era
def test_discover():
    found = result(modern("server/discover"))
    assert found["resultType"] == "complete"
    assert found["supportedVersions"][0] == MODERN
    assert "2025-11-25" in found["supportedVersions"]
    assert set(found["capabilities"]) == {"tools", "resources", "prompts"}
    assert found["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "molu"
    assert found["ttlMs"] == 0
    assert found["cacheScope"] == "public"


def test_discover_without_meta_is_rejected():
    err, status = error(legacy("server/discover"))
    assert err["code"] == -32602
    assert status == 400


def test_unsupported_version():
    err, status = error(
        modern(
            "tools/list", **{"io.modelcontextprotocol/protocolVersion": "1900-01-01"}
        )
    )
    assert err["code"] == -32022
    assert err["data"]["requested"] == "1900-01-01"
    assert MODERN in err["data"]["supported"]
    assert status == 400


def test_missing_client_capabilities():
    message = modern("tools/list")
    del message["params"]["_meta"]["io.modelcontextprotocol/clientCapabilities"]
    err, status = error(message)
    assert err["code"] == -32602
    assert status == 400


def test_modern_unknown_method_is_404():
    err, status = error(modern("nope/nothing"))
    assert err["code"] == -32601
    assert status == 404


def test_modern_list_has_cache_hints_but_call_does_not():
    @tool
    def echo(value: str) -> str:
        return value

    listed = result(modern("tools/list"))
    assert (listed["resultType"], listed["ttlMs"], listed["cacheScope"]) == (
        "complete",
        0,
        "public",
    )

    called = result(modern("tools/call", {"name": "echo", "arguments": {"value": "x"}}))
    assert called["resultType"] == "complete"
    assert "ttlMs" not in called


def test_initialize_is_always_legacy():
    init = result(modern("initialize", {"protocolVersion": "2025-06-18"}))
    assert init["protocolVersion"] == "2025-06-18"
    assert "resultType" not in init


### Tools
def test_tools_list_and_call():
    @tool
    def echo(value: str) -> str:
        """Echo the value."""
        return value

    [listed] = result(legacy("tools/list"))["tools"]
    assert listed["name"] == "echo"
    assert listed["description"] == "Echo the value."

    called = result(
        legacy("tools/call", {"name": "echo", "arguments": {"value": "hi"}})
    )
    assert called == {"content": [{"type": "text", "text": "hi"}]}


def test_tools_call_structured_output():
    @tool
    def add(a: int, b: int) -> int:
        return a + b

    called = result(
        legacy("tools/call", {"name": "add", "arguments": {"a": 2, "b": 3}})
    )
    assert called["structuredContent"] == {"result": 5}


def test_async_tool():
    @tool
    async def wait(ms: int) -> str:
        await asyncio.sleep(ms / 1000)
        return "done"

    called = result(legacy("tools/call", {"name": "wait", "arguments": {"ms": 1}}))
    assert called["content"][0]["text"] == "done"


def test_tool_exception_is_a_tool_error():
    @tool
    def boom() -> str:
        raise ValueError("kaput")

    called = result(legacy("tools/call", {"name": "boom"}))
    assert called["isError"] is True
    assert called["content"][0]["text"] == "ValueError: kaput"


def test_tool_arguments_are_converted_to_their_types():
    @tool
    def weekday(day: datetime.date, short: bool = False) -> str:
        return day.strftime("%a" if short else "%A")

    def call(**arguments):
        params = {"name": "weekday", "arguments": arguments}
        called = result(modern("tools/call", params))
        return called.get("isError", False), called["content"][0]["text"]

    assert call(day="2026-12-24") == (False, "Thursday")
    failed, text = call(day="tomorrow")
    assert failed
    assert text.startswith("invalid arguments: day: Invalid isoformat string")
    assert call(day="2026-12-24", short="false") == (
        True,
        "invalid arguments: short: must be a boolean, not string",
    )


def test_bad_arguments_are_a_tool_error():
    @tool
    def echo(value: str) -> str:
        return value

    called = result(legacy("tools/call", {"name": "echo", "arguments": {"nope": 1}}))
    assert called["isError"] is True
    assert "invalid arguments" in called["content"][0]["text"]


@pytest.mark.parametrize(
    "params",
    [
        {"name": "missing"},
        {},
        {"name": 3},
        {"name": "echo", "arguments": [1]},
    ],
)
def test_tools_call_invalid_params(params):
    @tool
    def echo(value: str) -> str:
        return value

    err, _ = error(legacy("tools/call", params))
    assert err["code"] == -32602


### Pagination
def test_pagination():
    for i in range(server.PAGE_SIZE + 20):
        tool(name=f"t{i}")(lambda: "")

    first = result(legacy("tools/list"))
    assert len(first["tools"]) == server.PAGE_SIZE

    second = result(legacy("tools/list", {"cursor": first["nextCursor"]}))
    assert len(second["tools"]) == 20
    assert "nextCursor" not in second
    assert second["tools"][0]["name"] == f"t{server.PAGE_SIZE}"


@pytest.mark.parametrize("cursor", ["garbage", "", "bW9sdTp4"])  # last: "molu:x"
def test_invalid_cursor(cursor):
    err, _ = error(legacy("prompts/list", {"cursor": cursor}))
    assert err["code"] == -32602
    assert err["message"] == "Invalid cursor"


### Resources
def test_resources_list_and_read():
    @resource("config://app")
    def app_config() -> dict[str, str]:
        """App configuration."""
        return {"env": "dev"}

    [listed] = result(legacy("resources/list"))["resources"]
    assert listed["uri"] == "config://app"

    read = result(modern("resources/read", {"uri": "config://app"}))
    assert read["contents"] == [
        {
            "uri": "config://app",
            "mimeType": "application/json",
            "text": '{"env": "dev"}',
        }
    ]
    assert read["cacheScope"] == "private"


def test_resource_templates_list_and_read():
    @resource("notes://{name}")
    async def note(name: str) -> str:
        return f"note {name}"

    [template] = result(legacy("resources/templates/list"))["resourceTemplates"]
    assert template["uriTemplate"] == "notes://{name}"
    assert result(legacy("resources/list"))["resources"] == []

    read = result(legacy("resources/read", {"uri": "notes://todo"}))
    assert read["contents"][0]["text"] == "note todo"


def test_resource_template_converts_variables():
    @resource("book://{page}")
    def page(page: int) -> str:
        return f"{page + 1} comes next"

    read = result(modern("resources/read", {"uri": "book://7"}))
    assert read["contents"][0]["text"] == "8 comes next"

    err, _ = error(modern("resources/read", {"uri": "book://x"}))
    assert err["message"] == "Resource not found"


def test_resource_not_found_depends_on_era():
    err, status = error(modern("resources/read", {"uri": "nope://x"}))
    assert (err["code"], err["data"], status) == (-32602, {"uri": "nope://x"}, 400)

    err, status = error(legacy("resources/read", {"uri": "nope://x"}))
    assert (err["code"], err["data"], status) == (-32002, {"uri": "nope://x"}, 200)


def test_resource_failure_is_internal_error():
    @resource("broken://x")
    def broken() -> str:
        raise OSError("disk on fire")

    err, status = error(modern("resources/read", {"uri": "broken://x"}))
    assert err["code"] == -32603
    assert "disk on fire" in err["message"]
    assert status == 500


### Prompts
def test_prompts_list_and_get():
    @prompt
    def review(code: str, language: str = "python") -> list[Message]:
        """Ask for a code review."""
        return [Message("user", f"Review this {language}:\n{code}")]

    [listed] = result(legacy("prompts/list"))["prompts"]
    assert [a["name"] for a in listed["arguments"]] == ["code", "language"]

    got = result(legacy("prompts/get", {"name": "review", "arguments": {"code": "x"}}))
    assert got["description"] == "Ask for a code review."
    assert got["messages"] == [
        {"role": "user", "content": {"type": "text", "text": "Review this python:\nx"}}
    ]


@pytest.mark.parametrize(
    "params",
    [
        {"name": "missing"},
        {"name": "review"},  # required argument `code` missing
        {"name": "review", "arguments": {"code": "x", "extra": "y"}},
    ],
)
def test_prompts_get_invalid_params(params):
    @prompt
    def review(code: str) -> str:
        return code

    err, _ = error(legacy("prompts/get", params))
    assert err["code"] == -32602


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"topic": "7"}, "('7', 3, False)"),
        ({"topic": "a", "count": "5", "hard": "false"}, "('a', 5, False)"),
        ({"topic": "a", "hard": "true"}, "('a', 3, True)"),
    ],
)
def test_prompt_arguments_are_converted_to_their_types(arguments, expected):
    @prompt
    def quiz(topic: str, count: int = 3, hard: bool = False) -> str:
        return repr((topic, count, hard))

    got = result(modern("prompts/get", {"name": "quiz", "arguments": arguments}))
    assert got["messages"][0]["content"]["text"] == expected


@pytest.mark.parametrize(
    ("value", "reason"),
    [("many", "count: invalid literal"), (5, "count: must be a string, not int")],
)
def test_prompt_argument_that_does_not_fit_is_named(value, reason):
    @prompt
    def quiz(count: int) -> str:
        raise AssertionError("must not run")

    params = {"name": "quiz", "arguments": {"count": value}}
    err, status = error(modern("prompts/get", params))
    assert err["code"] == -32602
    assert err["message"].startswith(f"Invalid arguments: {reason}")
    assert status == 400


def test_wrong_message_role_is_an_error():
    @prompt
    def chat() -> list[Message]:
        return [Message("system", "Be brief")]

    err, status = error(modern("prompts/get", {"name": "chat"}))
    assert err["code"] == -32603
    assert "must be 'user' or 'assistant', not 'system'" in err["message"]
    assert status == 500


def attach(*uris):
    """The answer to a prompt that attaches these resources."""

    @resource("notes://{name}")
    async def note(name: str) -> str:
        if name == "lost":
            raise FileNotFoundError("no such note")
        return f"note {name}"

    @resource("data://logo", mime_type="image/png")
    def logo() -> bytes:
        return b"\x89PNG"

    @prompt
    def show() -> list[Message | Attachment]:
        return [Message("user", "Look:"), *(Attachment("user", uri) for uri in uris)]

    return modern("prompts/get", {"name": "show"})


def test_attachments_hold_the_contents_of_resources():
    text, *attached = result(attach("notes://todo", "data://logo"))["messages"]

    assert text == {"role": "user", "content": {"type": "text", "text": "Look:"}}
    contents = [
        {"uri": "notes://todo", "mimeType": "text/plain", "text": "note todo"},
        {"uri": "data://logo", "mimeType": "image/png", "blob": "iVBORw=="},
    ]
    assert attached == [
        {"role": "user", "content": {"type": "resource", "resource": c}}
        for c in contents
    ]
    for c in contents:  # the same as reading them
        read = result(modern("resources/read", {"uri": c["uri"]}))
        assert read["contents"] == [c]


def test_attachment_uri_may_have_spaces():
    _, attached = result(attach("notes://plan b"))["messages"]
    contents = attached["content"]["resource"]
    assert (contents["uri"], contents["text"]) == ("notes://plan%20b", "note plan b")


def test_a_prompt_can_be_one_attachment():
    @resource("config://app")
    def app_config() -> dict[str, str]:
        return {"env": "dev"}

    @prompt
    def config() -> Attachment:
        return Attachment("assistant", "config://app")

    [message] = result(modern("prompts/get", {"name": "config"}))["messages"]
    assert message["role"] == "assistant"
    assert message["content"]["resource"]["text"] == '{"env": "dev"}'


@pytest.mark.parametrize(
    ("uri", "message"),
    [
        ("nope://x", "AttachmentError: no resource has the URI nope://x"),
        ("notes://a/b", "AttachmentError: no resource has the URI notes://a/b"),
        (
            "notes://lost",
            "AttachmentError: notes://lost: FileNotFoundError: no such note",
        ),
    ],
)
def test_attachment_that_cannot_be_read_is_an_error(uri, message):
    err, status = error(attach("notes://todo", uri))
    assert (err["code"], err["message"], status) == (-32603, message, 500)
