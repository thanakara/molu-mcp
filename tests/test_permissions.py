"""`needs` on a tool, and `registry.allow()` to turn such tools on."""

import asyncio
import logging

import pytest

import molu.tools  # noqa: F401 — trigger @tool

from molu import tool, server, registry

# asyncio.run() needs a loopback socket pair on Windows; nothing else is allowed
pytestmark = [pytest.mark.enable_socket, pytest.mark.allow_hosts(["127.0.0.1"])]

BUILTIN = {
    "shell": "shell",
    "fetch": "network",
    "readfile": "read",
    "writefile": "write",
}


@pytest.fixture
def tools(monkeypatch):
    monkeypatch.setattr(registry, "_STORE", registry._Store())
    calls = []

    @tool
    def plain() -> str:
        return "plain"

    @tool(needs="shell")
    def danger() -> str:
        calls.append("danger")
        return "danger"

    @tool(needs="data-base_2")
    def query() -> str:
        return "query"

    return calls


def names():
    return [entry.name for entry in registry.list_tools()]


def call(name):
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name},
    }
    return asyncio.run(server.dispatch(message)).body


def test_tools_with_needs_are_off_by_default(tools):
    assert names() == ["plain"]
    assert registry.get_tool("danger") is None


def test_allow_turns_on_only_what_was_named(tools):
    registry.allow(["shell"])
    assert names() == ["plain", "danger"]
    assert call("danger")["result"]["content"][0]["text"] == "danger"

    registry.allow(["data-base_2"])  # replaces, does not add
    assert names() == ["plain", "query"]

    registry.allow([])
    assert names() == ["plain"]


def test_a_disallowed_tool_looks_like_a_missing_one(tools):
    off, missing = call("danger")["error"], call("nothing")["error"]

    assert tools == []  # it did not run
    assert off["code"] == missing["code"]
    assert off["message"].replace("danger", "nothing") == missing["message"]


def test_needs_is_not_sent_to_clients(tools):
    registry.allow(["shell"])
    assert "needs" not in registry.get_tool("danger").to_mcp_dict()


def test_unknown_permission_changes_nothing(tools):
    registry.allow(["shell"])
    with pytest.raises(
        registry.UnknownPermissionError, match=r"shel \(.*data-base_2, shell\)"
    ):
        registry.allow(["data-base_2", "shel"])
    assert names() == ["plain", "danger"]


@pytest.mark.parametrize("needs", ["", "Shell", "a b", "read=x", "a,b", "shell\n"])
def test_needs_must_be_a_plain_name(tools, needs):
    def odd() -> None: ...

    with pytest.raises(ValueError, match="must be a lowercase name"):
        tool(needs=needs)(odd)


def test_startup_log_shows_every_tool(tools, caplog):
    with caplog.at_level(logging.INFO):
        registry.allow(["shell"])

    assert [record.getMessage() for record in caplog.records] == [
        "tool on:  plain (declares no needs)",
        "tool on:  danger (needs shell)",
        "tool off: query (needs data-base_2)",
    ]


def test_every_builtin_tool_needs_a_permission():
    found = {
        entry.name: entry.needs
        for entry in registry._STORE.tools.values()
        if entry.fn.__module__.startswith("molu.tools.")
    }
    assert found == BUILTIN
