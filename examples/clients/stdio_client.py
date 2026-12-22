"""Start molu and talk to it over stdin and stdout, in MCP 2026-07-28.

    uv run python examples/clients/stdio_client.py

This is what an MCP client does with the command in its configuration. Each message is
one line of JSON. molu's log goes to stderr, so it shows up between the output here."""

import sys
import json
import subprocess

from typing import Any
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
COMMAND = [sys.executable, "-m", "molu", "--stdio"]

# Sent with every request. Over stdio there are no headers to go with it.
META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientInfo": {"name": "stdio-example", "version": "1.0"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


class Client:
    def __init__(self, process: subprocess.Popen[str]) -> None:
        self.process = process
        self.last_id = 0

    def request(self, method: str, **params: Any) -> dict[str, Any]:
        """Send one request and return its result."""

        assert self.process.stdin and self.process.stdout  # both are pipes, see main()
        self.last_id += 1
        message = {
            "jsonrpc": "2.0",
            "id": self.last_id,
            "method": method,
            "params": {**params, "_meta": META},
        }
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

        # The next line is our reply, because we wait for each one. A client that sends
        # several requests at once must match replies by id: they can change order.
        reply = json.loads(self.process.stdout.readline())
        if "error" in reply:
            raise RuntimeError(f"{method}: {reply['error']['message']}")
        return reply["result"]


def main() -> None:
    # Leaving the block closes stdin, which tells molu to exit
    with subprocess.Popen(
        COMMAND,
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        encoding="utf-8",
    ) as process:
        client = Client(process)

        tools = client.request("tools/list")["tools"]
        print("tools:", ", ".join(tool["name"] for tool in tools))

        # roll_dice comes from plugins/example.py
        arguments = {"sides": 6, "count": 2}
        rolled = client.request("tools/call", name="roll_dice", arguments=arguments)
        print("tool: ", json.dumps(rolled["structuredContent"]))

        # A tool that fails still returns a result, marked with isError
        arguments = {"sides": 6, "count": 1000}
        failed = client.request("tools/call", name="roll_dice", arguments=arguments)
        print("error:", failed["isError"], failed["content"][0]["text"])


if __name__ == "__main__":
    main()
