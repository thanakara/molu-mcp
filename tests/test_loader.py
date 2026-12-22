"""Loading plugins: which files are imported, and what a broken one does."""

import sys
import subprocess

from pathlib import Path

import pytest

from molu import loader, registry

ROOT = Path(__file__).parent.parent

TOOL = """
from molu import tool

@tool
def {name}() -> str:
    return "{name}"
"""


@pytest.fixture
def plugins(tmp_path, monkeypatch):
    """An empty plugins folder, and nothing registered or imported from it yet."""

    monkeypatch.setattr(registry, "_STORE", registry._Store())
    before = {k: v for k, v in sys.modules.items() if k.split(".")[0] == "plugins"}
    for name in before:
        del sys.modules[name]
    folder = tmp_path / "plugins"
    folder.mkdir()
    yield folder
    for name in [k for k in sys.modules if k.split(".")[0] == "plugins"]:
        del sys.modules[name]
    sys.modules.update(before)


def names():
    return [entry.name for entry in registry.list_tools()]


def test_every_file_is_loaded_by_name(plugins):
    for name in ("b", "a", "with-dash"):
        tool = TOOL.format(name=name.replace("-", "_"))
        (plugins / f"{name}.py").write_text(tool)
    (plugins / "notes.txt").write_text("not python")
    (plugins / "folder").mkdir()
    (plugins / "folder" / "c.py").write_text(TOOL.format(name="c"))

    loader.load(plugins)
    assert names() == ["a", "b", "with_dash"]


def test_resources_and_prompts_are_loaded_too(plugins):
    (plugins / "a.py").write_text(
        "from molu import prompt, resource\n"
        "@resource('a://b')\n"
        "def b() -> str: return ''\n"
        "@prompt\n"
        "def c() -> str: return ''\n"
    )
    loader.load(plugins)
    assert [r.uri for r in registry.list_resources()] == ["a://b"]
    assert [p.name for p in registry.list_prompts()] == ["c"]


@pytest.mark.parametrize(
    "line", ["from plugins._shared import NAME", "from ._shared import NAME"]
)
def test_underscore_files_are_only_for_importing(plugins, line):
    (plugins / "_unused.py").write_text("raise RuntimeError")
    (plugins / "_shared.py").write_text("NAME = 'shared'")
    (plugins / "a.py").write_text(
        f"from molu import tool\n{line}\n@tool(name=NAME)\ndef a() -> str: return ''\n"
    )
    loader.load(plugins)
    assert names() == ["shared"]


def test_plugins_is_this_folder_even_if_such_a_package_exists(
    plugins, tmp_path, monkeypatch
):
    installed = tmp_path / "site" / "plugins"
    installed.mkdir(parents=True)
    (installed / "__init__.py").write_text("raise RuntimeError('wrong one')")
    monkeypatch.syspath_prepend(installed.parent)

    (plugins / "a.py").write_text(TOOL.format(name="a"))
    loader.load(plugins)
    assert names() == ["a"]


@pytest.mark.parametrize("exists", [True, False])
def test_no_plugins_is_fine(plugins, exists):
    if not exists:
        plugins.rmdir()
    loader.load(plugins)
    assert names() == []


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("x = 1\ndef broken(:\n", "SyntaxError"),
        ("x = 1\nimport no_such_module\n", "ModuleNotFoundError"),
        ("x = 1\n1 / 0\n", "ZeroDivisionError"),
        ("x = 1\nraise SystemExit(0)\n", "SystemExit"),
        (
            "from molu import tool\n@tool(name='a')\ndef again() -> str: return ''\n",
            "tool 'a' is already registered",
        ),
    ],
)
def test_a_broken_plugin_is_named_with_its_line(plugins, code, error):
    (plugins / "a.py").write_text(TOOL.format(name="a"))
    (plugins / "broken.py").write_text(code)

    with pytest.raises(loader.PluginError) as raised:
        loader.load(plugins)
    message = str(raised.value)
    assert message.startswith(f"can't load {plugins / 'broken.py'}\n")
    assert "line 2" in message
    assert error in message
    assert "importlib" not in message  # only the user's part of the traceback
    assert "loader.py" not in message


### The real process
SERVE = """
import sys
from pathlib import Path
from molu import loader

folder = Path(sys.argv.pop(1))
load = loader.load
loader.load = lambda: load(folder)

import serve
serve.main()
"""


def serve(folder, *argv):
    return subprocess.run(
        [sys.executable, "-c", SERVE, str(folder), *argv],
        cwd=ROOT,
        input=b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n',
        capture_output=True,
        timeout=20,
        check=False,
    )


@pytest.mark.slow
def test_a_plugin_that_prints_does_not_reach_the_protocol(plugins):
    (plugins / "a.py").write_text("print('from plugin')\n" + TOOL.format(name="a"))
    done = serve(plugins, "--stdio")

    assert done.returncode == 0
    assert done.stdout.count(b"\n") == 1
    assert b'"name":"a"' in done.stdout
    assert b"from plugin" in done.stderr
    assert b"tool on:  a (declares no needs)" in done.stderr


@pytest.mark.slow
@pytest.mark.parametrize("transport", [["--stdio"], []], ids=["stdio", "http"])
def test_a_broken_plugin_stops_the_server(plugins, transport):
    (plugins / "broken.py").write_text("1 / 0\n")
    done = serve(plugins, *transport)

    assert done.returncode == 1
    assert done.stdout == b""
    log = done.stderr.decode("utf-8")
    assert f"can't load {plugins / 'broken.py'}" in log
    assert "ZeroDivisionError" in log


@pytest.mark.slow
def test_a_plugin_can_be_allowed(plugins):
    """`--allow` knows the permissions of plugins, so they load before it."""

    code = TOOL.format(name="a").replace("@tool", "@tool(needs='database')")
    (plugins / "a.py").write_text(code)

    assert b'"tools":[]' in serve(plugins, "--stdio").stdout
    allowed = serve(plugins, "--stdio", "--allow", "database")
    assert b'"name":"a"' in allowed.stdout
