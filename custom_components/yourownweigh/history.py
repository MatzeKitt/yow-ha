"""Import past readings into the long-term statistics of the sensors.

A sensor's history normally starts when Home Assistant first sees it. To make
the complete history of a person available, all readings measured before the
entity was created are imported once into the entity's own long-term
statistics (as hourly mean/min/max), which the history and statistics graphs
show alongside the regular recorder data.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    STATISTIC_UNIT_TO_UNIT_CONVERTER,
    UNIT_CLASS_TO_UNIT_CONVERTER,
    async_import_statistics,
    get_metadata,
)
from homeassistant.components.sensor import SensorEntityDescription
from homeassistant.components.sensor.const import UNIT_CONVERTERS
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .api import YowClient, YowError, YowReading
from .const import DOMAIN, LOGGER

STORAGE_VERSION = 1
HISTORY_PAGE_SIZE = 1000
RECORDER_DOMAIN = "recorder"


@dataclass(frozen=True, slots=True)
class _ImportRequest:
    unique_id: str
    entity_id: str
    description: SensorEntityDescription
    cutoff: datetime


def _store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, list[str]]]:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.history_{entry_id}")


async def async_remove_store(hass: HomeAssistant, entry_id: str) -> None:
    """Remove the import bookkeeping of a deleted config entry."""
    await _store(hass, entry_id).async_remove()


def _hour(value: datetime) -> datetime:
    return value.replace(minute=0, second=0, microsecond=0)


def _unit_class(device_class: str | None, unit: str | None) -> str | None:
    """Return the unit class the sensor recorder would derive."""
    if (
        device_class
        and (converter := UNIT_CONVERTERS.get(device_class))
        and unit in converter.VALID_UNITS
    ):
        return converter.UNIT_CLASS
    if converter := STATISTIC_UNIT_TO_UNIT_CONVERTER.get(unit):
        return converter.UNIT_CLASS
    return None


class YowHistoryImporter:
    """Backfill sensor statistics with readings from before their creation."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: YowClient
    ) -> None:
        """Initialize the importer."""
        self._hass = hass
        self._entry = entry
        self._client = client
        self._store = _store(hass, entry.entry_id)
        self._imported: set[str] = set()
        self._pending: dict[int, dict[str, _ImportRequest]] = {}
        self._running: set[int] = set()

    async def async_load(self) -> None:
        """Load the IDs of entities whose history was already imported."""
        data = await self._store.async_load() or {}
        self._imported = set(data.get("imported", []))

    @callback
    def async_request(
        self,
        user_id: int,
        unique_id: str,
        entity_id: str,
        description: SensorEntityDescription,
        created_at: datetime,
    ) -> None:
        """Queue the history import of a metric sensor if not done yet."""
        if (
            unique_id in self._imported
            or RECORDER_DOMAIN not in self._hass.config.components
        ):
            return
        self._pending.setdefault(user_id, {})[unique_id] = _ImportRequest(
            unique_id=unique_id,
            entity_id=entity_id,
            description=description,
            # The recorder compiles statistics from the hour the entity was
            # created; only fill the time before that.
            cutoff=_hour(created_at),
        )
        if user_id not in self._running:
            self._running.add(user_id)
            self._entry.async_create_background_task(
                self._hass,
                self._async_import_user(user_id),
                f"{DOMAIN} history import for user {user_id}",
            )

    async def _async_import_user(self, user_id: int) -> None:
        try:
            await get_instance(self._hass).async_db_ready
            readings = await self._async_fetch_all(user_id)
            # Entities added while fetching are handled with the same readings.
            while requests := self._pending.pop(user_id, None):
                for request in requests.values():
                    await self._async_import_metric(request, readings)
                    self._imported.add(request.unique_id)
                await self._store.async_save({"imported": sorted(self._imported)})
        except YowError as err:
            # Not marked as imported: retried on the next start.
            self._pending.pop(user_id, None)
            LOGGER.warning("Could not import the history of user %s: %s", user_id, err)
        finally:
            self._running.discard(user_id)

    async def _async_fetch_all(self, user_id: int) -> list[YowReading]:
        readings: list[YowReading] = []
        cursor: str | None = None
        while True:
            page = await self._client.async_get_readings(
                user_id, limit=HISTORY_PAGE_SIZE, cursor=cursor
            )
            readings.extend(page.readings)
            if not (cursor := page.next_cursor):
                return readings

    async def _async_import_metric(
        self, request: _ImportRequest, readings: list[YowReading]
    ) -> None:
        description = request.description
        native_unit = description.native_unit_of_measurement
        hours: dict[datetime, list[float]] = defaultdict(list)
        for reading in readings:
            value = reading.metrics.get(description.key)
            if value is not None and reading.measured_at < request.cutoff:
                hours[_hour(reading.measured_at)].append(value)
        if not hours:
            return

        unit = native_unit
        unit_class = _unit_class(description.device_class, native_unit)
        convert: Callable[[float], float] = float
        existing = await get_instance(self._hass).async_add_executor_job(
            partial(get_metadata, self._hass, statistic_ids={request.entity_id})
        )
        if metadata := existing.get(request.entity_id, (None, None))[1]:
            # Keep the unit of already compiled statistics, e.g. lb instead of
            # kg, so existing rows are not misinterpreted.
            unit = metadata["unit_of_measurement"]
            unit_class = metadata["unit_class"]
            if unit != native_unit:
                converter = UNIT_CLASS_TO_UNIT_CONVERTER.get(unit_class or "")
                if (
                    converter is None
                    or native_unit not in converter.VALID_UNITS
                    or unit not in converter.VALID_UNITS
                ):
                    LOGGER.warning(
                        "Not importing the history of %s: statistics use the "
                        "incompatible unit %s",
                        request.entity_id,
                        unit,
                    )
                    return
                convert = converter.converter_factory(native_unit, unit)

        statistics = []
        for start, values in sorted(hours.items()):
            converted = [convert(value) for value in values]
            statistics.append(
                StatisticData(
                    start=start,
                    mean=sum(converted) / len(converted),
                    min=min(converted),
                    max=max(converted),
                )
            )
        async_import_statistics(
            self._hass,
            StatisticMetaData(
                mean_type=StatisticMeanType.ARITHMETIC,
                has_sum=False,
                name=None,
                source=RECORDER_DOMAIN,
                statistic_id=request.entity_id,
                unit_class=unit_class,
                unit_of_measurement=unit,
            ),
            statistics,
        )
        LOGGER.debug(
            "Imported %s hours of history into %s", len(statistics), request.entity_id
        )
