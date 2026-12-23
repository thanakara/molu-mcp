"""Execute user functions without blocking the server.

`async def` functions are awaited; regular functions run in a worker thread. Only
the first kind can be stopped: Python has no way to end a thread. When a regular
function is cancelled or times out, it runs to its end in the background and its
result is dropped."""

import inspect
import functools

from typing import Any
from collections.abc import Mapping, Callable

import anyio
import anyio.to_thread

from molu import registry


class ToolError(Exception):
    """A tool failed. The message is reported to the model as a tool error."""


def describe_error(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"


def check_arguments(fn: Callable[..., Any], kwargs: Mapping[str, Any]) -> None:
    """Raise TypeError if `kwargs` do not fit the signature of `fn`."""

    inspect.signature(fn).bind(**kwargs)


async def call(fn: Callable[..., Any], kwargs: Mapping[str, Any]) -> Any:
    """Await `fn(**kwargs)` if it is async, otherwise run it in a worker thread."""

    if inspect.iscoroutinefunction(fn):
        return await fn(**kwargs)
    return await anyio.to_thread.run_sync(
        functools.partial(fn, **kwargs), abandon_on_cancel=True
    )


async def run(entry: registry.ToolEntry, kwargs: Mapping[str, Any]) -> Any:
    """Execute a tool and return its raw value. Raises ToolError on failure, also
    when it takes longer than the tool's timeout."""

    try:
        check_arguments(entry.fn, kwargs)
        kwargs = entry.convert(kwargs)
    except (TypeError, ValueError) as e:
        raise ToolError(f"invalid arguments: {e}") from None

    with anyio.move_on_after(entry.timeout):
        try:
            if entry.path_params:  # follows links, which reads the disk
                paths = {"entry": entry, "kwargs": kwargs}
                kwargs = await call(registry.resolve_paths, paths)
            return await call(entry.fn, kwargs)
        except Exception as e:
            raise ToolError(describe_error(e)) from e
    raise ToolError(f"tool `{entry.name}` timed out after {entry.timeout:g}s")
