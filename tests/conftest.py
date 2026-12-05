"""Fixtures for YourOwnWeigh tests."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_VERIFY_SSL
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.yourownweigh.const import (
    CONF_USER_ID,
    CONF_USER_NAME,
    DOMAIN,
    SUBENTRY_TYPE_USER,
)

URL = "https://yow.example.com"
PASSWORD = "secret-password"

METRICS = [
    {"type": 1, "key": "weight_kg", "label": "Weight", "unit": "kg"},
    {"type": 6, "key": "fat_ratio_pct", "label": "Body Fat", "unit": "%"},
    {"type": 11, "key": "heart_rate_bpm", "label": "Heart Rate", "unit": "bpm"},
]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable custom integrations in all tests."""


def reading(
    reading_id: int,
    meastime: int,
    metrics: dict[str, float],
    *,
    trusted: bool = True,
) -> dict[str, Any]:
    """Build a reading in the shape returned by the API."""
    from datetime import UTC, datetime

    iso = datetime.fromtimestamp(meastime, UTC).isoformat().replace("+00:00", "Z")
    return {
        "id": reading_id,
        "scale": "Bathroom",
        "meastime": meastime,
        "timestamp": iso if trusted else None,
        "time_quality": "trusted" if trusted else "untrusted",
        "received_at": iso,
        "ordering_time": meastime,
        "weight_kg": metrics.get("weight_kg"),
        "metrics": metrics,
        "measures": [],
    }


def readings_payload(
    readings: list[dict[str, Any]],
    *,
    user_id: int = 1,
    name: str = "Alex",
    next_cursor: str | None = None,
    metrics: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a readings API response."""
    return {
        "user": {"id": user_id, "name": name},
        "readings": readings,
        "available_metrics": METRICS if metrics is None else metrics,
        "next_cursor": next_cursor,
    }


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Return a config entry with one user."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="yow.example.com",
        unique_id=URL,
        data={CONF_URL: URL, CONF_PASSWORD: PASSWORD, CONF_VERIFY_SSL: True},
        subentries_data=[
            ConfigSubentryData(
                subentry_type=SUBENTRY_TYPE_USER,
                title="Alex",
                unique_id="1",
                data={CONF_USER_ID: 1, CONF_USER_NAME: "Alex"},
            )
        ],
    )
