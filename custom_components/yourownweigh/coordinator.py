"""Data update coordinator for YourOwnWeigh."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    YowAuthError,
    YowClient,
    YowError,
    YowReading,
    YowUserNotFoundError,
)
from .const import (
    CONF_USER_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LOGGER,
    MAX_PAGES,
    PAGE_SIZE,
    SUBENTRY_TYPE_USER,
)
from .history import YowHistoryImporter

type YowConfigEntry = ConfigEntry[YowCoordinator]


@dataclass(frozen=True, slots=True)
class YowMetricValue:
    """The most recent value of one metric."""

    value: float
    measured_at: datetime
    time_trusted: bool
    ordering_time: int
    scale: str | None
    reading_id: int


@dataclass(slots=True)
class YowUserData:
    """Aggregated state of one household user."""

    user_id: int
    name: str
    available_metrics: list[str] = field(default_factory=list)
    latest: dict[str, YowMetricValue] = field(default_factory=dict)
    last_reading: YowReading | None = None


class YowCoordinator(DataUpdateCoordinator[dict[int, YowUserData]]):
    """Poll the readings of all configured users of one YOW server."""

    config_entry: YowConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: YowConfigEntry, client: YowClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.client = client
        self.history = YowHistoryImporter(hass, entry, client)

    async def _async_setup(self) -> None:
        """Load which sensors already got their history imported."""
        await self.history.async_load()

    async def _async_update_data(self) -> dict[int, YowUserData]:
        previous = self.data or {}
        result: dict[int, YowUserData] = {}
        for subentry in self.config_entry.subentries.values():
            if subentry.subentry_type != SUBENTRY_TYPE_USER:
                continue
            user_id: int = subentry.data[CONF_USER_ID]
            try:
                result[user_id] = await self._async_update_user(
                    user_id, previous.get(user_id)
                )
            except YowAuthError as err:
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN, translation_key="invalid_auth"
                ) from err
            except YowUserNotFoundError:
                LOGGER.warning(
                    "User %s (%s) no longer exists on %s",
                    subentry.title,
                    user_id,
                    self.client.base_url,
                )
            except YowError as err:
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="update_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
        return result

    async def _async_update_user(
        self, user_id: int, previous: YowUserData | None
    ) -> YowUserData:
        """Fetch the newest readings and merge them into the known values."""
        known = dict(previous.latest) if previous else {}
        found: dict[str, YowMetricValue] = {}
        last_reading: YowReading | None = None
        available: list[str] = []
        name = previous.name if previous else str(user_id)
        cursor: str | None = None

        for page_number in range(MAX_PAGES):
            page = await self.client.async_get_readings(
                user_id, limit=PAGE_SIZE, cursor=cursor
            )
            if page_number == 0:
                name = page.user.name
                available = page.available_metrics
                last_reading = page.readings[0] if page.readings else None
            for reading in page.readings:
                for key, value in reading.metrics.items():
                    found.setdefault(
                        key,
                        YowMetricValue(
                            value=value,
                            measured_at=reading.measured_at,
                            time_trusted=reading.time_trusted,
                            ordering_time=reading.ordering_time,
                            scale=reading.scale,
                            reading_id=reading.id,
                        ),
                    )
            cursor = page.next_cursor
            # Body composition or heart rate may be older than the newest
            # groups. Keep paging until every metric has a value, but only
            # for metrics without a value from a previous refresh.
            missing = [key for key in available if key not in found | known]
            if not cursor or not missing:
                break

        latest = known
        for key, value in found.items():
            current = latest.get(key)
            if current is None or value.ordering_time >= current.ordering_time:
                latest[key] = value

        return YowUserData(
            user_id=user_id,
            name=name,
            available_metrics=available,
            latest=latest,
            last_reading=last_reading,
        )
