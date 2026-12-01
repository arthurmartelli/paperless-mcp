"""The Paperless user a request acts as, when it is not the server's token's.

The caller middleware (``paperless_mcp.callers``) sets it for the length of a
signed-in caller's request, and :class:`~paperless_mcp.client._http.PaperlessHTTP`
names that user in the remote-user header instead of sending the token.
"""

from __future__ import annotations

import contextlib
import contextvars
from collections.abc import Iterator

_username: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "paperless_acting_user", default=None
)


def acting_user() -> str | None:
    """Return the Paperless user the current request acts as, or ``None``.

    Returns:
        The username while :func:`acting_as` is active, else ``None`` for the
        server's own token.
    """
    return _username.get()


@contextlib.contextmanager
def acting_as(username: str) -> Iterator[None]:
    """Make every Paperless request inside the block act as *username*.

    Args:
        username: A Paperless username.

    Yields:
        Nothing; the user applies until the block exits.
    """
    reset = _username.set(username)
    try:
        yield
    finally:
        _username.reset(reset)
