from pathlib import Path

from molu.registry import tool


@tool(
    description="Reads the contents of a file",
    input_schema={
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Absolute or relative path to the file",
            }
        },
        "required": ["path"],
    },
)
def readfile(path: str) -> str:
    p = Path(path)

    if not p.exists():
        return f"Error: {path} does not exist"
    elif not p.is_file():
        return f"Error: {path} is not a file"
    return p.read_text()


@tool(
    description="Writes content to a file, creating it if it does not exist",
    input_schema={
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Path to the file to write",
            },
            "content": {
                "type": "string",
                "description": "Content to write into the file",
            },
        },
        "required": ["path", "content"],
    },
)
def writefile(path: str, content: str) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    return f"Written to {path} successfully"
