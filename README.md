<p align="center">
  <img src=".github/assets/logo.png" alt="molu" width="120">
</p>

<h1 align="center">molu</h1>

<p align="center">A minimal <a href="https://modelcontextprotocol.io">Model Context Protocol</a> server, built from scratch with no SDK.</p>

<p align="center">
  <a href="https://github.com/thanakara/molu-mcp/actions/workflows/ci.yml"><img src="https://github.com/thanakara/molu-mcp/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.12%20%7C%203.13-blue" alt="Python 3.12 | 3.13">
  <img src="https://img.shields.io/badge/MCP-2026--07--28%20%7C%202025--11--25-lightgrey" alt="MCP 2026-07-28 | 2025-11-25">
</p>

---

Clone it, register your own tools, resources and prompts with decorators, and serve
them on localhost.

molu speaks MCP `2026-07-28` and, for clients that still open with `initialize`, the
older versions back to `2024-11-05`. It picks the protocol per request and keeps no
sessions.

It serves over **stdio**, where the client starts molu itself, and over
**Streamable HTTP**, where clients connect to a running server.

## Quickstart

```bash
uv sync
```

### stdio

Tell your MCP client how to start molu. For Claude Code:

```bash
claude mcp add molu -- uv run --directory /path/to/molu-mcp python serve.py --stdio
```

Other clients take the same command in their JSON configuration:

```json
{
  "mcpServers": {
    "molu": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/molu-mcp", "python", "serve.py", "--stdio"]
    }
  }
}
```

Logs go to stderr. Tools can `print()` freely: anything they or their child processes
print also goes to stderr, never into the protocol.

### Streamable HTTP

```bash
uv run python serve.py
```

Then connect with the [MCP Inspector](https://github.com/modelcontextprotocol/inspector):

```bash
npx @modelcontextprotocol/inspector
# Streamable HTTP → http://127.0.0.1:8000/mcp
```

Requests from web pages are refused unless the page itself is served from localhost,
so a website you visit can't reach your tools through the browser.

> [!WARNING]
> The built-in `shell` tool runs any command it is given, and molu has no authentication.
> `serve.py` therefore listens on `127.0.0.1`, so only this machine can connect. Change
> `host` only on a network you trust.

## Adding a tool

Decorate a function in `molu/tools/` and import its module in `molu/tools/__init__.py`:

```python
from molu import tool


@tool
def greet(name: str, excited: bool = False) -> str:
    """Greet someone by name.

    Args:
        name: Who to greet
        excited: End with an exclamation mark
    """
    return f"Hello, {name}{'!' if excited else '.'}"
```

The tool's name, description and input schema all come from the function: its name,
its docstring and its type hints. Raise an exception to report an error to the model.
Return a dict, `TypedDict`, dataclass or other non-`str` type to get structured output
with an `outputSchema`. Use `@tool(isolate=True)` to run each call in its own subprocess
with a timeout, so a hang or crash can't take the server down. Cancelling a
request also ends that subprocess.

## Adding a resource or a prompt

```python
from pathlib import Path

from molu import Message, prompt, resource


@resource("config://app")
def app_config() -> dict[str, str]:
    """The app's configuration."""
    return {"env": "dev"}


@resource("notes://{name}")
def note(name: str) -> str:
    """A note by name."""
    return Path(f"notes/{name}.md").read_text()


@prompt
def review(code: str, language: str = "python") -> list[Message]:
    """Ask for a code review."""
    return [Message("user", f"Review this {language} code:\n{code}")]
```

A resource with `{variables}` in its URI is a template: each variable is passed to the
function as an argument (`{+path}` may also contain `/`). Return `str` for text,
`bytes` for binary data, or anything JSON-compatible. A prompt returns a `str`, a
`Message` or a list of them. Any of these functions may be `async def`.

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
| `registry`  | `@tool`, `@resource`, `@prompt`; metadata and schemas from functions     |
| `schema`    | Type hints and docstrings to JSON Schema                                 |
| `runner`    | Runs functions off the event loop, or in a subprocess with a timeout     |
| `server`    | Transport-agnostic MCP protocol: parsed message in, reply out            |
| `transport` | Thin adapters that move bytes between the wire and `dispatch()`          |
| `app`       | Starlette app mounting `/mcp` (Streamable HTTP)                          |

Transports contain no protocol logic. Adding one means writing a small adapter that
calls `dispatch()`.

## Development

```bash
make test     # fast tests, then slow tests that start a real server
make lint     # ruff format check, ruff lint, mypy
make format   # auto-format and fix
make inspect  # start the server and the MCP Inspector
```
