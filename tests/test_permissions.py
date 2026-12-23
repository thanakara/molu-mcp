"""`needs` on a tool, and `registry.allow()` to turn such tools on, everywhere or
in some folders only."""

import os
import sys
import asyncio
import logging
import dataclasses

from typing import Annotated, TypedDict, NotRequired
from pathlib import Path

import pytest

import molu.tools  # noqa: F401 — trigger @tool

from molu import tool, prompt, server, registry, resource, permissions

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


def call(name, **arguments):
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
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
        permissions.InvalidPermissionError, match=r"shel \(.*data-base_2, shell\)"
    ):
        registry.allow(["data-base_2", "shel"])
    assert names() == ["plain", "danger"]


@pytest.mark.parametrize("needs", ["", "Shell", "a b", "read=x", "a,b", "shell\n"])
def test_needs_must_be_a_plain_name(tools, needs):
    def odd() -> None: ...

    with pytest.raises(ValueError, match="must be a lowercase name"):
        tool(needs=needs)(odd)


@pytest.mark.parametrize("spec", ["shell,data-base_2", "shell, x", "shell,read=.", ","])
def test_permissions_joined_by_a_comma(tools, spec):
    with pytest.raises(permissions.InvalidPermissionError) as refused:
        registry.allow([spec])
    assert str(refused.value).startswith(f"{spec}: name one permission at a time")
    assert "--allow shell --allow read" in str(refused.value)
    assert names() == ["plain"]


def test_startup_log_shows_everything(tools, caplog):
    @prompt
    def play() -> str: ...

    @resource("notes://{name}")
    def note(name: str) -> str: ...

    @resource("config://app")
    def config() -> str: ...

    with caplog.at_level(logging.INFO):
        registry.allow(["shell"])

    assert [record.getMessage() for record in caplog.records] == [
        "tool on:  plain (declares no needs)",
        "tool on:  danger (needs shell)",
        "tool off: query (needs data-base_2)",
        "resource: config://app",
        "resource: notes://{name}",
        "prompt:   play",
    ]


def test_every_builtin_tool_needs_a_permission():
    found = {
        entry.name: entry.needs
        for entry in registry._STORE.tools.values()
        if entry.fn.__module__.startswith("molu.tools.")
    }
    assert found == BUILTIN


### Folder limits
def link(path, target):
    """A folder symlink, or on Windows, where those need extra rights, a junction."""
    if sys.platform == "win32":
        import _winapi  # noqa: PLC0415

        _winapi.CreateJunction(str(target), str(path))
    else:
        os.symlink(target, path, target_is_directory=True)


@pytest.fixture
def notes(tmp_path, monkeypatch):
    """public/ is allowed. Next to it: public-secrets/, and links out of public/."""

    monkeypatch.setattr(registry, "_STORE", registry._Store())
    tool(needs="read")(molu.tools.filesystem.readfile)
    tool(needs="write")(molu.tools.filesystem.writefile)

    for folder in ("public", "public-secrets", "gone"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "a.txt").write_text(folder)
    link(tmp_path / "public" / "out", tmp_path / "public-secrets")
    link(tmp_path / "public" / "dangling", tmp_path / "gone")
    (tmp_path / "gone" / "a.txt").unlink()
    (tmp_path / "gone").rmdir()

    monkeypatch.chdir(tmp_path)
    registry.allow(["read=public", "write=public"])
    return tmp_path


OUTSIDE = [
    "public-secrets/a.txt",  # shares a text prefix with the allowed folder
    "public/../public-secrets/a.txt",
    "public/out/a.txt",
    "public/out/../../public-secrets/a.txt",
    "public/dangling/a.txt",
    "public/dangling/new/a.txt",
    "a.txt",
    "",
    "..",
    "//server.invalid/share/a.txt",
]


def outcome(body):
    result = body["result"]
    return result.get("isError", False), result["content"][0]["text"]


def files(folder):
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*"))


@pytest.mark.parametrize("path", OUTSIDE)
def test_paths_outside_the_folder_are_refused(notes, path):
    before = files(notes)

    # as the model may send it: relative, or absolute
    for given in {path, str(notes / path)}:
        for body in (
            call("readfile", path=given),
            call("writefile", path=given, content="x"),
        ):
            failed, text = outcome(body)
            assert failed
            assert "is outside the allowed folders" in text
            assert str(notes / "public") in text  # tells the model where to look
    assert files(notes) == before
    assert (notes / "public-secrets" / "a.txt").read_text() == "public-secrets"


def test_dotdot_behind_a_link_goes_where_the_system_goes(notes):
    """Windows drops `out/..` before it follows links; elsewhere the link comes
    first, and `..` is the folder around its target."""

    (notes / "a.txt").write_text("not allowed")
    failed, text = outcome(call("readfile", path="public/out/../a.txt"))
    if sys.platform == "win32":
        assert (failed, text) == (False, "public")
    else:
        assert failed
        assert "is outside the allowed folders" in text


