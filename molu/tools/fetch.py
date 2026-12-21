import httpx

from molu import tool


@tool(
    needs="network",
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def fetch(url: str) -> str:
    """Fetch a URL and return the response body.

    Args:
        url: The URL to fetch
    """

    async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
        response = await client.get(url)
    response.raise_for_status()
    return response.text
