"""Streamable HTTP transport: POST /mcp, one JSON-RPC message per request.

Every response is plain JSON (`application/json`); molu sends no progress
notifications, so it never needs an SSE stream. Notifications get 202 with an
empty body. GET and DELETE are answered 405 by the router."""

import json
import logging

from starlette.requests import Request
from starlette.responses import Response, JSONResponse

from molu import server

logger = logging.getLogger(__name__)


async def mcp(request: Request) -> Response:
    try:
        message = json.loads(await request.body())
    except (json.JSONDecodeError, UnicodeDecodeError):
        logger.warning("http parse error from %s", request.client)
        error = server.parse_error()
        return JSONResponse(error.body, status_code=error.status)

    method = message.get("method") if isinstance(message, dict) else None
    logger.info("http ← %s", method)

    reply = await server.dispatch(message)
    if reply is None:
        return Response(status_code=202)

    logger.info("http → %s %s", method, reply.status)
    return JSONResponse(reply.body, status_code=reply.status)