def test_paths_inside_the_folder_work(notes):
    for path in ("public/a.txt", "public/x/../a.txt", str(notes / "public" / "a.txt")):
        assert outcome(call("readfile", path=path)) == (False, "public")

    failed, _ = outcome(call("writefile", path="public/new/b.txt", content="b"))
    assert not failed
    assert (notes / "public" / "new" / "b.txt").read_text() == "b"


@pytest.mark.parametrize("path", [5, True, ["public/a.txt"], "public/a\0.txt"])
def test_odd_path_values_are_tool_errors(notes, path):
    assert outcome(call("readfile", path=path))[0]


def test_each_permission_has_its_own_folders(notes):
    (notes / "drafts").mkdir()
    registry.allow(["read=public", "read=drafts", "write=drafts"])

    assert not outcome(call("writefile", path="drafts/a.txt", content="d"))[0]
    assert outcome(call("readfile", path="drafts/a.txt")) == (False, "d")
    assert outcome(call("readfile", path="public/a.txt")) == (False, "public")
    assert outcome(call("writefile", path="public/a.txt", content="x"))[0]


def test_without_a_folder_any_file_is_allowed(notes):
    registry.allow(["read"])
    text = outcome(call("readfile", path="public/out/a.txt"))
    assert text == (False, "public-secrets")


def test_the_folder_does_not_move_with_the_working_directory(notes, monkeypatch):
    monkeypatch.chdir(notes / "public-secrets")
    assert outcome(call("readfile", path="a.txt"))[0]
    assert not outcome(call("readfile", path="../public/a.txt"))[0]


def test_an_allowed_folder_may_itself_be_a_link(notes):
    registry.allow(["read=public/out"])
    assert outcome(call("readfile", path="public/out/a.txt")) == (
        False,
        "public-secrets",
    )


def test_an_allowed_folder_may_have_a_comma_in_its_name(notes):
    (notes / "a,b").mkdir()
    registry.allow(["read=a,b", "write=a,b"])
    assert not outcome(call("writefile", path="a,b/c.txt", content="c"))[0]
    assert outcome(call("readfile", path="a,b/c.txt")) == (False, "c")


def test_home_folder_is_expanded(notes, monkeypatch):
    monkeypatch.setenv("HOME", str(notes))
    monkeypatch.setenv("USERPROFILE", str(notes))
    registry.allow(["read=~/public"])
    assert not outcome(call("readfile", path="public/a.txt"))[0]


def test_paths_reach_the_tool_as_path_objects_and_defaults_are_checked(notes):
    seen = []

    @tool(needs="read")
    def look(
        folder: Path = Path("."),
        extra: Annotated[Path | None, "Another one"] = None,
    ) -> str:
        seen.append((folder, extra))
        return ""

    registry.allow(["read=public"])
    assert outcome(call("look"))[0]  # the default is outside
    assert outcome(call("look", folder="public", extra=".."))[0]
    assert seen == []

    assert not outcome(call("look", folder="public", extra=None))[0]
    assert not outcome(call("look", folder="public", extra="public/a.txt"))[0]
    public = notes / "public"
    assert seen == [(public, None), (public, public / "a.txt")]


@dataclasses.dataclass
class Job:
    file: Path


class Options(TypedDict):
    output: NotRequired[Path | None]


@pytest.mark.parametrize(
    ("specs", "message"),
    [
        (["read="], "read= names no folder"),
        (["read=missing"], "read=missing: no such folder$"),
        (["read=public,gone"], "read=public,gone: no such folder; give each"),
        (["read=public,write"], "read=public,write: no such folder; give each"),
        (["read,write=missing"], "read,write=missing: name one permission at a time"),
        (["read=public/a.txt"], "read=public/a.txt: not a folder"),
        (["read", "read=public"], "read is allowed both with and without"),
        (["raed=public"], "unknown permission: raed"),
        (["=public"], "unknown permission: "),
        (["run=public"], "tool run has no Path parameter"),
        (["many=public"], "tool many can't check paths"),
        (["nested=public"], "tool nested can't check job, options"),
    ],
)
def test_limits_that_cannot_be_kept_are_refused(notes, specs, message):
    @tool(needs="run")
    def run(command: str) -> str:
        return command

    @tool(needs="many")
    def many(first: Path, paths: list[Path]) -> str:
        return ""

    @tool(needs="nested")
    def nested(first: Path, job: Job, options: list[Options]) -> str:
        return ""

    with pytest.raises(permissions.InvalidPermissionError, match=message):
        registry.allow(specs)
    assert names() == ["readfile", "writefile"]  # as before


def test_startup_log_shows_the_folder(notes, caplog):
    with caplog.at_level(logging.INFO):
        registry.allow(["read=public"])
    assert f"tool on:  readfile (needs read, only in {notes / 'public'})" in caplog.text
