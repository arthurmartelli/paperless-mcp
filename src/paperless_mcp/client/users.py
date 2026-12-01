"""Users resource client for Paperless-NGX."""

from __future__ import annotations

from paperless_mcp.client._http import PaperlessHTTP


class UsersClient:
    """Async operations against Paperless-NGX's ``/api/users/``."""

    def __init__(self, http: PaperlessHTTP) -> None:
        self._http = http

    async def exists(self, username: str) -> bool:
        """Return whether Paperless has a user named exactly *username*.

        The API filters case-insensitively, while Paperless's remote-user
        sign-in matches the name exactly, so the match is checked here.

        Args:
            username: The username to look for.

        Returns:
            Whether the user exists.

        Raises:
            PaperlessAPIError: If Paperless rejects the request, as it does for
                a token whose user lacks ``view_user``.
        """
        body = await self._http.get_json(
            "/api/users/", params={"username__iexact": username}
        )
        return any(user.get("username") == username for user in body["results"])
