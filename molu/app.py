from starlette.routing import Route, WebSocketRoute
from starlette.applications import Starlette

import molu.tools  # noqa: F401 — trigger @tool

from molu.transport.ws import mcp_ws
from molu.transport.http import mcp

app = Starlette(
    routes=[
        Route(path="/mcp", endpoint=mcp, methods=["POST"]),
        WebSocketRoute(path="/ws", endpoint=mcp_ws),
    ]
)
