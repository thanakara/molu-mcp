import os
import sys
import locale
import signal
import asyncio
import contextlib
import subprocess

import anyio
import anyio.to_thread

from molu import tool

# The one asyncio.create_subprocess_shell() uses. The model has to know: `cat` and
# `ls` don't exist in cmd.exe.
_SHELL = "cmd.exe on Windows" if sys.platform == "win32" else "/bin/sh"


@tool(
    description=f"Run a command in {_SHELL} and return its standard output.",
    needs="shell",
    annotations={"destructiveHint": True, "openWorldHint": True},
)
async def shell(command: str) -> str:
    """Run a command in the system's shell and return its standard output.

    Args:
        command: The shell command to run
    """

    process = await asyncio.create_subprocess_shell(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,  # its own process group, see _kill_tree
    )
    try:
        stdout, stderr = await process.communicate()
    except BaseException:  # cancelled or timed out
        with anyio.move_on_after(5, shield=True):
            await anyio.to_thread.run_sync(_kill_tree, process)
            await process.wait()
        raise

    if process.returncode != 0:
        raise RuntimeError(
            f"command exited with code {process.returncode}\n{_text(stderr)}"
        )
    return _text(stdout)


def _text(output: bytes) -> str:
    text = output.decode(locale.getencoding(), errors="replace")
    return text.replace("\r\n", "\n").strip()


def _kill_tree(process: asyncio.subprocess.Process) -> None:
    """End the shell and the programs it started: killing only the shell would
    leave those running."""

    if sys.platform != "win32":
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    elif process.returncode is None:  # otherwise the id may belong to another process
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            capture_output=True,
            check=False,
        )
