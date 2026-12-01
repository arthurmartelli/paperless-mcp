"""Signed-in callers act as their own Paperless user, named in the remote-user header."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp_pvl_core import ServerConfig, TransferSinkError

from paperless_mcp import callers
from paperless_mcp._transfer_models import DownloadHandle
from paperless_mcp.client._caller import acting_user
from paperless_mcp.config import ProjectConfig
from paperless_mcp.server import make_server
from paperless_mcp.tools._context import ToolContext
from paperless_mcp.transfers import PaperlessTransferSink

PAPERLESS = "http://paperless.test"
SERVER_TOKEN = "Token test-token-do-not-use-in-prod"
HEADER = "X-Paperless-User"
USERS = ["alice", "Bob"]


def _config(header: str | None) -> ProjectConfig:
    return replace(
        ProjectConfig.from_env(),
        server=ServerConfig(base_url="http://mcp.test", kv_store_url="memory://"),
        remote_user_header=header,
    )


# Sync fixtures: the server must be built before the test's event loop runs.
@pytest.fixture
def acting() -> FastMCP:
    return make_server(transport="http", config=_config(HEADER))


@pytest.fixture
def not_acting() -> FastMCP:
    return make_server(transport="http", config=_config(None))


def _sign_in(monkeypatch: pytest.MonkeyPatch, claims: dict[str, Any] | None) -> None:
    """Make every request carry *claims*; ``None`` is no token at all."""
    monkeypatch.setattr(callers, "get_claims", lambda: claims)


def _mock_paperless(mock: respx.MockRouter) -> respx.Route:
    """Serve the users list, and a version route that sets a session cookie."""

    def users(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == SERVER_TOKEN
        wanted = request.url.params["username__iexact"].lower()
        found = [{"username": name} for name in USERS if name.lower() == wanted]
        return httpx.Response(200, json={"count": len(found), "results": found})

    mock.get("/api/users/").mock(side_effect=users)
    return mock.get("/api/remote_version/").mock(
        return_value=httpx.Response(
            200,
            json={"version": "2.20.14", "update_available": False},
            headers={"Set-Cookie": "sessionid=alice-session; Path=/"},
        )
    )


async def test_a_signed_in_caller_acts_as_their_paperless_user(
    monkeypatch: pytest.MonkeyPatch, acting: FastMCP
) -> None:
    _sign_in(monkeypatch, {"sub": "a1", "preferred_username": "alice"})
    async with (
        respx.mock(base_url=PAPERLESS, assert_all_called=False) as mock,
        Client(acting) as client,
    ):
        route = _mock_paperless(mock)
        await client.call_tool("get_remote_version", {})
        await client.call_tool("get_remote_version", {})

    request = route.calls.last.request
    assert request.headers[HEADER] == "alice"
    assert "Authorization" not in request.headers
    # The session Paperless opened for the first call is not sent again.
    assert "Cookie" not in request.headers


async def test_a_caller_paperless_does_not_know_is_sent_to_sign_in_first(
    monkeypatch: pytest.MonkeyPatch, acting: FastMCP
) -> None:
    # Paperless's users filter ignores case, but its remote-user sign-in does not.
    _sign_in(monkeypatch, {"preferred_username": "bob"})
    async with (
        respx.mock(base_url=PAPERLESS, assert_all_called=False) as mock,
        Client(acting) as client,
    ):
        route = _mock_paperless(mock)
        with pytest.raises(
            ToolError, match=r"no user 'bob' yet\. Sign in to Paperless"
        ):
            await client.call_tool("get_remote_version", {})
    assert not route.called


async def test_a_token_without_a_username_is_refused(
    monkeypatch: pytest.MonkeyPatch, acting: FastMCP
) -> None:
    _sign_in(monkeypatch, {"sub": "a1"})
    async with (
        respx.mock(base_url=PAPERLESS, assert_all_called=False) as mock,
        Client(acting) as client,
    ):
        route = _mock_paperless(mock)
        with pytest.raises(ToolError, match="profile scope"):
            await client.call_tool("get_remote_version", {})
    assert not route.called


async def test_a_server_token_that_cannot_list_users_says_so(
    monkeypatch: pytest.MonkeyPatch, acting: FastMCP
) -> None:
    _sign_in(monkeypatch, {"preferred_username": "alice"})
    async with (
        respx.mock(base_url=PAPERLESS, assert_all_called=False) as mock,
        Client(acting) as client,
    ):
        mock.get("/api/users/").mock(
            return_value=httpx.Response(403, json={"detail": "Forbidden"})
        )
        with pytest.raises(ToolError, match="needs the view_user permission"):
            await client.call_tool("get_remote_version", {})


async def test_without_authentication_everyone_uses_the_server_token(
    monkeypatch: pytest.MonkeyPatch, acting: FastMCP
) -> None:
    _sign_in(monkeypatch, None)
    async with (
        respx.mock(base_url=PAPERLESS, assert_all_called=False) as mock,
        Client(acting) as client,
    ):
        route = _mock_paperless(mock)
        await client.call_tool("get_remote_version", {})
    request = route.calls.last.request
    assert request.headers["Authorization"] == SERVER_TOKEN
    assert HEADER not in request.headers


async def test_without_the_header_setting_callers_use_the_server_token(
    monkeypatch: pytest.MonkeyPatch, not_acting: FastMCP
) -> None:
    _sign_in(monkeypatch, {"preferred_username": "alice"})
    async with (
        respx.mock(base_url=PAPERLESS, assert_all_called=False) as mock,
        Client(not_acting) as client,
    ):
        route = _mock_paperless(mock)
        await client.call_tool("get_remote_version", {})
    assert route.calls.last.request.headers["Authorization"] == SERVER_TOKEN


async def test_a_link_cannot_name_whom_it_acts_as(
    monkeypatch: pytest.MonkeyPatch, acting: FastMCP
) -> None:
    _sign_in(monkeypatch, {"preferred_username": "alice"})
    async with (
        respx.mock(base_url=PAPERLESS, assert_all_called=False) as mock,
        Client(acting) as client,
    ):
        _mock_paperless(mock)
        ref = json.dumps({"document_id": 7, "owner": "Bob"})
        with pytest.raises(ToolError, match="not valid"):
            await client.call_tool("create_download_link", {"ref": ref})


def _sink(users: list[str], seen: list[str | None]) -> PaperlessTransferSink:
    async def get(_document_id: int) -> Any:
        seen.append(acting_user())
        raise TransferSinkError(404)

    client = MagicMock()
    client.documents.get = AsyncMock(side_effect=get)
    client.users.exists = AsyncMock(side_effect=lambda name: name in users)
    ctx = ToolContext(client=client, default_page_size=25, public_url="")
    return PaperlessTransferSink(ctx, _config(HEADER))


async def test_redeeming_a_link_acts_as_its_creator_while_they_exist() -> None:
    users = ["alice"]
    seen: list[str | None] = []
    sink = _sink(users, seen)
    handle = DownloadHandle(document_id=7, owner="alice").model_dump_json()

    with pytest.raises(TransferSinkError):
        await sink.read(handle)
    users.clear()
    with pytest.raises(TransferSinkError) as deleted:
        await sink.read(handle)

    assert seen == ["alice"]
    assert deleted.value.status_code == 403
