"""The `molu` command: its options and what they start. What a real process does with
them is covered in test_stdio.py and test_loader.py."""

import logging

from importlib.metadata import entry_points

import pytest

from molu import cli, loader, registry, __version__


@pytest.fixture
def started(monkeypatch):
    """Record what would be started, instead of starting it."""

    calls = []
    monkeypatch.setattr(loader, "load", lambda: calls.append("load"))
    monkeypatch.setattr(registry, "allow", lambda specs: calls.append(list(specs)))
    monkeypatch.setattr(
        cli.uvicorn,
        "run",
        lambda app, *, host, port: calls.append((host, port)),
    )
    monkeypatch.setattr(
        cli.stdio_transport, "run", lambda allow: calls.append(("stdio", list(allow)))
    )
    return calls


def test_the_command_is_installed():
    (command,) = entry_points(group="console_scripts", name="molu")
    assert command.load() is cli.main


@pytest.mark.parametrize(
    ("argv", "address"),
    [
        ([], ("127.0.0.1", 8000)),
        (["--port", "9000"], ("127.0.0.1", 9000)),
        (["--port", "0"], ("127.0.0.1", 0)),
        (["--host", "0.0.0.0", "--port", "9000"], ("0.0.0.0", 9000)),
    ],
)
def test_http(started, argv, address):
    cli.main([*argv, "--allow", "shell", "--allow", "read=."])
    assert started == ["load", ["shell", "read=."], address]


def test_stdio(started):
    cli.main(["--stdio", "--allow", "shell"])
    assert started == [("stdio", ["shell"])]


@pytest.mark.parametrize("option", [["--host", "localhost"], ["--port", "0"]])
def test_stdio_has_no_address(started, capsys, option):
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--stdio", *option])
    assert stopped.value.code == 2
    assert "not for --stdio" in capsys.readouterr().err
    assert started == []


@pytest.mark.parametrize(
    ("host", "warns"),
    [("127.0.0.1", False), ("::1", False), ("0.0.0.0", True), ("", True)],
)
def test_warns_when_other_machines_can_connect(started, caplog, host, warns):
    with caplog.at_level(logging.WARNING):
        cli.main(["--host", host])
    assert ("anyone who can reach it" in caplog.text) is warns


def test_version(capsys):
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--version"])
    assert stopped.value.code == 0
    assert capsys.readouterr().out == f"molu {__version__}\n"
