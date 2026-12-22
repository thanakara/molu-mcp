"""Talk to a running molu over HTTP, in MCP 2026-07-28 and without an SDK.

    uv run molu                                      # in one terminal
    uv run python examples/clients/http_client.py    # in another

There is no handshake and no session: every request says who is asking and which
protocol version it uses. Pass a URL to use another address."""

import sys
import json

from typing import Any

import httpx

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000/mcp"
VERSION = "2026-07-28"

# Sent with every request
META = {
    "io.modelcontextprotocol/protocolVersion": VERSION,
    "io.modelcontextprotocol/clientInfo": {"name": "http-example", "version": "1.0"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


def request(client: httpx.Client, method: str, **params: Any) -> dict[str, Any]:
    """Send one request and return its result."""

    # Headers repeat parts of the body, so that proxies don't have to parse it. molu
    # refuses a request when the two differ.
    headers = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": VERSION,
        "Mcp-Method": method,
    }
    if name := params.get("name") or params.get("uri"):
        headers["Mcp-Name"] = name  # not plain ASCII? The spec wants it in Base64

    body = {
        "jsonrpc": "2.0",
        "id": 1,  # only has to be unique among the requests on one connection
        "method": method,
        "params": {**params, "_meta": META},
    }
    reply = client.post(URL, json=body, headers=headers).json()
    if "error" in reply:
        raise RuntimeError(f"{method}: {reply['error']['message']}")
    return reply["result"]


def main() -> None:
    with httpx.Client() as client:
        server = request(client, "server/discover")
        print("versions:", ", ".join(server["supportedVersions"]))

        tools = request(client, "tools/list")["tools"]
        print("tools:   ", ", ".join(tool["name"] for tool in tools))

        # These three come from plugins/example.py
        arguments = {"sides": 6, "count": 2}
        rolled = request(client, "tools/call", name="roll_dice", arguments=arguments)
        print("tool:    ", json.dumps(rolled["structuredContent"]))

        rules = request(client, "resources/read", uri="dice://rules")
        print("resource:", rules["contents"][0]["text"])

        play = request(client, "prompts/get", name="play", arguments={"player": "Ana"})
        print("prompt:  ", play["messages"][0]["content"]["text"])


if __name__ == "__main__":
    main()
