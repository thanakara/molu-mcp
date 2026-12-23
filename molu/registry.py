"""The plugin registry: decorate a function and it becomes an MCP primitive.

    @tool        → tools/list, tools/call
    @resource    → resources/list, resources/templates/list, resources/read
    @prompt      → prompts/list, prompts/get

Names, descriptions and schemas are read from the function itself: its name,
its docstring and its type hints. Keyword arguments override any of them.

A tool can declare a permission it `needs`. It then stays off, as if it did not
exist, until whoever starts the server allows that permission. The permission can
be limited to folders; parameters typed as `Path` are then checked against them."""

import re
import inspect
import logging

from typing import Any, Final, TypedDict, overload
from dataclasses import field, dataclass
from urllib.parse import unquote
from collections.abc import Mapping, Callable, Iterable

from molu import schema, content, permissions
from molu.schema import Converter, JsonSchema

logger = logging.getLogger(__name__)

type Fn = Callable[..., Any]

DEFAULT_TIMEOUT: Final = 30.0  # seconds


class ToolAnnotations(TypedDict, total=False):
    """Behaviour hints for clients. Untrusted unless the client trusts the server."""

    readOnlyHint: bool
    destructiveHint: bool
    idempotentHint: bool
    openWorldHint: bool


def _describe(fn: Fn, description: str | None) -> str:
    if description is not None:
        return description
    summary, _ = schema.parse_docstring(inspect.getdoc(fn))
    return summary


def _base_dict(**fields: Any) -> dict[str, Any]:
    """Drop optional fields that are unset, so the wire format stays minimal."""

    return {k: v for k, v in fields.items() if v not in (None, "")}


### Tools
_TOOL_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_PERMISSION = re.compile(r"^[a-z][a-z0-9_-]*\Z")


@dataclass(frozen=True, kw_only=True)
class ToolEntry:
    name: str
    fn: Fn
    description: str
    input_schema: JsonSchema
    converters: Mapping[str, Converter]
    output_schema: JsonSchema | None = None
    wrap_output: bool = False
    title: str | None = None
    annotations: ToolAnnotations | None = None
    timeout: float | None = DEFAULT_TIMEOUT
    needs: str | None = None
    path_params: frozenset[str] = frozenset()
    path_containers: frozenset[str] = frozenset()

    def to_mcp_dict(self) -> dict[str, Any]:
        """Serialize to the MCP `Tool` shape for tools/list. Internal fields, such
        as `fn` and `needs`, are never exposed."""

        return _base_dict(
            name=self.name,
            title=self.title,
            description=self.description,
            inputSchema=self.input_schema,
            outputSchema=self.output_schema,
            annotations=self.annotations or None,
        )

    def convert(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """The arguments of a tools/call request, converted to the parameters' types.
        Raises ValueError for one that doesn't fit."""

        return schema.convert_arguments(self.converters, arguments)

    def to_result(self, value: Any) -> dict[str, Any]:
        """Build a tools/call result from the function's return value."""

        if self.output_schema is None:
            text = value if isinstance(value, str) else content.dumps(value)
            return {"content": [content.text_content("" if value is None else text)]}

        structured = content.to_jsonable(value)
        if self.wrap_output:
            structured = {"result": structured}
        return {
            "content": [content.text_content(content.dumps(structured))],
            "structuredContent": structured,
        }


### Resources
_TEMPLATE_VAR = re.compile(r"\{(\+?)(\w+)\}")
_URI = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s{}]*")


def _check_uri(uri: Any) -> None:
    """Refuse a URI that no client could read. `shop::/config` is a valid URI by the
    letter, but always a typo; hence the `//`."""

    if not isinstance(uri, str):
        raise TypeError("@resource needs a URI, such as @resource('config://app')")
    if not _URI.fullmatch(_TEMPLATE_VAR.sub("/", uri)):
        raise ValueError(
            f"resource URI {uri!r} must look like 'config://app' or "
            "'notes://{name}', without spaces"
        )


def _default_mime_type(fn: Fn) -> str:
    ret = schema.return_annotation(fn)
    if ret is bytes:
        return "application/octet-stream"
    if ret in (str, inspect.Parameter.empty):
        return "text/plain"
    return "application/json"


