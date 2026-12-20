import json
import logging

from typing import Any

from starlette.websockets import WebSocket

from molu import server

logger = logging.getLogger(__name__)


async def mcp_ws(websocket: WebSocket) -> None:

    await websocket.accept()
    logger.info("ws connnection accepted from %s", websocket.client)

    try:
        async for raw in websocket.iter_text():
            try:
                message: dict[str, Any] = json.loads(raw)
            except json.JSONDecodeError:
                logger.warning("ws parse error from %s", websocket.client)
                await websocket.send_text(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {"code": -32700, "message": "Parse error"},
                        }
                    )
                )
                continue

            logger.info("ws ← %s", message.get("method"))
            response = server.dispatch(message=message)

            if response is None:
                continue  # notification - no response

            await websocket.send_text(json.dumps(response))
            logger.info("ws → %s", message.get("method"))

    except Exception as e:
        logger.exception("ws unexpected error: %s", e)
