"""The MCP protocol layer: one parsed JSON-RPC message in, one reply out.

Transport-agnostic and stateless. molu serves two protocol eras on the same
endpoint and picks one per request:

- Modern (2026-07-28): every request carries its protocol version and client
  capabilities in `params._meta`. There is no handshake; `server/discover`
  describes the server. Results carry `resultType` and, for lists and reads,
  cache hints.
- Legacy (2025-11-25 and older): the client opens with `initialize`, then sends
  plain requests. molu keeps no session, so any request without a modern
  `_meta` protocol version is served the legacy way.
"""

import base64
import logging
import binascii

from typing import Any, Final
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Awaitable

from molu import runner, content, registry, __version__

logger = logging.getLogger(__name__)

type JsonRpcId = str | int | None
type Json = dict[str, Any]

MODERN_VERSIONS: Final = ("2026-07-28",)
LEGACY_VERSIONS: Final = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SUPPORTED_VERSIONS: Final = MODERN_VERSIONS + LEGACY_VERSIONS

META_PROTOCOL_VERSION: Final = "io.modelcontextprotocol/protocolVersion"
META_CLIENT_CAPABILITIES: Final = "io.modelcontextprotocol/clientCapabilities"
META_SERVER_INFO: Final = "io.modelcontextprotocol/serverInfo"

SERVER_INFO: Final[Json] = {"name": "molu", "version": __version__}
CAPABILITIES: Final[Json] = {"tools": {}, "resources": {}, "prompts": {}}

PAGE_SIZE: Final = 100

# (ttlMs, cacheScope) for cacheable modern results. The registry never changes
# while the server runs, but user functions are free to; 0 means "always
# revalidate", which is correct for a server that is edited and restarted often.
CACHE_HINTS: Final = {
    "server/discover": (0, "public"),
    "tools/list": (0, "public"),
    "prompts/list": (0, "public"),
    "resources/list": (0, "public"),
    "resources/templates/list": (0, "public"),
    "resources/read": (0, "private"),
}


### Errors
PARSE_ERROR: Final = -32700
INVALID_REQUEST: Final = -32600
METHOD_NOT_FOUND: Final = -32601
INVALID_PARAMS: Final = -32602
INTERNAL_ERROR: Final = -32603
LEGACY_RESOURCE_NOT_FOUND: Final = -32002
HEADER_MISMATCH: Final = -32020
UNSUPPORTED_PROTOCOL_VERSION: Final = -32022

_HTTP_STATUS: Final = {
    PARSE_ERROR: 400,
    INVALID_REQUEST: 400,
    INVALID_PARAMS: 400,
    HEADER_MISMATCH: 400,
    UNSUPPORTED_PROTOCOL_VERSION: 400,
    METHOD_NOT_FOUND: 404,
    INTERNAL_ERROR: 500,
}


