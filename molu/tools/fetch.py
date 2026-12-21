import httpx

from molu import tool


@tool(
    needs="network",
    isolate=True,
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
def fetch(url: str) -> str:
    """Fetch a URL and return the response body.

    Args:
        url: The URL to fetch
    """

    response = httpx.get(url, timeout=10, follow_redirects=True)
    response.raise_for_status()
    return response.text
