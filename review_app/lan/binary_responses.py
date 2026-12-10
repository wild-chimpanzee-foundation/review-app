"""OpenAPI declarations for endpoints that return non-JSON response bodies."""

from collections.abc import Mapping
from typing import Any


def binary_response(
    media_types: str | tuple[str, ...],
    description: str,
    *,
    headers: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Describe a successful binary response and any headers the route emits."""
    if isinstance(media_types, str):
        media_types = (media_types,)
    response: dict[str, Any] = {
        "description": description,
        "content": {
            media_type: {"schema": {"type": "string", "format": "binary"}}
            for media_type in media_types
        },
    }
    if headers:
        response["headers"] = {
            name: {"description": header_description, "schema": {"type": "string"}}
            for name, header_description in headers.items()
        }
    return response


ATTACHMENT_HEADER = {"Content-Disposition": "Suggested filename for the downloaded file."}


def video_responses() -> dict[int, dict[str, Any]]:
    # FileResponse guesses the media type from the file and falls back to text/plain.
    types = ("video/*", "text/plain")
    return {
        200: binary_response(types, "Original or converted video media."),
        206: binary_response(
            (*types, "multipart/byteranges"),
            "Partial video media returned for a valid Range request.",
        ),
    }
