"""Config flow for the YourOwnWeigh integration."""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryData,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol
from yarl import URL

from .api import (
    YowAmbiguousUserError,
    YowAuthError,
    YowClient,
    YowConnectionError,
    YowError,
    YowRedirectError,
    YowUser,
    YowUserNotFoundError,
    normalize_url,
)
from .const import (
    CONF_USER_ID,
    CONF_USER_NAME,
    CONF_USERS,
    DOMAIN,
    LOGGER,
    SUBENTRY_TYPE_USER,
)

USER_REF_RE = re.compile(r"^(\d+|[A-Za-z]{3})$")

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
URL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))


def _client(hass: HomeAssistant, data: Mapping[str, Any]) -> YowClient:
    return YowClient(
        async_get_clientsession(hass, verify_ssl=data[CONF_VERIFY_SSL]),
        data[CONF_URL],
        data[CONF_PASSWORD],
    )


def _error_key(err: YowError) -> str:
    """Map a client error to a translation key of the config flow."""
    if isinstance(err, YowAuthError):
        return "invalid_auth"
    if isinstance(err, YowRedirectError):
        return "redirect"
    if isinstance(err, YowConnectionError):
        return "cannot_connect"
    if isinstance(err, YowUserNotFoundError):
        return "unknown_user"
    if isinstance(err, YowAmbiguousUserError):
        return "ambiguous_user"
    return "invalid_response"


def _parse_user_refs(value: str) -> list[str] | None:
    """Split a comma separated list of user IDs/names; None if invalid."""
    refs = [ref.strip() for ref in re.split(r"[,;\s]+", value) if ref.strip()]
    if not all(USER_REF_RE.match(ref) for ref in refs):
        return None
    return refs


def _user_subentry(user: YowUser) -> ConfigSubentryData:
    return ConfigSubentryData(
        subentry_type=SUBENTRY_TYPE_USER,
        title=user.name,
        unique_id=str(user.id),
        data={CONF_USER_ID: user.id, CONF_USER_NAME: user.name},
    )


class YowConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for YourOwnWeigh."""

    VERSION = 1

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return subentries supported by this integration."""
        return {SUBENTRY_TYPE_USER: YowUserSubentryFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set up a connection to a YOW server."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            try:
                url = normalize_url(user_input[CONF_URL])
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            else:
                refs = _parse_user_refs(user_input.get(CONF_USERS, ""))
                if refs is None:
                    errors[CONF_USERS] = "invalid_user_ref"
                else:
                    await self.async_set_unique_id(url.lower())
                    self._abort_if_unique_id_configured()
                    data = {
                        CONF_URL: url,
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                        CONF_VERIFY_SSL: user_input[CONF_VERIFY_SSL],
                    }
                    client = _client(self.hass, data)
                    users: dict[int, YowUser] = {}
                    current_ref = ""
                    try:
                        await client.async_validate_credentials()
                        for current_ref in refs:
                            user = await client.async_get_user(current_ref)
                            users[user.id] = user
                    except YowError as err:
                        key = _error_key(err)
                        if isinstance(
                            err, (YowUserNotFoundError, YowAmbiguousUserError)
                        ):
                            errors[CONF_USERS] = key
                            placeholders["user"] = current_ref
                        else:
                            errors["base"] = key
                            if isinstance(err, YowRedirectError):
                                placeholders["location"] = err.location or "?"
                        LOGGER.debug("Validation of %s failed: %s", url, err)
                    except Exception:  # noqa: BLE001
                        LOGGER.exception("Unexpected error")
                        errors["base"] = "unknown"
                    else:
                        return self.async_create_entry(
                            title=URL(url).host or url,
                            data=data,
                            subentries=[_user_subentry(u) for u in users.values()],
                        )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_URL): URL_SELECTOR,
                        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
                        vol.Optional(CONF_USERS, default=""): str,
                        vol.Required(CONF_VERIFY_SSL, default=True): bool,
                    }
                ),
                user_input,
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a rejected Sync API password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new Sync API password."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            errors = await self._async_validate(data)
            if not errors:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            errors=errors,
            description_placeholders={"url": entry.data[CONF_URL]},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change URL, password or TLS verification of an existing server."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                url = normalize_url(user_input[CONF_URL])
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            else:
                await self.async_set_unique_id(url.lower())
                self._abort_if_unique_id_mismatch(reason="wrong_server")
                data = {
                    CONF_URL: url,
                    CONF_PASSWORD: user_input[CONF_PASSWORD],
                    CONF_VERIFY_SSL: user_input[CONF_VERIFY_SSL],
                }
                errors = await self._async_validate(data)
                if not errors:
                    return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_URL): URL_SELECTOR,
                        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
                        vol.Required(CONF_VERIFY_SSL): bool,
                    }
                ),
                user_input or entry.data,
            ),
            errors=errors,
        )

    async def _async_validate(self, data: Mapping[str, Any]) -> dict[str, str]:
        try:
            await _client(self.hass, data).async_validate_credentials()
        except YowError as err:
            LOGGER.debug("Validation of %s failed: %s", data[CONF_URL], err)
            return {"base": _error_key(err)}
        except Exception:  # noqa: BLE001
            LOGGER.exception("Unexpected error")
            return {"base": "unknown"}
        return {}


class YowUserSubentryFlow(ConfigSubentryFlow):
    """Add a household user of the YOW server."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask for the user ID or three-letter name."""
        entry = self._get_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            ref = user_input[CONF_USER_ID].strip()
            if not USER_REF_RE.match(ref):
                errors[CONF_USER_ID] = "invalid_user_ref"
            else:
                try:
                    user = await _client(self.hass, entry.data).async_get_user(ref)
                except YowError as err:
                    errors["base"] = _error_key(err)
                except Exception:  # noqa: BLE001
                    LOGGER.exception("Unexpected error")
                    errors["base"] = "unknown"
                else:
                    if any(
                        subentry.unique_id == str(user.id)
                        for subentry in entry.subentries.values()
                        if subentry.subentry_type == SUBENTRY_TYPE_USER
                    ):
                        return self.async_abort(reason="already_configured")
                    subentry = _user_subentry(user)
                    return self.async_create_entry(
                        title=subentry["title"],
                        data=subentry["data"],
                        unique_id=subentry["unique_id"],
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_USER_ID): str}), user_input
            ),
            errors=errors,
        )
