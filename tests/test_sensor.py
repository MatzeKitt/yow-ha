"""Tests for YourOwnWeigh sensors and the coordinator."""

from __future__ import annotations

from http import HTTPStatus

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.yourownweigh.const import DEFAULT_SCAN_INTERVAL, DOMAIN
from custom_components.yourownweigh.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import METRICS, URL, reading, readings_payload

READINGS = f"{URL}/api/users/1/readings"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_sensors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test sensors including a metric only found on the second page."""
    # Newest group: heart rate only, then a weight-only group. The body fat
    # value is only on the next page.
    aioclient_mock.get(
        READINGS,
        params={"cursor": "1700000000:3"},
        json=readings_payload(
            [reading(3, 1_700_000_000, {"weight_kg": 81.2, "fat_ratio_pct": 21.4})]
        ),
    )
    aioclient_mock.get(
        READINGS,
        json=readings_payload(
            [
                reading(5, 1_700_100_000, {"heart_rate_bpm": 64}),
                reading(4, 1_700_100_000, {"weight_kg": 80.55}),
            ],
            next_cursor="1700000000:3",
        ),
    )

    await _setup(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED

    weight = hass.states.get("sensor.alex_weight")
    assert weight is not None
    assert float(weight.state) == 80.55
    assert weight.attributes["unit_of_measurement"] == "kg"
    assert weight.attributes["reading_id"] == 4
    assert weight.attributes["scale"] == "Bathroom"

    assert float(hass.states.get("sensor.alex_body_fat").state) == 21.4
    assert float(hass.states.get("sensor.alex_heart_rate").state) == 64
    assert (
        hass.states.get("sensor.alex_last_measurement").state
        == "2023-11-16T02:00:00+00:00"
    )
    # Metrics the user never had are not created.
    assert hass.states.get("sensor.alex_bone_mass") is None
    # Paging stopped once every available metric had a value.
    assert len(aioclient_mock.mock_calls) == 2

    diagnostics = await async_get_config_entry_diagnostics(hass, mock_config_entry)
    assert diagnostics["entry"]["password"] == "**REDACTED**"
    assert "value" not in diagnostics["users"][1]["latest"]["weight_kg"]


async def test_new_metric_and_reading(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that new readings update sensors and new metrics add entities."""
    aioclient_mock.get(
        READINGS,
        json=readings_payload(
            [reading(1, 1_700_000_000, {"weight_kg": 80.0})], metrics=METRICS[:1]
        ),
    )
    await _setup(hass, mock_config_entry)
    assert hass.states.get("sensor.alex_bone_mass") is None

    aioclient_mock.clear_requests()
    aioclient_mock.get(
        READINGS,
        json=readings_payload(
            [reading(2, 1_700_200_000, {"weight_kg": 79.5, "bone_mass_kg": 3.1})],
            metrics=[
                *METRICS[:1],
                {"type": 88, "key": "bone_mass_kg", "label": "Bone", "unit": "kg"},
            ],
        ),
    )
    freezer.tick(DEFAULT_SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert float(hass.states.get("sensor.alex_weight").state) == 79.5
    assert float(hass.states.get("sensor.alex_bone_mass").state) == 3.1


async def test_untrusted_time_uses_received_at(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test readings with an untrusted device clock."""
    aioclient_mock.get(
        READINGS,
        json=readings_payload(
            [reading(1, 1_700_000_000, {"weight_kg": 80.0}, trusted=False)],
            metrics=METRICS[:1],
        ),
    )
    await _setup(hass, mock_config_entry)
    weight = hass.states.get("sensor.alex_weight")
    assert weight.attributes["time_trusted"] is False
    assert weight.attributes["measured_at"] == "2023-11-14T22:13:20+00:00"


async def test_auth_failure_starts_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a rejected password triggers a reauth flow."""
    aioclient_mock.get(
        READINGS, status=HTTPStatus.UNAUTHORIZED, json={"error": "password required"}
    )
    await _setup(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_server_error_marks_unavailable(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that failed refreshes make entities unavailable."""
    aioclient_mock.get(
        READINGS,
        json=readings_payload(
            [reading(1, 1_700_000_000, {"weight_kg": 80.0})], metrics=METRICS[:1]
        ),
    )
    await _setup(hass, mock_config_entry)

    aioclient_mock.clear_requests()
    aioclient_mock.get(
        READINGS, status=HTTPStatus.INTERNAL_SERVER_ERROR, text="Internal error"
    )
    freezer.tick(DEFAULT_SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.alex_weight").state == STATE_UNAVAILABLE
