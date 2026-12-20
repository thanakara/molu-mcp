import subprocess

from molu.registry import tool


@tool(
    description="Runs a shell command and returns its output",
    input_schema={
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "The shell command to run",
            }
        },
        "required": ["command"],
    },
    isolate=True,
)
def shell(command: str) -> str:
    try:
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError as e:
        stderr = e.stderr if isinstance(e.stderr, str) else ""  # HACK
        return f"Error:\n{stderr.strip()}"
