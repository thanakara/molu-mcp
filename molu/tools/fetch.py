import httpx

from molu.registry import tool


@tool(
    description="Fetches the content of a URL and returns the response body",
    input_schema={
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "The URL to fetch",
            }
        },
        "required": ["url"],
    },
    isolate=True,
)
def fetch(url: str) -> str:
    try:
        response = httpx.get(url, timeout=10, follow_redirects=True)
        response.raise_for_status()
        return response.text
    except httpx.HTTPStatusError as e:
        return f"HTTP error: {e.response.status_code}"
    except httpx.RequestError as e:
        return f"Request error: {str(e)}"
