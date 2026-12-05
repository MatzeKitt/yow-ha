"""Tests for the import of past readings into long-term statistics."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_import_statistics,
    statistics_during_period,
)
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from .conftest import METRICS, URL, reading, readings_payload

READINGS = f"{URL}/api/users/1/readings"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    recorder_mock: Recorder, enable_custom_integrations: None
) -> None:
    """Set up the recorder before hass, then enable custom integrations."""


HOUR_1 = 1_700_000_000  # 2023-11-14 22:13:20 UTC
HOUR_2 = 1_700_100_000  # 2023-11-16 02:00:00 UTC


def _mock_api(aioclient_mock: AiohttpClientMocker) -> None:
    history = [
        reading(4, HOUR_2, {"weight_kg": 79.0, "fat_ratio_pct": 20.0}),
        reading(3, HOUR_1 + 600, {"weight_kg": 82.0}),
        reading(2, HOUR_1, {"weight_kg": 80.0}),
    ]
    # Full history: first page with a cursor, then the rest.
    aioclient_mock.get(
        READINGS,
        params={"limit": 1000, "cursor": "1700000000:2"},
        json=readings_payload(history[2:], metrics=METRICS[:2]),
    )
    aioclient_mock.get(
        READINGS,
        params={"limit": 1000},
        json=readings_payload(
            history[:2], metrics=METRICS[:2], next_cursor="1700000000:2"
        ),
    )
    aioclient_mock.get(READINGS, json=readings_payload(history, metrics=METRICS[:2]))


async def _statistics(hass: HomeAssistant, statistic_id: str) -> list[dict[str, Any]]:
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2020, 1, 1, tzinfo=UTC),
        None,
        {statistic_id},
        "hour",
        None,
        {"mean", "min", "max"},
    )
    return result.get(statistic_id, [])


def _history_calls(aioclient_mock: AiohttpClientMocker) -> int:
    return sum(
        1 for call in aioclient_mock.mock_calls if call[1].query.get("limit") == "1000"
    )


async def test_history_import(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that past readings become hourly statistics, only once."""
    _mock_api(aioclient_mock)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)

    weight = await _statistics(hass, "sensor.alex_weight")
    assert [(row["mean"], row["min"], row["max"]) for row in weight] == [
        (81.0, 80.0, 82.0),
        (79.0, 79.0, 79.0),
    ]
    assert weight[0]["start"] == datetime(2023, 11, 14, 22, tzinfo=UTC).timestamp()
    fat = await _statistics(hass, "sensor.alex_body_fat")
    assert [row["mean"] for row in fat] == [20.0]
    assert _history_calls(aioclient_mock) == 2

    # A restart does not fetch the history again.
    await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _history_calls(aioclient_mock) == 2


async def test_history_import_keeps_existing_unit(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that existing statistics in pounds are not mixed with kilograms."""
    async_import_statistics(
        hass,
        StatisticMetaData(
            mean_type=StatisticMeanType.ARITHMETIC,
            has_sum=False,
            name=None,
            source="recorder",
            statistic_id="sensor.alex_weight",
            unit_class="mass",
            unit_of_measurement="lb",
        ),
        [
            StatisticData(
                start=datetime(2024, 1, 1, tzinfo=UTC), mean=170.0, min=170, max=170
            )
        ],
    )
    await async_wait_recording_done(hass)

    _mock_api(aioclient_mock)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)

    weight = await _statistics(hass, "sensor.alex_weight")
    # statistics_during_period converts to the sensor's display unit (kg);
    # the 170 lb row must still be 170 lb, not reinterpreted as 170 kg.
    means = [round(row["mean"], 2) for row in weight]
    assert means == [81.0, 79.0, round(170 * 0.45359237, 2)]
