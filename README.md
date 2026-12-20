<p align="center">
  <img src=".github/assets/logo.png" alt="molu" width="120">
</p>

<h1 align="center">molu</h1>

<p align="center">A minimal <a href="https://modelcontextprotocol.io">Model Context Protocol</a> server, built from scratch with no SDK.</p>

---

Clone it, register your own tools with a decorator, and serve them on localhost.

> **Status:** molu currently speaks MCP `2025-03-26` over **Streamable HTTP** and **WebSocket**.
> An upgrade to the current spec, `2026-07-28`, is in progress, together with resources and prompts.

## Quickstart

```bash
uv sync
python serve.py
```

Then connect with the [MCP Inspector](https://github.com/modelcontextprotocol/inspector):

```bash
npx @modelcontextprotocol/inspector
# Streamable HTTP → http://127.0.0.1:8000/mcp
# WebSocket       → ws://127.0.0.1:8000/ws
```

> [!WARNING]
> `serve.py` binds to `0.0.0.0`, and the built-in `shell` tool runs any command it is given.
> Use it only on a trusted network, or change `host` to `127.0.0.1`.

## Adding a tool

Decorate a function in `molu/tools/` and import its module in `molu/tools/__init__.py`:

```python
from molu.registry import tool


@tool(
    description="Greets someone by name",
    input_schema={
        "type": "object",
        "properties": {"name": {"type": "string", "description": "Who to greet"}},
        "required": ["name"],
    },
)
def greet(name: str) -> str:
    return f"Hello, {name}!"
```

The function name becomes the tool name. Pass `isolate=True` to run the tool in its own
subprocess with a timeout, so a hang or crash can't take the server down.

## Built-in tools

| Tool        | Description           | Isolated |
| ----------- | --------------------- | :------: |
| `shell`     | Run a shell command   |    ✓     |
| `fetch`     | Fetch a URL           |    ✓     |
| `readfile`  | Read a file from disk |          |
| `writefile` | Write a file to disk  |          |

## Architecture

<p align="center">
  <img src=".github/assets/architecture.drawio.png" alt="molu architecture: transports → server.dispatch() → registry → runner">
</p>

| Module      | Role                                                                     |
| ----------- | ------------------------------------------------------------------------ |
| `registry`  | `@tool` decorator; stores each tool's metadata and schema                |
| `runner`    | Executes a tool, inline or in an isolated subprocess with a timeout      |
| `server`    | Transport-agnostic JSON-RPC handling: parsed dict in, response dict out  |
| `transport` | Thin adapters that move bytes between the wire and `dispatch()`          |
| `app`       | Starlette app mounting `/mcp` (HTTP) and `/ws` (WebSocket)               |

Transports contain no protocol logic. Adding one means writing a small adapter that
calls `dispatch()`.

## Development

```bash
make test     # fast tests, then slow tests that start a real server
make lint     # ruff format check, ruff lint, mypy
make format   # auto-format and fix
make inspect  # start the server and the MCP Inspector
```
