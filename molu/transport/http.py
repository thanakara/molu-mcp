import json
import logging

from typing import Any
from collections.abc import Mapping, AsyncGenerator

from starlette import status
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse

from molu import server

logger = logging.getLogger(__name__)


def _sse_event(data: Mapping[str, Any]) -> str:
    """Format a dict as an SSE event string"""

    return f"data: {json.dumps(data)}\n\n"


async def _stream_response(response: Mapping[str, Any]) -> AsyncGenerator[str, None]:
    """Async Generator that yields a single SSE event, then closes"""

    yield _sse_event(response)


async def mcp(request: Request) -> JSONResponse | StreamingResponse:
    try:
        message: dict[str, Any] = await request.json()
    except Exception:
        logger.warning("http parse error from %s", request.client)

        return JSONResponse(
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": -32700,
                    "message": "Parse error",
                },
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    logger.info("http ← %s", message.get("method"))
    response = server.dispatch(message=message)

    if response is None:
        return JSONResponse(content={}, status_code=status.HTTP_202_ACCEPTED)

    if message.get("method") == "tools/call":
        logger.info("http → %s (SSE)", message.get("method"))

        return StreamingResponse(
            content=_stream_response(response=response),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Content-Type": "text/event-stream",  # explicit
            },
        )

    logger.info("http → %s", message.get("method"))

    return JSONResponse(content=response)