class McpError(Exception):
    """Raised by handlers to answer with a JSON-RPC error."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def to_dict(self) -> Json:
        error: Json = {"code": self.code, "message": self.message}
        if self.data is not None:
            error["data"] = self.data
        return error


@dataclass(frozen=True)
class Reply:
    """A JSON-RPC response and the HTTP status a transport should use for it."""

    body: Json
    status: int = 200


def _response(
    id: JsonRpcId, *, result: Json | None = None, error: Json | None = None
) -> Json:
    message: Json = {"jsonrpc": "2.0", "id": id}
    if error is not None:
        message["error"] = error
    else:
        message["result"] = result
    return message


def error_reply(id: JsonRpcId, error: McpError, *, modern: bool = True) -> Reply:
    """Modern requests get the status codes of the 2026-07-28 HTTP transport;
    legacy requests get 200 for everything except malformed messages."""

    if modern or error.code in (PARSE_ERROR, INVALID_REQUEST):
        status = _HTTP_STATUS.get(error.code, 400)
    else:
        status = 200
    return Reply(_response(id, error=error.to_dict()), status)


def parse_error() -> Reply:
    return error_reply(None, McpError(PARSE_ERROR, "Parse error"))


def unsupported_version(requested: str) -> McpError:
    return McpError(
        UNSUPPORTED_PROTOCOL_VERSION,
        "Unsupported protocol version",
        {"supported": list(SUPPORTED_VERSIONS), "requested": requested},
    )


def missing_meta(field: str) -> McpError:
    return McpError(INVALID_PARAMS, f"Missing _meta field {field}")


### Requests
@dataclass(frozen=True)
class Request:
    id: JsonRpcId
    method: str
    params: Mapping[str, Any]
    modern: bool


def modern_version(message: Any) -> str | None:
    """The `_meta` protocol version of a modern request, or None if legacy."""

    params = message.get("params") if isinstance(message, Mapping) else None
    if not isinstance(params, Mapping):
        return None
    meta = params.get("_meta")
    if not isinstance(meta, Mapping):
        return None
    version = meta.get(META_PROTOCOL_VERSION)
    return version if isinstance(version, str) else None


def _check_modern(params: Mapping[str, Any], version: str) -> None:
    if version not in MODERN_VERSIONS:
        raise unsupported_version(version)
    capabilities = params["_meta"].get(META_CLIENT_CAPABILITIES)
    if not isinstance(capabilities, Mapping):
        raise missing_meta(META_CLIENT_CAPABILITIES)


def _string_param(params: Mapping[str, Any], key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str):
        raise McpError(INVALID_PARAMS, f"Missing or invalid parameter: {key}")
    return value


def _mapping_param(params: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = params.get(key) or {}
    if not isinstance(value, Mapping):
        raise McpError(INVALID_PARAMS, f"Parameter {key} must be an object")
    return value


### Pagination
def _encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(f"molu:{offset}".encode()).decode()


def _decode_cursor(cursor: Any) -> int:
    try:
        prefix, _, offset = base64.urlsafe_b64decode(cursor).decode().partition(":")
        if prefix != "molu" or not offset.isdigit():
            raise ValueError(cursor)
        return int(offset)
    except (TypeError, ValueError, binascii.Error):
        raise McpError(INVALID_PARAMS, "Invalid cursor") from None


def _page(key: str, items: list[Json], params: Mapping[str, Any]) -> Json:
    cursor = params.get("cursor")
    start = 0 if cursor is None else _decode_cursor(cursor)
    end = start + PAGE_SIZE
    result: Json = {key: items[start:end]}
    if end < len(items):
        result["nextCursor"] = _encode_cursor(end)
    return result


### Handlers
async def _initialize(request: Request) -> Json:
    requested = request.params.get("protocolVersion")
    version = requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0]
    return {
        "protocolVersion": version,
        "capabilities": CAPABILITIES,
        "serverInfo": SERVER_INFO,
    }


async def _discover(request: Request) -> Json:
    return {"supportedVersions": list(SUPPORTED_VERSIONS), "capabilities": CAPABILITIES}


async def _ping(request: Request) -> Json:
    return {}


async def _tools_list(request: Request) -> Json:
    tools = [entry.to_mcp_dict() for entry in registry.list_tools()]
    return _page("tools", tools, request.params)


async def _tools_call(request: Request) -> Json:
    name = _string_param(request.params, "name")
    arguments = _mapping_param(request.params, "arguments")

    entry = registry.get_tool(name)
    if entry is None:
        raise McpError(INVALID_PARAMS, f"Unknown tool: {name}")

    try:
        value = await runner.run(entry, arguments)
    except runner.ToolError as e:
        return content.error_result(str(e))
    return entry.to_result(value)


async def _resources_list(request: Request) -> Json:
    resources = [entry.to_mcp_dict() for entry in registry.list_resources()]
    return _page("resources", resources, request.params)


async def _resource_templates_list(request: Request) -> Json:
    templates = [entry.to_mcp_dict() for entry in registry.list_resource_templates()]
    return _page("resourceTemplates", templates, request.params)


async def _read(uri: str) -> list[Json] | None:
    """The contents of a resource, or None if there is none with this URI."""

    found = registry.find_resource(uri)
    if found is None:
        return None
    entry, variables = found
    return entry.to_contents(uri, await runner.call(entry.fn, variables))


async def _resources_read(request: Request) -> Json:
    uri = _string_param(request.params, "uri")
    try:
        contents = await _read(uri)
    except Exception as e:
        logger.exception("resource %s failed", uri)
        raise McpError(INTERNAL_ERROR, runner.describe_error(e)) from e

    if contents is None:
        code = INVALID_PARAMS if request.modern else LEGACY_RESOURCE_NOT_FOUND
        raise McpError(code, "Resource not found", {"uri": uri})
    return {"contents": contents}


async def _prompts_list(request: Request) -> Json:
    prompts = [entry.to_mcp_dict() for entry in registry.list_prompts()]
    return _page("prompts", prompts, request.params)


async def _attach(attachment: content.Attachment) -> Json:
    # f"notes://{name}" easily gets a space, which a URI can't have
    uri = attachment.uri.replace(" ", "%20")
    try:
        contents = await _read(uri)
    except Exception as e:
        raise content.AttachmentError(f"{uri}: {runner.describe_error(e)}") from e
    if contents is None:
        raise content.AttachmentError(f"no resource has the URI {uri}")
    return attachment.to_message(contents[0])


async def _prompts_get(request: Request) -> Json:
    name = _string_param(request.params, "name")
    arguments = _mapping_param(request.params, "arguments")

    entry = registry.get_prompt(name)
    if entry is None:
        raise McpError(INVALID_PARAMS, f"Unknown prompt: {name}")
    try:
        runner.check_arguments(entry.fn, arguments)
        arguments = entry.convert(arguments)
    except (TypeError, ValueError) as e:
        raise McpError(INVALID_PARAMS, f"Invalid arguments: {e}") from None

    try:
        value = await runner.call(entry.fn, arguments)
        messages = entry.to_messages(
            [
                await _attach(item) if isinstance(item, content.Attachment) else item
                for item in content.prompt_items(value)
            ]
        )
    except Exception as e:
        logger.exception("prompt %s failed", name)
        raise McpError(INTERNAL_ERROR, runner.describe_error(e)) from e

    result: Json = {"messages": messages}
    if entry.description:
        result["description"] = entry.description
    return result


type Handler = Callable[[Request], Awaitable[Json]]

_HANDLERS: Final[dict[str, Handler]] = {
    "initialize": _initialize,
    "server/discover": _discover,
    "ping": _ping,
    "tools/list": _tools_list,
    "tools/call": _tools_call,
    "resources/list": _resources_list,
    "resources/templates/list": _resource_templates_list,
    "resources/read": _resources_read,
    "prompts/list": _prompts_list,
    "prompts/get": _prompts_get,
}


def _finish(request: Request, result: Json) -> Json:
    """Add the fields 2026-07-28 requires on every result. Legacy results are
    returned as they are."""

    if not request.modern:
        return result
    finished: Json = {"resultType": "complete", **result}
    finished["_meta"] = {**result.get("_meta", {}), META_SERVER_INFO: SERVER_INFO}
    if request.method in CACHE_HINTS:
        finished["ttlMs"], finished["cacheScope"] = CACHE_HINTS[request.method]
    return finished


### Entry point
async def dispatch(message: Any) -> Reply | None:
    """Handle one parsed JSON-RPC message.

    Returns None when no response is due: for notifications, and for responses
    the client sends (molu never sends requests, so there is nothing to match)."""

    if not isinstance(message, Mapping) or message.get("jsonrpc") != "2.0":
        return error_reply(None, McpError(INVALID_REQUEST, "Invalid request"))
    if "id" in message and isinstance(message.get("method"), str):
        return await _handle(message)

    if "id" not in message:  # a notification: nothing to answer
        logger.debug("notification %s", message.get("method"))
        return None
    if "result" in message or "error" in message:  # a response from the client
        return None
    return error_reply(message["id"], McpError(INVALID_REQUEST, "Invalid request"))


async def _handle(message: Mapping[str, Any]) -> Reply:
    id, method = message["id"], message["method"]
    params = message.get("params") or {}
    version = modern_version(message)
    modern = (
        version is not None
        and version not in LEGACY_VERSIONS
        and method != "initialize"
    )
    if method == "server/discover" and not modern:
        # modern-only method: a request without _meta is malformed, not legacy
        return error_reply(id, missing_meta(META_PROTOCOL_VERSION))

    try:
        if not isinstance(params, Mapping):
            raise McpError(INVALID_PARAMS, "params must be an object")
        if modern and version is not None:
            _check_modern(params, version)

        handler = _HANDLERS.get(method)
        if handler is None:
            raise McpError(METHOD_NOT_FOUND, f"Method not found: {method}")

        request = Request(id=id, method=method, params=params, modern=modern)
        result = await handler(request)
        return Reply(_response(id, result=_finish(request, result)))

    except McpError as e:
        return error_reply(id, e, modern=modern)
    except Exception as e:
        logger.exception("unhandled error in %s", method)
        return error_reply(
            id, McpError(INTERNAL_ERROR, runner.describe_error(e)), modern=modern
        )
