from starlette.routing import Route
from starlette.applications import Starlette

import molu.tools  # noqa: F401 — trigger @tool

from molu.transport.http import mcp

app = Starlette(
    routes=[
        Route(path="/mcp", endpoint=mcp, methods=["POST"]),
    ]
)
