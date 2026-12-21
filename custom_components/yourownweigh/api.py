"""Client for the YourOwnWeigh Sync (readings) API.

See https://github.com/TomAnthony/YourOwnWeigh/blob/main/contracts/readings/v1/README.md
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import quote

import aiohttp
from yarl import URL

from .const import API_TIMEOUT, API_USERNAME

# A user reference that is syntactically valid but can never exist on the
# server. The server checks credentials before resolving the user, so a
# request for it tells valid credentials (404) apart from invalid ones (401).
_PROBE_USER = "0"


class YowError(Exception):
    """Base error of the YourOwnWeigh client."""


class YowConnectionError(YowError):
    """The server could not be reached."""


class YowAuthError(YowError):
    """The Sync API password was rejected."""


class YowRedirectError(YowError):
    """The server redirected the request, e.g. from HTTP to HTTPS."""

    def __init__(self, location: str | None) -> None:
        """Initialize the error."""
        super().__init__(f"Redirected to {location}")
        self.location = location


class YowUserNotFoundError(YowError):
    """The requested user does not exist."""


class YowAmbiguousUserError(YowError):
    """The three-letter name matches more than one user."""


class YowResponseError(YowError):
    """The server answered with something that is not a valid API response."""


class YowNotSupportedError(YowError):
    """The server does not offer the requested endpoint (older YOW version)."""


@dataclass(frozen=True, slots=True)
class YowUser:
    """A household user as returned by the API."""

    id: int
    name: str
    short_name: str | None = None


@dataclass(frozen=True, slots=True)
class YowReading:
    """A single measurement group."""

    id: int
    scale: str | None
    measured_at: datetime
    time_trusted: bool
    ordering_time: int
    metrics: dict[str, float] = field(default_factory=dict)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> YowReading:
        """Create a reading from an API payload."""
        trusted = data.get("time_quality") == "trusted" and data.get("timestamp")
        measured_at = _parse_time(
            data["timestamp"] if trusted else data.get("received_at")
        )
        if measured_at is None:
            raise YowResponseError(f"Reading {data.get('id')} has no usable time")
        metrics = {
            str(key): float(value)
            for key, value in (data.get("metrics") or {}).items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        }
        return cls(
            id=int(data["id"]),
            scale=data.get("scale"),
            measured_at=measured_at,
            time_trusted=bool(trusted),
            ordering_time=int(data.get("ordering_time") or measured_at.timestamp()),
            metrics=metrics,
        )


@dataclass(frozen=True, slots=True)
class YowReadingsPage:
    """One page of the readings endpoint."""

    user: YowUser
    readings: list[YowReading]
    available_metrics: list[str]
    next_cursor: str | None


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def normalize_url(url: str) -> str:
    """Normalize a user-entered server URL.

    Adds ``https://`` when no scheme is given and strips trailing slashes.
    Raises ``ValueError`` when the URL is unusable.
    """
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    parsed = URL(url)
    if parsed.scheme not in ("http", "https") or not parsed.host:
        raise ValueError(f"Invalid URL: {url}")
    return str(parsed.with_query(None).with_fragment(None)).rstrip("/")


class YowClient:
    """Minimal async client for the YourOwnWeigh Sync API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        password: str,
    ) -> None:
        """Initialize the client."""
        self._session = session
        self._base_url = base_url.rstrip("/")
        self._auth = aiohttp.BasicAuth(API_USERNAME, password)

    @property
    def base_url(self) -> str:
        """Return the server base URL."""
        return self._base_url

    async def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        try:
            async with asyncio.timeout(API_TIMEOUT):
                response = await self._session.get(
                    url,
                    params=params,
                    auth=self._auth,
                    allow_redirects=False,
                    headers={"Accept": "application/json"},
                )
                async with response:
                    if 300 <= response.status < 400:
                        raise YowRedirectError(response.headers.get("Location"))
                    if response.status == 401:
                        raise YowAuthError("Invalid Sync API password")
                    try:
                        payload = await response.json(content_type=None)
                    except (ValueError, aiohttp.ContentTypeError) as err:
                        raise YowResponseError(
                            f"Unexpected non-JSON response ({response.status}) "
                            f"from {url}"
                        ) from err
        except TimeoutError as err:
            raise YowConnectionError(f"Timeout while connecting to {url}") from err
        except aiohttp.ClientError as err:
            raise YowConnectionError(f"Error connecting to {url}: {err}") from err

        if not isinstance(payload, dict):
            raise YowResponseError(f"Unexpected response from {url}")
        if response.status == 404 and "error" in payload:
            raise YowUserNotFoundError(payload["error"])
        if response.status == 409:
            raise YowAmbiguousUserError(payload.get("error"))
        if response.status != 200:
            raise YowResponseError(
                f"Unexpected status {response.status} from {url}: "
                f"{payload.get('error')}"
            )
        return payload

    async def async_validate_credentials(self) -> None:
        """Check that the server is reachable and the password is valid."""
        try:
            await self.async_get_readings(_PROBE_USER, limit=1)
        except YowUserNotFoundError:
            # Expected: the credentials were accepted.
            return
        # A 200 for the probe user would mean something other than YOW answers.
        raise YowResponseError("Server does not behave like a YourOwnWeigh server")

    async def async_get_users(self) -> list[YowUser]:
        """Return the active users the credentials can see.

        ``GET /api/users`` exists since YOW v0.6. Older servers do not route it
        (the request ends up at the web UI, which redirects to its login page),
        so anything but an authentication or connection error is reported as
        ``YowNotSupportedError``. Validate the credentials first: a redirect
        then cannot be an HTTP to HTTPS redirect of the whole server.
        """
        try:
            payload = await self._get("/api/users", {})
            users = [
                YowUser(
                    id=int(user["id"]),
                    name=str(user["name"]),
                    short_name=str(user["short_name"])
                    if user.get("short_name")
                    else None,
                )
                for user in payload["users"]
            ]
        except (YowAuthError, YowConnectionError):
            raise
        except (YowError, KeyError, TypeError, ValueError, AttributeError) as err:
            raise YowNotSupportedError(
                f"Server does not support listing users: {err!r}"
            ) from err
        return users

    async def async_get_user(self, user_ref: str | int) -> YowUser:
        """Resolve a numeric user ID or three-letter name."""
        return (await self.async_get_readings(user_ref, limit=1)).user

    async def async_get_readings(
        self,
        user_ref: str | int,
        *,
        limit: int = 100,
        cursor: str | None = None,
        since: str | None = None,
    ) -> YowReadingsPage:
        """Return a page of measurement groups, newest first."""
        params: dict[str, Any] = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        if since:
            params["since"] = since
        payload = await self._get(
            f"/api/users/{quote(str(user_ref), safe='')}/readings", params
        )
        try:
            user_data = payload["user"]
            user = YowUser(id=int(user_data["id"]), name=str(user_data["name"]))
            readings = [YowReading.from_api(r) for r in payload.get("readings", [])]
        except (KeyError, TypeError, ValueError) as err:
            raise YowResponseError(f"Malformed readings response: {err}") from err
        return YowReadingsPage(
            user=user,
            readings=readings,
            available_metrics=[
                str(metric["key"])
                for metric in payload.get("available_metrics") or []
                if isinstance(metric, dict) and metric.get("key")
            ],
            next_cursor=payload.get("next_cursor") or None,
        )
