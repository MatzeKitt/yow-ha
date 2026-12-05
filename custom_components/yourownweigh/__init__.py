"""The YourOwnWeigh integration."""

from __future__ import annotations

from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import YowClient
from .coordinator import YowConfigEntry, YowCoordinator
from .history import async_remove_store

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: YowConfigEntry) -> bool:
    """Set up YourOwnWeigh from a config entry."""
    client = YowClient(
        async_get_clientsession(hass, verify_ssl=entry.data[CONF_VERIFY_SSL]),
        entry.data[CONF_URL],
        entry.data[CONF_PASSWORD],
    )
    coordinator = YowCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Adding or removing a user (subentry) updates the entry; reload to apply.
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: YowConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: YowConfigEntry) -> None:
    """Remove stored data of a deleted config entry."""
    await async_remove_store(hass, entry.entry_id)


async def _async_update_listener(hass: HomeAssistant, entry: YowConfigEntry) -> None:
    """Reload the entry after its subentries changed."""
    await hass.config_entries.async_reload(entry.entry_id)
