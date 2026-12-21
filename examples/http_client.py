"""Talk to a running server. Start it first: `python serve.py --allow shell`"""

import json

from typing import Any
from collections.abc import Mapping

import httpx

from starlette import status

BASE_URL = "http://127.0.0.1:8000/mcp"


def send(client: httpx.Client, payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """Send JSONRPC message and return the parsed response"""

    response = client.post(BASE_URL, json=payload)

    if response.status_code == status.HTTP_202_ACCEPTED:
        return None  # notification acknowledged

    if "text/event-stream" in response.headers.get("content-type", ""):
        # SSE — strip "data: " prefix and parse
        raw = response.text.strip()

        return json.loads(raw.removeprefix("data: ").strip())

    return response.json()


def main() -> None:
    with httpx.Client() as client:
        # 1. initialize
        result = send(
            client,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {},
            },
        )
        print("initialize →", result)

        # 2. notifications/initialized — no resopsne
        result = send(
            client,
            {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
            },
        )
        print("notifications/initialized →", result)

        # 3. tools/list
        result = send(
            client,
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/list",
            },
        )
        print("tools/list →", result)

        # 4. tools/call — returns SSE
        result = send(
            client,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "shell",
                    "arguments": {
                        "command": "echo FOO",
                    },
                },
            },
        )
        print("tools/call →", result)


if __name__ == "__main__":
    main()
