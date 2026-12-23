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

Write your own tools, resources and prompts as plain Python functions, and serve them on
localhost: from a project you already have, or from a clone of this repository.

molu speaks MCP `2026-07-28` and, for clients that still open with `initialize`, the
older versions back to `2024-11-05`. It picks the protocol per request and keeps no
sessions.

It serves over **stdio**, where the client starts molu itself, and over
**Streamable HTTP**, where clients connect to a running server.

## Quickstart

You need [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer.

### In your own project

Add molu to the project:

```bash
uv add git+https://github.com/thanakara/molu-mcp --tag v0.4.0
```

Make a folder for your plugins, for example `mcp/`, with a first tool in `mcp/hello.py`:

```python
from molu import tool


@tool
def hello(name: str) -> str:
    """Say hello to someone."""
    return f"Hello, {name}!"
```

Name the folder in a [settings file](#settings-file), `molu.toml`:

```toml
plugins = "mcp"
```

Then start the server:

```bash
uv run molu --settings molu.toml
```

Your plugins can import the project's own packages. Commit `mcp/` and `molu.toml` with the
project; `uv sync` gives everyone the same version of molu. To upgrade, run `uv add` again
with a newer tag.

### As its own server

If your tools don't belong to a project, clone molu and put them in its `plugins/` folder:

```bash
git clone https://github.com/thanakara/molu-mcp
cd molu-mcp
uv run molu
```

[`plugins/example.py`](plugins/example.py) has a tool, a resource and a prompt to start
from; delete it when you no longer need it.

## Connecting a client

### stdio

Tell your MCP client how to start molu. For Claude Code:

```bash
claude mcp add molu -- uv run --directory /path/to/my-project molu --stdio --settings molu.toml
```

For a clone, use its folder and leave out `--settings molu.toml`.

Other clients take the same command in their JSON configuration:

```json
{
  "mcpServers": {
    "molu": {
      "command": "uv",
      "args": [
        "run", "--directory", "/path/to/my-project",
        "molu", "--stdio", "--settings", "molu.toml"
      ]
    }
  }
}
```

Logs go to stderr. Tools can `print()` freely: anything they or their child processes
print also goes to stderr, never into the protocol.

### Streamable HTTP

Without `--stdio`, molu serves HTTP:

```bash
uv run molu --settings molu.toml
```

Then connect with the [MCP Inspector](https://github.com/modelcontextprotocol/inspector):

```bash
npx @modelcontextprotocol/inspector
# Streamable HTTP → http://127.0.0.1:8000/mcp
```

Only this machine can connect, because the server listens on `127.0.0.1`. Requests from web
pages that aren't served from localhost are refused too, so a website you visit can't reach
your tools through the browser. Your own pages on localhost can't call molu directly
either, because it doesn't support CORS yet: call it from the page's backend instead.

`--port` picks another port. `--host 0.0.0.0` lets other machines connect, but molu has no
authentication: only use it, for example in a container, if you trust everyone who can
reach it.

## Adding a tool

Create a `.py` file in your plugins folder and decorate a function. For example, `dice.py`:

```python
import random

from molu import tool


@tool
def roll(sides: int, count: int = 1) -> list[int]:
    """Roll one or more dice.

    Args:
        sides: Number of sides on each die
        count: How many dice to roll
    """
    return [random.randint(1, sides) for _ in range(count)]
```

Restart the server and the tool is there.

- Every `.py` file directly in the plugins folder is loaded at startup, in order of name.
- Files that start with `_` are not loaded. Share code through them:
  `from plugins._helpers import ...`, whatever the folder itself is called. Subfolders are
  not loaded either, only imported.
- If a file fails to load, the server doesn't start and shows the error.
- Add the packages your plugins use with `uv add`.

### Choosing the plugins folder

molu loads the folder that `plugins` names in the [settings file](#settings-file), or that
you name on the command line:

```bash
uv run molu --plugins ~/my-project/mcp
```

It replaces the `plugins/` folder of a clone. If it doesn't exist, the server doesn't
start. After `--plugins`, a relative folder starts where the server runs; in the settings
file, it starts at the file.

### How a tool is described

The tool's name, description and input schema all come from the function: its name,
its docstring and its type hints. Raise an exception to report an error to the model.
Return a dict, `TypedDict`, dataclass or other non-`str` type to get structured output
with an `outputSchema`.

Arguments arrive as the types you wrote: `day: date` is a `date`, and a dataclass
parameter is an instance of it. If the model sends something that doesn't fit, it gets an
error that names the argument, and the tool doesn't run.

A call fails after 30 seconds; change that with `@tool(timeout=5)`, or `timeout=None` to
wait forever. Prefer `async def` for tools that wait for something, such as a network
request: they stop when they time out or the client cancels. Python can't stop a regular
function, so that one keeps running in the background and only its result is dropped.

## Permissions

You write the tools, but the model picks their arguments, and a web page or file it has
just read can influence that choice. So a tool that could do harm says what it `needs`:

```python
@tool(needs="database")
def query(sql: str) -> list[dict[str, str]]:
    """Run a query."""
    ...
```

It stays off until you allow that permission when you start the server. Until then,
clients can neither see it nor call it. Repeat `--allow` for more than one:

```bash
uv run molu --allow database --allow read
```

Any lowercase name works. The [built-in tools](#built-in-tools) are off too until you allow
what they need. At startup, the log lists every tool, on or off, and your
resources and prompts.

### Folders

`--allow read` lets `readfile` open any file you can. Name a folder to allow only the
files in it, and repeat the option for more folders:

```bash
uv run molu --allow read=~/notes --allow read=./docs --allow write=./docs
```

Relative folders start where the server runs, so use full paths in a client's
configuration, or a [settings file](#settings-file). Paths that leave the folder through
`..` or a link are refused.

This works for your own tools too: type the parameter as `Path`. molu checks it before
the tool runs, and refuses to start if a tool behind that permission has no such parameter.

```python
@tool(needs="read")
def count_lines(file: Path) -> int:
    """Count the lines of a text file."""
    return len(file.read_text().splitlines())
```

> [!IMPORTANT]
> Permissions are switches, not a sandbox. molu checks the arguments a tool is given, not
> what the tool does with them, and an allowed tool runs with all the rights of your user
> account. In particular, `shell` can open any file, whatever the folder limits say. Run
> molu in a container if you allow `shell` or use tools you didn't write.
>
> A tool without `needs` is always on, and so are resources and prompts.

## Settings file

Options you always use can go in a TOML file, for example `molu.toml` in your project:

```toml
plugins = "mcp"
allow = ["shell", "read=./notes", "read=./docs"]
```

```bash
uv run molu --settings ~/my-project/molu.toml
```

- Relative folders start at the settings file, wherever the server runs. In Windows paths,
  write `/` instead of `\`.
- `--plugins` and `--allow` on the command line replace what the file says. They don't add
  to it.
- A setting that doesn't exist or a wrong value stops the server.
- molu never looks for the file by itself, so starting it in a folder you downloaded
  doesn't run that folder's code.

> [!WARNING]
> Keep `write` away from the folders that hold your settings and plugins. A model that can
> change them decides what the server does the next time it starts.

## Adding a resource or a prompt

These go in the plugins folder too, in the same file as your tools or in their own:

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

A resource's URI must look like `scheme://...`. With `{variables}` in it, it is a
template, and each variable is passed to the function as an argument:

- `{name}` is always a single name: values with a slash or `..` don't match. `{+path}`
  accepts anything, including `../`, so check it before you open a file with it.
- Values are converted to the parameter's type: with `page: int`, `book://7` passes the
  number 7, and `book://x` is not found. This works for `str`, `int`, `float`, `bool`,
  dates and times, `UUID`, `Literal` and enums. With any other type, molu doesn't start.

Return `str` for text, `bytes` for binary data, or anything JSON-compatible.

A prompt returns a `str`, a `Message` or a list of them. A message's role is `"user"` or
`"assistant"`; MCP has no others. To send one of your resources along, add an `Attachment`
with its URI, and molu puts in the contents:

```python
from molu import Attachment, Message, prompt


@prompt
def summarize(name: str) -> list[Message | Attachment]:
    """Summarize a note."""
    return [
        Message("user", "Summarize this note in one sentence."),
        Attachment("user", f"notes://{name}"),
    ]
```

A prompt's arguments are converted to their types too, and one that doesn't fit is an
error. Clients don't see the types, so describe the argument in the docstring, for example
as "a number from 1 to 10".

Resource and prompt functions may be `async def`.

> [!NOTE]
> Not every client shows resources and prompts to the model. Some agent frameworks, such as
> LangChain's MCP adapter, only pass on tools. If the model has to reach something by
> itself, offer it as a tool as well.

## Examples

What's in `plugins/` is live; `examples/` is there to copy from. Each file says how to run
it.

| File                                                                   | Shows                                                              |
| ---------------------------------------------------------------------- | ------------------------------------------------------------------ |
| [`plugins/example.py`](plugins/example.py)                             | The basics; already on                                             |
| [`examples/plugins/notes.py`](examples/plugins/notes.py)               | Folder permissions, a resource template, a prompt with messages    |
| [`examples/plugins/weather.py`](examples/plugins/weather.py)           | An async tool that calls an API, a timeout, structured output      |
| [`examples/clients/http_client.py`](examples/clients/http_client.py)   | MCP `2026-07-28` over HTTP, without an SDK                         |
| [`examples/clients/stdio_client.py`](examples/clients/stdio_client.py) | The same over stdio, starting molu itself                          |

In a clone:

```bash
cp examples/plugins/weather.py plugins/
uv run molu --allow network
```

## Built-in tools

These live in `molu/tools/` and are off until you allow what they need:

| Tool        | Description           | Needs     |
| ----------- | --------------------- | --------- |
| `shell`     | Run a shell command   | `shell`   |
| `fetch`     | Fetch a URL           | `network` |
| `readfile`  | Read a file from disk | `read`    |
| `writefile` | Write a file to disk  | `write`   |

`shell` runs commands in `cmd.exe` on Windows and in `/bin/sh` elsewhere, and tells the
model which one it is.

> [!WARNING]
> `--allow shell` lets the model run any command as you. Leave it out if you don't need it.

## Architecture

<p align="center">
  <img src=".github/assets/architecture.drawio.png" alt="molu architecture: transports → server.dispatch() → registry → runner">
</p>

| Module      | Role                                                                     |
| ----------- | ------------------------------------------------------------------------ |
| `cli`       | The `molu` command: options, then starts a transport                     |
| `registry`  | `@tool`, `@resource`, `@prompt`; metadata and schemas from functions     |
| `loader`    | Imports the built-in tools and every file in the plugins folder          |
| `settings`  | Reads the settings file                                                  |
| `schema`    | Type hints and docstrings to JSON Schema, and arguments to those types   |
| `runner`    | Runs functions off the event loop, with a timeout                        |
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
