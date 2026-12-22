"""The current weather, from open-meteo.com (free, no API key).

    cp examples/plugins/weather.py plugins/
    uv run python serve.py --allow network

Shows an async tool with its own timeout, extra rules for a parameter, and structured
output: the client gets the fields of `Weather`, described by a schema."""

from typing import Annotated, TypedDict

import httpx

from molu import tool

GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"


class Weather(TypedDict):
    place: str
    temperature_c: float
    wind_kmh: float


@tool(
    needs="network",
    timeout=10,
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def weather(
    city: Annotated[str, "City name, for example Athens", {"minLength": 2}],
) -> Weather:
    """Get the current weather in a city."""

    # async, so a timeout or a cancelled request also stops the download
    async with httpx.AsyncClient() as client:
        found = await client.get(GEOCODING, params={"name": city, "count": 1})
        places = found.raise_for_status().json().get("results")
        if not places:
            raise ValueError(f"no city called {city}")  # the model sees this message
        place = places[0]

        forecast = await client.get(
            FORECAST,
            params={
                "latitude": place["latitude"],
                "longitude": place["longitude"],
                "current": "temperature_2m,wind_speed_10m",
            },
        )
        current = forecast.raise_for_status().json()["current"]

    return {
        "place": f"{place['name']}, {place.get('country', 'unknown country')}",
        "temperature_c": current["temperature_2m"],
        "wind_kmh": current["wind_speed_10m"],
    }
