"""The one exception jobgate raises towards its API."""

from __future__ import annotations


class GatewayError(Exception):
    """A request the gateway refuses, with the HTTP status to answer.

    Parameters
    ----------
    status_code : int
        The HTTP status.
    detail : str
        What went wrong, for the caller.

    """

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
