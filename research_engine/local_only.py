"""Only this computer's own programs and local pages may call the service.

A web page the owner visits can send requests to 127.0.0.1 (its Origin gives it away), or point its own name at
this address (the Host does).
"""
from urllib.parse import urlsplit

_LOOPBACK = {"127.0.0.1", "localhost", "::1", "tauri.localhost"}


def _name(value: str) -> str:
    try:
        return (urlsplit(value).hostname or "").lower()
    except ValueError:
        return ""


class LocalOnly:
    """Pure-ASGI, so streaming replies are untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
            origin = headers.get("origin")
            if _name("//" + headers.get("host", "")) not in _LOOPBACK or (origin and _name(origin) not in _LOOPBACK):
                if scope["type"] == "websocket":
                    return await send({"type": "websocket.close", "code": 1008})
                await send({"type": "http.response.start", "status": 403, "headers": []})
                return await send({"type": "http.response.body", "body": b""})
        await self.app(scope, receive, send)