@dataclass(frozen=True, kw_only=True)
class ResourceEntry:
    """A resource with a fixed URI, read by calling `fn()`."""

    uri: str
    name: str
    fn: Fn
    description: str
    mime_type: str
    title: str | None = None

    def to_mcp_dict(self) -> dict[str, Any]:
        return _base_dict(
            uri=self.uri,
            name=self.name,
            title=self.title,
            description=self.description,
            mimeType=self.mime_type,
        )

    def to_contents(self, uri: str, value: Any) -> list[dict[str, Any]]:
        """Build resources/read `contents` from the function's return value."""

        return [content.resource_contents(uri, value, self.mime_type)]


@dataclass(frozen=True, kw_only=True)
class ResourceTemplateEntry(ResourceEntry):
    """A family of resources described by an RFC 6570 URI template.

    `{name}` matches one path segment, also after decoding: `%2F` and `..` don't
    match. `{+name}` matches anything.
    Each variable is converted to the type of the parameter of the same name and
    passed to `fn`. A value that can't be converted doesn't match."""

    pattern: re.Pattern[str]
    converters: Mapping[str, Converter]

    def to_mcp_dict(self) -> dict[str, Any]:
        return _base_dict(
            uriTemplate=self.uri,
            name=self.name,
            title=self.title,
            description=self.description,
            mimeType=self.mime_type,
        )

    def match(self, uri: str) -> dict[str, Any] | None:
        found = self.pattern.fullmatch(uri)
        if found is None:
            return None
        variables = {k: unquote(v) for k, v in found.groupdict().items()}
        for reserved, name in _TEMPLATE_VAR.findall(self.uri):
            if not reserved and not _is_segment(variables[name]):
                return None
        try:
            return schema.convert_arguments(self.converters, variables)
        except ValueError:
            return None


def _is_segment(value: str) -> bool:
    return value not in (".", "..") and not any(c in value for c in "/\\\0")


def _compile_template(uri_template: str, fn: Fn) -> re.Pattern[str]:
    parts: list[str] = []
    names: list[str] = []
    pos = 0
    for var in _TEMPLATE_VAR.finditer(uri_template):
        reserved, name = var.groups()
        parts.append(re.escape(uri_template[pos : var.start()]))
        parts.append(f"(?P<{name}>{'.+' if reserved else '[^/]+'})")
        names.append(name)
        pos = var.end()
    parts.append(re.escape(uri_template[pos:]))

    params = list(inspect.signature(fn).parameters)
    if sorted(names) != sorted(params):
        raise ValueError(
            f"{fn.__name__}(): parameters {params} must match the variables "
            f"{names} of URI template {uri_template!r}"
        )
    return re.compile("".join(parts))


