import json
import logging

from starlette.websockets import WebSocket

from molu import server

logger = logging.getLogger(__name__)


async def mcp_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    logger.info("ws connection accepted from %s", websocket.client)

    try:
        async for raw in websocket.iter_text():
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                logger.warning("ws parse error from %s", websocket.client)
                await websocket.send_text(json.dumps(server.parse_error().body))
                continue

            reply = await server.dispatch(message)
            if reply is not None:
                await websocket.send_text(json.dumps(reply.body))

    except Exception as e:
        logger.exception("ws unexpected error: %s", e)
