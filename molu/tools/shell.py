import subprocess

from molu import tool


@tool(
    needs="shell",
    isolate=True,
    annotations={"destructiveHint": True, "openWorldHint": True},
)
def shell(command: str) -> str:
    """Run a shell command and return its standard output.

    Args:
        command: The shell command to run
    """

    result = subprocess.run(
        command,
        shell=True,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"command exited with code {result.returncode}\n{result.stderr.strip()}"
        )
    return result.stdout.strip()
