"""The files in examples/: the plugins load and do what they say, and the clients
work against a real server."""

import sys
import asyncio
import subprocess

from pathlib import Path

import httpx
import pytest

from molu import loader, server, registry

ROOT = Path(__file__).parent.parent
EXAMPLES = ROOT / "examples"

# asyncio.run() needs a loopback socket pair on Windows; nothing else is allowed
pytestmark = [pytest.mark.enable_socket, pytest.mark.allow_hosts(["127.0.0.1"])]


def send(method, **params):
    message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return asyncio.run(server.dispatch(message)).body


def call(name, **arguments):
    return send("tools/call", name=name, arguments=arguments)["result"]


def text(result):
    return result["content"][0]["text"]


@pytest.fixture
def examples(plugins, tmp_path, monkeypatch):
    loader.load(EXAMPLES / "plugins")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes").mkdir()
    return tmp_path


def test_nothing_is_on_without_permission(examples):
    assert registry.list_tools() == []
    registry.allow(["read", "write", "network"])
    names = [entry.name for entry in registry.list_tools()]
    assert names == ["search_notes", "save_note", "weather"]


### notes.py
def test_notes(examples):
    registry.allow(["read=notes", "write=notes"])
    assert text(call("save_note", file="notes/food.md", text="Feta, ντομάτα"))
    assert text(call("save_note", file="notes/work.md", text="Ship it"))

    assert call("search_notes", text="ΝΤΟΜ")["structuredContent"] == {
        "result": ["food"]
    }
    names = send("resources/read", uri="notes://")["result"]["contents"][0]
    assert names["text"] == '["food", "work"]'
    note = send("resources/read", uri="notes://food")["result"]["contents"][0]
    assert (note["mimeType"], note["text"]) == ("text/markdown", "Feta, ντομάτα")

    arguments = {"name": "work", "goal": "longer"}
    prompt = send("prompts/get", name="improve_note", arguments=arguments)["result"]
    messages = [(m["role"], m["content"]["text"]) for m in prompt["messages"]]
    assert [role for role, _ in messages] == ["user", "assistant", "user"]
    assert "Ship it" in messages[0][1]
    assert "longer" in messages[2][1]


def test_notes_stay_in_their_folder(examples):
    registry.allow(["read=notes", "write=notes"])
    (examples / "secret.md").write_text("secret")

    for result in (
        call("save_note", file="secret.md", text="x"),
        call("search_notes", text="s", folder="."),
    ):
        assert result["isError"]
        assert "outside the allowed folders" in text(result)
    drive = Path.cwd().drive  # `C:secret` is a file in C:'s working directory
    for name in ("../secret", "..%2Fsecret", f"{drive}secret", "missing"):
        assert "error" in send("resources/read", uri=f"notes://{name}")

    assert "must be an .md file" in text(call("save_note", file="notes/a.py", text=""))
    assert (examples / "secret.md").read_text() == "secret"
    assert list((examples / "notes").iterdir()) == []


### weather.py
@pytest.fixture
def open_meteo(monkeypatch):
    """Answer like open-meteo.com, which only knows Athens."""

    def answer(request):
        params = request.url.params
        if request.url.host == "geocoding-api.open-meteo.com":
            athens = {
                "name": "Athens",
                "country": "Greece",
                "latitude": 37.98,
                "longitude": 23.73,
            }
            known = params["name"] == "Athens"
            return httpx.Response(200, json={"results": [athens]} if known else {})
        assert request.url.host == "api.open-meteo.com"
        assert (params["latitude"], params["longitude"]) == ("37.98", "23.73")
        current = {"temperature_2m": 31.5, "wind_speed_10m": 12.0}
        return httpx.Response(200, json={"current": current})

    real = httpx.AsyncClient
    transport = httpx.MockTransport(answer)
    monkeypatch.setattr(httpx, "AsyncClient", lambda: real(transport=transport))


def test_weather(examples, open_meteo):
    registry.allow(["network"])
    assert call("weather", city="Athens")["structuredContent"] == {
        "place": "Athens, Greece",
        "temperature_c": 31.5,
        "wind_kmh": 12.0,
    }
    failed = call("weather", city="Atlantis")
    assert failed["isError"]
    assert "no city called Atlantis" in text(failed)


def test_weather_schemas(examples):
    registry.allow(["network"])
    entry = registry.get_tool("weather").to_mcp_dict()
    assert entry["inputSchema"]["properties"]["city"] == {
        "type": "string",
        "description": "City name, for example Athens",
        "minLength": 2,
    }
    assert set(entry["outputSchema"]["required"]) == {
        "place",
        "temperature_c",
        "wind_kmh",
    }


### Clients
needs_example_plugin = pytest.mark.skipif(
    not (loader.PLUGINS / "example.py").exists(),
    reason="the clients call the tools of plugins/example.py",
)


def run_client(name, *argv):
    done = subprocess.run(
        [sys.executable, str(EXAMPLES / "clients" / name), *argv],
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert done.returncode == 0, done.stderr.decode()
    return done.stdout.decode()


@pytest.mark.slow
@needs_example_plugin
def test_http_client(socket_temp_enable, molu_server, server_port):
    output = run_client("http_client.py", f"http://127.0.0.1:{server_port}/mcp")
    assert "versions: 2026-07-28" in output
    assert "roll_dice" in output
    assert 'tool:     {"result": [' in output
    assert "resource: Each player rolls" in output
    assert "against Ana" in output


@pytest.mark.slow
@needs_example_plugin
def test_stdio_client():
    output = run_client("stdio_client.py")
    assert "roll_dice" in output
    assert 'tool:  {"result": [' in output
    assert "error: True ValueError: count must be between 1 and 100" in output
