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
    monkeypatch.setattr(loader, "load", calls.append)
    monkeypatch.setattr(registry, "allow", lambda specs: calls.append(list(specs)))
    monkeypatch.setattr(
        cli.uvicorn,
        "run",
        lambda app, *, host, port: calls.append((host, port)),
    )
    monkeypatch.setattr(
        cli.stdio_transport,
        "run",
        lambda plugins, allow: calls.append(("stdio", plugins, list(allow))),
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
    assert started == [loader.PLUGINS, ["shell", "read=."], address]


def test_stdio(started):
    cli.main(["--stdio", "--allow", "shell"])
    assert started == [("stdio", loader.PLUGINS, ["shell"])]


@pytest.mark.parametrize("value", ["mine", "./mine", "other/../mine", "~/mine", None])
def test_plugins_folder(started, tmp_path, monkeypatch, value):
    """However it is written, both transports get the full path."""

    (tmp_path / "mine").mkdir()
    (tmp_path / "other").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    folder = (tmp_path / "mine").resolve()

    cli.main(["--plugins", value or str(folder)])
    cli.main(["--stdio", "--plugins", value or str(folder)])
    assert started == [folder, [], ("127.0.0.1", 8000), ("stdio", folder, [])]


@pytest.mark.parametrize(
    ("value", "error"),
    [
        ("missing", "no such folder: missing"),
        (__file__, f"not a folder: {__file__}"),
        ("", "names no folder"),
    ],
)
def test_a_wrong_plugins_folder_stops_the_server(started, capsys, value, error):
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--plugins", value])
    assert stopped.value.code == 2
    assert f"argument --plugins: {error}" in capsys.readouterr().err
    assert started == []


### --settings
@pytest.fixture
def project(tmp_path):
    (tmp_path / "mcp").mkdir()
    (tmp_path / "other").mkdir()
    (tmp_path / "molu.toml").write_text(
        'plugins = "mcp"\nallow = ["shell", "read=."]\n'
    )
    return tmp_path.resolve()


@pytest.mark.parametrize(
    ("argv", "plugins", "allow"),
    [
        ([], "mcp", ["shell", "read={project}"]),
        (["--plugins", "{project}/other"], "other", ["shell", "read={project}"]),
        (["--allow", "write"], "mcp", ["write"]),
    ],
)
def test_options_replace_the_settings(started, project, argv, plugins, allow):
    argv = [arg.format(project=project) for arg in argv]
    argv += ["--settings", str(project / "molu.toml")]
    allow = [spec.format(project=project) for spec in allow]

    cli.main(argv)
    cli.main(["--stdio", *argv])
    folder = project / plugins
    assert started == [folder, allow, ("127.0.0.1", 8000), ("stdio", folder, allow)]


def test_settings_in_the_home_folder(started, project, monkeypatch):
    monkeypatch.setenv("HOME", str(project))
    monkeypatch.setenv("USERPROFILE", str(project))
    cli.main(["--stdio", "--settings", "~/molu.toml"])
    assert started == [("stdio", project / "mcp", ["shell", f"read={project}"])]


def test_an_empty_settings_file_changes_nothing(started, tmp_path):
    (tmp_path / "molu.toml").write_text("")
    cli.main(["--stdio", "--settings", str(tmp_path / "molu.toml")])
    assert started == [("stdio", loader.PLUGINS, [])]


def test_settings_are_not_read_unless_named(started, project, monkeypatch):
    monkeypatch.chdir(project)
    cli.main(["--stdio"])
    assert started == [("stdio", loader.PLUGINS, [])]


def test_wrong_settings_stop_the_server(started, tmp_path, capsys):
    file = tmp_path / "molu.toml"
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--settings", str(file)])
    assert stopped.value.code == 2
    assert f"{file}: no such file" in capsys.readouterr().err
    assert started == []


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
