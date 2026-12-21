"""Streamable HTTP transport: POST /mcp, one JSON-RPC message per request.

Every response is plain JSON (`application/json`); molu sends no progress
notifications, so it never needs an SSE stream. Notifications get 202 with an
empty body. GET and DELETE are answered 405 by the router.

Modern (2026-07-28) requests repeat parts of the body in headers, so that proxies
can route them without parsing JSON. The two must agree, or a proxy and molu
would act on different requests. Legacy requests only have a version header.

A modern client cancels a request by disconnecting. A legacy client's request runs
to its end even if the connection is lost."""

import json
import base64
import logging
import binascii

from typing import Any, Final
from urllib.parse import urlsplit
from collections.abc import Mapping

import anyio

from starlette.types import Send, Scope, ASGIApp, Receive
from starlette.requests import Request
from starlette.responses import Response, JSONResponse
from starlette.datastructures import Headers

from molu import server

logger = logging.getLogger(__name__)

LOCAL_HOSTS: Final = ("localhost", "127.0.0.1", "::1")

# The body parameter that `Mcp-Name` repeats
_NAME_PARAM: Final = {
    "tools/call": "name",
    "prompts/get": "name",
    "resources/read": "uri",
}

_BASE64_PREFIX: Final = "=?base64?"
_BASE64_SUFFIX: Final = "?="


### Origin
def _is_local_origin(origin: str) -> bool:
    try:
        url = urlsplit(origin)
        return url.scheme in ("http", "https") and url.hostname in LOCAL_HOSTS
    except ValueError:
        return False


class LocalOriginMiddleware:
    """Refuse requests sent by web pages that are not served from this machine.

    Browsers always send `Origin` with a POST, so this keeps a website the user
    visits from calling their tools, also through DNS rebinding. Other clients
    send no `Origin` and are let through."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            for origin in Headers(scope=scope).getlist("origin"):
                if not _is_local_origin(origin):
                    logger.warning("http refused origin %r", origin)
                    error = server.McpError(
                        server.INVALID_REQUEST, "Origin not allowed"
                    )
                    body = {"jsonrpc": "2.0", "error": error.to_dict()}
                    await JSONResponse(body, status_code=403)(scope, receive, send)
                    return
        await self.app(scope, receive, send)


### Headers
def _mismatch(reason: str) -> server.McpError:
    return server.McpError(server.HEADER_MISMATCH, f"Header mismatch: {reason}")


def _header(headers: Headers, name: str) -> str | None:
    values = headers.getlist(name)
    if len(values) > 1:
        raise _mismatch(f"{name} was sent more than once")
    return values[0] if values else None


def _decode(name: str, value: str) -> str:
    """Undo the `=?base64?...?=` form clients use for values that are not safe
    in a header, such as non-ASCII ones."""

    if value.startswith(_BASE64_PREFIX) and value.endswith(_BASE64_SUFFIX):
        encoded = value.removeprefix(_BASE64_PREFIX).removesuffix(_BASE64_SUFFIX)
        try:
            return base64.b64decode(encoded, validate=True).decode()
        except (binascii.Error, ValueError):
            raise _mismatch(f"{name} is not valid Base64") from None
    if not (value.isascii() and value.isprintable()):
        raise _mismatch(f"{name} contains invalid characters")
    return value


def _expect(name: str, value: str | None, expected: str) -> None:
    if value is None:
        raise _mismatch(f"{name} is missing")
    if value != expected:
        raise _mismatch(
            f"{name} header value {value!r} does not match body value {expected!r}"
        )


def check_headers(headers: Headers, message: Any) -> None:
    """Raise McpError if the headers don't fit the message. Malformed messages
    pass: `server.dispatch` has the right error for them."""

    if not isinstance(message, Mapping) or message.get("method") == "initialize":
        return
    method = message.get("method")
    is_request = "id" in message and isinstance(method, str)

    version = _header(headers, "MCP-Protocol-Version")
    claimed = server.modern_version(message) if is_request else None
    # a legacy client may leave the header out
    if claimed is not None and not (
        version is None and claimed in server.LEGACY_VERSIONS
    ):
        _expect("MCP-Protocol-Version", version, claimed)
    if version is not None and version not in server.SUPPORTED_VERSIONS:
        raise server.unsupported_version(version)

    # the spec defines no further headers for notifications
    if not is_request or version not in server.MODERN_VERSIONS:
        return
    if claimed is None:
        raise server.missing_meta(server.META_PROTOCOL_VERSION)
    _expect("Mcp-Method", _header(headers, "Mcp-Method"), str(method))

    if method in _NAME_PARAM:
        expected = message["params"].get(_NAME_PARAM[method])
        if isinstance(expected, str):
            name = _header(headers, "Mcp-Name")
            decoded = None if name is None else _decode("Mcp-Name", name)
            _expect("Mcp-Name", decoded, expected)


### Cancellation
async def _dispatch_until_disconnect(
    request: Request, message: Any
) -> server.Reply | None:
    """Like `server.dispatch`, but cancelled when the client disconnects. Returns
    None then: there is nobody left to answer."""

    reply: server.Reply | None = None
    async with anyio.create_task_group() as tasks:

        async def watch() -> None:
            # the body was read, so the only message left is the disconnect
            while (await request.receive())["type"] != "http.disconnect":
                pass
            logger.info("http client disconnected, request cancelled")
            tasks.cancel_scope.cancel()

        tasks.start_soon(watch)
        reply = await server.dispatch(message)
        tasks.cancel_scope.cancel()  # stop watching
    return reply


### Endpoint
async def mcp(request: Request) -> Response:
    try:
        message = json.loads(await request.body())
    except (json.JSONDecodeError, UnicodeDecodeError):
        logger.warning("http parse error from %s", request.client)
        error = server.parse_error()
        return JSONResponse(error.body, status_code=error.status)

    method = message.get("method") if isinstance(message, dict) else None
    logger.info("http ← %s", method)

    reply: server.Reply | None
    try:
        check_headers(request.headers, message)
    except server.McpError as e:
        logger.warning("http refused %s: %s", method, e)
        reply = server.error_reply(message.get("id"), e)
    else:
        if server.modern_version(message) in server.MODERN_VERSIONS:
            reply = await _dispatch_until_disconnect(request, message)
        else:
            reply = await server.dispatch(message)
    if reply is None:
        return Response(status_code=202)

    logger.info("http → %s %s", method, reply.status)
    return JSONResponse(reply.body, status_code=reply.status)
