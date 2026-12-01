# Acting as each caller

An instance shared by several people sends every Paperless request with one service-account token, so every caller sees and changes what that account can, and Paperless records every change as that account's. With `PAPERLESS_MCP_REMOTE_USER_HEADER` set, each caller who signed in with OIDC acts as their own Paperless user instead, and nobody hands the server a Paperless token.

## How Paperless learns who the caller is

Paperless has no token exchange and no way for an admin to mint tokens for other users through the API. What it has is remote-user sign-in: with `PAPERLESS_ENABLE_HTTP_REMOTE_USER_API` on, a request whose header (`PAPERLESS_HTTP_REMOTE_USER_HEADER_NAME`) names a user is that user. Paperless checks that header before any token, on every path, the web UI included, and logs the user in with a session.

So the server names the caller in that header and sends no token. Paperless's own permissions then decide what they see and change. Whoever can put the header on a request that reaches Paperless can be anyone, so every proxy in front of Paperless must remove it, and only this server may reach Paperless without one.

## Who the caller is

The caller's Paperless username is their token's `preferred_username` claim, which a client gets by asking for the `profile` scope; set `PAPERLESS_MCP_OIDC_ADVERTISED_SCOPES` so clients ask for it. A caller whose token lacks the claim gets a tool error saying so. Without a token, when authentication is off, the server keeps acting with `PAPERLESS_MCP_API_TOKEN`, as it does over stdio, where acting as callers is never wired. Bearer tokens carry no username, so this mode needs OIDC.

The identity provider decides the username, so callers must not be able to rename themselves there.

## The user must exist

Paperless makes an account for any name the header carries. A caller who had never signed in to Paperless would get an empty account, and their first sign-in through Paperless's own login would then collide with it. So before each tool call or resource read, the server looks the username up in `/api/users/` with its own token, and refuses with a message to sign in to Paperless first. That token's user needs the `view_user` permission and nothing else. The lookup filters case-insensitively, while remote-user sign-in matches exactly, so the server compares the names itself.

## Sessions

Paperless sets a session cookie on each remote-user request. The server's HTTP client keeps one cookie jar for all callers, so it drops the `Cookie` header from requests that act as a caller; otherwise the next caller's request would carry the last one's session. Each call opens a session, which Paperless's scheduled `clear_expired_sessions` task removes once it expires.

## Transfer links

A transfer link is redeemed by an HTTP request with no caller, so the handle records the user the creating call acted as (`owner`), and redemption acts as them, after checking they still exist. Callers cannot set `owner`: references are parsed with the models that lack it, which forbid extra keys.
