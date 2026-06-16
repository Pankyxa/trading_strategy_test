from typing import Any


class Response:
    text: str

    def raise_for_status(self) -> None: ...


class Session:
    def get(self, url: str, timeout: float | None = ...) -> Response: ...
