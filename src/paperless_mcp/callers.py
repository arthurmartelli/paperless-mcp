"""Act as each signed-in caller, through Paperless's remote-user header.

With ``PAPERLESS_MCP_REMOTE_USER_HEADER`` set, every Paperless request made for
a caller who signed in with OIDC names them in that header, by their
``preferred_username`` claim, instead of carrying the server's API token.
Paperless, with ``PAPERLESS_ENABLE_HTTP_REMOTE_USER_API`` on, then applies that
user's permissions and records them as the actor.

Design: ``docs/design/remote-user.md``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ResourceError, ToolError
from fastmcp.server.middleware import Middleware
from fastmcp_pvl_core import get_claims

from paperless_mcp.client._caller import acting_as
from paperless_mcp.client._errors import PaperlessAPIError

if TYPE_CHECKING:
    from fastmcp import FastMCP
    from fastmcp.server.middleware import CallNext, MiddlewareContext

    from paperless_mcp.client.users import UsersClient

logger = logging.getLogger(__name__)

_USERNAME_CLAIM = "preferred_username"


class CallerError(Exception):
    """The signed-in caller cannot act in Paperless; the message says why."""


async def check_user(users: UsersClient, username: str, public_url: str) -> None:
    """Fail unless Paperless already has *username*.

    Paperless makes an account for any name the remote-user header carries, so
    a caller who never signed in to Paperless would get an empty one, which
    their first sign-in there would then collide with.

    Args:
        users: The users client, acting with the server's token.
        username: The caller's Paperless username.
        public_url: Where the caller signs in to Paperless.

    Raises:
        CallerError: If the user does not exist or cannot be looked up.
    """
    try:
        exists = await users.exists(username)
    except PaperlessAPIError as exc:
        msg = (
            f"This server could not look up Paperless user {username!r}: {exc}. "
            "Its API token's user needs the view_user permission."
        )
        raise CallerError(msg) from exc
    if not exists:
        msg = (
            f"Paperless has no user {username!r} yet. Sign in to Paperless once "
            f"at {public_url}, then try again."
        )
        raise CallerError(msg)


def _caller_username() -> str | None:
    """Return the signed-in caller's username, or ``None`` when nobody signs in.

    Raises:
        CallerError: If the caller's token names no username.
    """
    claims = get_claims()
    if claims is None:
        # No token: authentication is off, so the server's token serves all.
        return None
    username = claims.get(_USERNAME_CLAIM)
    if not isinstance(username, str) or not username:
        msg = (
            f"Your sign-in carries no {_USERNAME_CLAIM} claim, so this server "
            "cannot tell Paperless who you are. Sign in again, asking for the "
            "profile scope."
        )
        raise CallerError(msg)
    return username


class _ActAsCaller(Middleware):
    """Run each tool call and resource read as the signed-in caller."""

    def __init__(self, users: UsersClient, public_url: str) -> None:
        self._users = users
        self._public_url = public_url

    async def on_call_tool(
        self, context: MiddlewareContext[Any], call_next: CallNext[Any, Any]
    ) -> Any:
        return await self._as_caller(context, call_next, ToolError)

    async def on_read_resource(
        self, context: MiddlewareContext[Any], call_next: CallNext[Any, Any]
    ) -> Any:
        return await self._as_caller(context, call_next, ResourceError)

    async def _as_caller(
        self,
        context: MiddlewareContext[Any],
        call_next: CallNext[Any, Any],
        error: type[ToolError | ResourceError],
    ) -> Any:
        try:
            username = _caller_username()
            if username is None:
                return await call_next(context)
            await check_user(self._users, username, self._public_url)
        except CallerError as exc:
            logger.info("caller_refused reason=%s", exc)
            raise error(str(exc), log_level=logging.INFO) from exc
        with acting_as(username):
            return await call_next(context)


def register_callers(mcp: FastMCP, users: UsersClient, public_url: str) -> None:
    """Make every tool call and resource read act as its signed-in caller.

    Args:
        mcp: The FastMCP server instance.
        users: The users client, acting with the server's token.
        public_url: Where callers sign in to Paperless.
    """
    mcp.add_middleware(_ActAsCaller(users, public_url))
