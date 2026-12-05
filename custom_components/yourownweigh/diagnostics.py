"""Diagnostics for YourOwnWeigh."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant

from .coordinator import YowConfigEntry

TO_REDACT = {CONF_PASSWORD}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: YowConfigEntry
) -> dict[str, Any]:
    """Return diagnostics without passwords or body measurements."""
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(entry.data, TO_REDACT),
        "subentries": [
            {"type": s.subentry_type, "title": s.title, "data": dict(s.data)}
            for s in entry.subentries.values()
        ],
        "last_update_success": coordinator.last_update_success,
        "users": {
            user_id: {
                "available_metrics": data.available_metrics,
                # Only report which metrics have values and when, not the
                # values themselves: diagnostics are often posted publicly.
                "latest": {
                    key: {
                        "measured_at": value.measured_at.isoformat(),
                        "time_trusted": value.time_trusted,
                        "scale": value.scale,
                    }
                    for key, value in data.latest.items()
                },
                "last_reading_at": (
                    data.last_reading.measured_at.isoformat()
                    if data.last_reading
                    else None
                ),
            }
            for user_id, data in (coordinator.data or {}).items()
        },
    }