### Prompts
@dataclass(frozen=True, kw_only=True)
class PromptEntry:
    name: str
    fn: Fn
    description: str
    arguments: list[dict[str, Any]]
    converters: Mapping[str, Converter]
    title: str | None = None

    def to_mcp_dict(self) -> dict[str, Any]:
        return _base_dict(
            name=self.name,
            title=self.title,
            description=self.description,
            arguments=self.arguments,
        )

    def convert(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """The arguments of a prompts/get request, converted to the parameters'
        types. Raises ValueError for one that doesn't fit."""

        return schema.convert_arguments(self.converters, arguments)

    def to_messages(self, value: Any) -> list[dict[str, Any]]:
        """Build prompts/get `messages` from the function's return value."""

        return content.prompt_messages(value)


def _prompt_arguments(fn: Fn) -> list[dict[str, Any]]:
    return [
        _base_dict(name=name, description=s.get("description"), required=required)
        for name, s, required in schema.parameters(fn)
    ]


### Storage
@dataclass
class _Store:
    tools: dict[str, ToolEntry] = field(default_factory=dict)
    resources: dict[str, ResourceEntry] = field(default_factory=dict)
    templates: dict[str, ResourceTemplateEntry] = field(default_factory=dict)
    prompts: dict[str, PromptEntry] = field(default_factory=dict)
    allowed: dict[str, permissions.Folders] = field(default_factory=dict)


_STORE = _Store()


def _add[E](table: dict[str, E], key: str, entry: E, kind: str) -> None:
    if key in table:
        raise ValueError(f"{kind} {key!r} is already registered")
    table[key] = entry


### Decorators
@overload
def tool[F: Fn](fn: F, /) -> F: ...
@overload
def tool[F: Fn](
    *,
    name: str | None = None,
    title: str | None = None,
    description: str | None = None,
    annotations: ToolAnnotations | None = None,
    timeout: float | None = DEFAULT_TIMEOUT,
    needs: str | None = None,
) -> Callable[[F], F]: ...
def tool[F: Fn](
    fn: F | None = None,
    /,
    *,
    name: str | None = None,
    title: str | None = None,
    description: str | None = None,
    annotations: ToolAnnotations | None = None,
    timeout: float | None = DEFAULT_TIMEOUT,
    needs: str | None = None,
) -> F | Callable[[F], F]:
    """Register a function as an MCP tool. Use bare (`@tool`) or with options.

    The input schema comes from the parameters' type hints, and the arguments are
    converted to them before the function is called. The output schema comes from the
    return type (see `schema.output_schema`). Raise an exception to
    report a tool error to the model. A call that takes longer than `timeout`
    seconds fails; None waits forever.
    `needs="shell"` keeps the tool off until the server allows `shell`; any
    lowercase name works. A tool without `needs` is always on. Type file and folder
    parameters as `Path`, so that `needs` can be limited to folders.
    """

    def register(fn: F) -> F:
        tool_name = fn.__name__ if name is None else name
        if not _TOOL_NAME.match(tool_name):
            raise ValueError(
                f"tool name {tool_name!r} must be 1-128 characters of A-Z a-z 0-9 _ - ."
            )
        if needs is not None and not _PERMISSION.match(needs):
            raise ValueError(
                f"{fn.__name__}(): needs={needs!r} must be a lowercase name such "
                "as 'shell'"
            )
        if timeout is not None and timeout <= 0:
            raise ValueError(f"{fn.__name__}(): timeout must be more than 0 seconds")
        output, wrapped = schema.output_schema(fn)
        path_params, path_containers = schema.path_parameters(fn)
        entry = ToolEntry(
            name=tool_name,
            fn=fn,
            title=title,
            description=_describe(fn, description),
            input_schema=schema.input_schema(fn),
            converters=schema.json_converters(fn),
            output_schema=output,
            wrap_output=wrapped,
            annotations=annotations,
            timeout=timeout,
            needs=needs,
            path_params=path_params,
            path_containers=path_containers,
        )
        _add(_STORE.tools, tool_name, entry, "tool")
        return fn

    return register(fn) if fn is not None else register


def resource[F: Fn](
    uri: str,
    *,
    name: str | None = None,
    title: str | None = None,
    description: str | None = None,
    mime_type: str | None = None,
) -> Callable[[F], F]:
    """Register a function as an MCP resource.

    A plain URI (`config://app`) registers a fixed resource read by calling the
    function with no arguments. A URI template (`notes://{name}`) registers a
    resource template; its variables are passed to the function as keyword
    arguments, converted to the parameters' types. Return `str` for text, `bytes`
    for binary, or any JSON-compatible value (served as JSON). The MIME type is
    inferred from the return type unless `mime_type` is given."""

    _check_uri(uri)

    def register(fn: F) -> F:
        fields: dict[str, Any] = {
            "uri": uri,
            "name": fn.__name__ if name is None else name,
            "fn": fn,
            "title": title,
            "description": _describe(fn, description),
            "mime_type": mime_type or _default_mime_type(fn),
        }
        if _TEMPLATE_VAR.search(uri):
            pattern = _compile_template(uri, fn)
            converters = schema.string_converters(fn)
            entry = ResourceTemplateEntry(
                **fields, pattern=pattern, converters=converters
            )
            _add(_STORE.templates, uri, entry, "resource template")
        else:
            if inspect.signature(fn).parameters:
                raise ValueError(
                    f"{fn.__name__}(): a resource with a fixed URI takes no "
                    "parameters; use {variables} in the URI to make a template"
                )
            _add(_STORE.resources, uri, ResourceEntry(**fields), "resource")
        return fn

    return register


@overload
def prompt[F: Fn](fn: F, /) -> F: ...
@overload
def prompt[F: Fn](
    *,
    name: str | None = None,
    title: str | None = None,
    description: str | None = None,
) -> Callable[[F], F]: ...
def prompt[F: Fn](
    fn: F | None = None,
    /,
    *,
    name: str | None = None,
    title: str | None = None,
    description: str | None = None,
) -> F | Callable[[F], F]:
    """Register a function as an MCP prompt. Use bare (`@prompt`) or with options.

    Parameters become the prompt's arguments. Clients always send them as strings
    and don't see their types; molu converts them to the type hints.
    Return a `str` (one user message), a `Message`, an `Attachment` (one of your
    resources), or a list of them."""

    def register(fn: F) -> F:
        prompt_name = fn.__name__ if name is None else name
        converters = schema.string_converters(fn)
        entry = PromptEntry(
            name=prompt_name,
            fn=fn,
            title=title,
            description=_describe(fn, description),
            arguments=_prompt_arguments(fn),
            converters=converters,
        )
        _add(_STORE.prompts, prompt_name, entry, "prompt")
        return fn

    return register(fn) if fn is not None else register


### Permissions
def allow(specs: Iterable[str]) -> None:
    """Turn on the tools that need one of these permissions, and no others. Call
    it once, after all tools are registered. See `permissions` for the format."""

    grants = permissions.parse(specs)
    known = {entry.needs for entry in _STORE.tools.values() if entry.needs}
    if unknown := grants.keys() - known:
        raise permissions.InvalidPermissionError(
            f"unknown permission: {', '.join(sorted(unknown))} "
            f"(the tools need: {', '.join(sorted(known)) or 'none'})"
        )
    for entry in _STORE.tools.values():
        if entry.needs and grants.get(entry.needs) is not None:
            _check_can_limit(entry)
    _STORE.allowed = grants
    _log_entries()


def _check_can_limit(entry: ToolEntry) -> None:
    """Refuse a limit that would not be enforced."""

    if entry.path_params and not entry.path_containers:
        return
    if entry.path_containers:
        reason = f"can't check {', '.join(sorted(entry.path_containers))}"
    else:
        reason = "has no Path parameter"
    raise permissions.InvalidPermissionError(
        f"{entry.needs} can't be limited to a folder: tool {entry.name} {reason}"
    )


def resolve_paths(entry: ToolEntry, kwargs: Mapping[str, Any]) -> dict[str, Any]:
    """Check the tool's `Path` arguments against the folders
    its permission is limited to. Defaults are checked too: they are used when the
    model leaves an argument out."""

    folders = _STORE.allowed[entry.needs] if entry.needs else None
    params = inspect.signature(entry.fn).parameters
    resolved = dict(kwargs)
    for name in entry.path_params:
        value = kwargs.get(name, params[name].default)
        if value is not None:
            resolved[name] = permissions.check_path(value, folders)
    return resolved


def _is_allowed(entry: ToolEntry) -> bool:
    return entry.needs is None or entry.needs in _STORE.allowed


def _log_entries() -> None:
    """Say what clients can use, and which tools are off, so that a missing plugin or
    `needs` gets noticed."""

    for entry in _STORE.tools.values():
        if entry.needs is None:
            logger.info("tool on:  %s (declares no needs)", entry.name)
        elif _is_allowed(entry):
            folders = _STORE.allowed[entry.needs]
            limit = f", only in {', '.join(map(str, folders))}" if folders else ""
            logger.info("tool on:  %s (needs %s%s)", entry.name, entry.needs, limit)
        else:
            logger.info("tool off: %s (needs %s)", entry.name, entry.needs)
    for uri in (*_STORE.resources, *_STORE.templates):
        logger.info("resource: %s", uri)
    for name in _STORE.prompts:
        logger.info("prompt:   %s", name)


### Lookups
def get_tool(name: str) -> ToolEntry | None:
    """The tool, or None if it doesn't exist or isn't allowed."""

    entry = _STORE.tools.get(name)
    return entry if entry is not None and _is_allowed(entry) else None


def list_tools() -> list[ToolEntry]:
    """The tools that are allowed."""

    return [entry for entry in _STORE.tools.values() if _is_allowed(entry)]


def list_resources() -> list[ResourceEntry]:
    return list(_STORE.resources.values())


def list_resource_templates() -> list[ResourceTemplateEntry]:
    return list(_STORE.templates.values())


def find_resource(uri: str) -> tuple[ResourceEntry, dict[str, Any]] | None:
    """Resolve a URI to its entry and template variables. Fixed URIs win over
    templates; templates are tried in registration order."""

    if (entry := _STORE.resources.get(uri)) is not None:
        return entry, {}
    for template in _STORE.templates.values():
        if (params := template.match(uri)) is not None:
            return template, params
    return None


def get_prompt(name: str) -> PromptEntry | None:
    return _STORE.prompts.get(name)


def list_prompts() -> list[PromptEntry]:
    return list(_STORE.prompts.values())
