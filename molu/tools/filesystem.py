from pathlib import Path

from molu import tool


@tool(needs="read", annotations={"readOnlyHint": True})
def readfile(path: str) -> str:
    """Read the contents of a text file.

    Args:
        path: Absolute or relative path to the file
    """

    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"{path} does not exist or is not a file")
    return p.read_text()


@tool(
    needs="write",
    annotations={"destructiveHint": True, "idempotentHint": True},
)
def writefile(path: str, content: str) -> str:
    """Write content to a text file, creating it and its folders if needed.

    Args:
        path: Path to the file to write
        content: Content to write into the file
    """

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    return f"Wrote {len(content)} characters to {path}"
