"""Sensors for YourOwnWeigh."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    UnitOfEnergy,
    UnitOfMass,
    UnitOfSpeed,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_USER_ID, DOMAIN, MANUFACTURER, SUBENTRY_TYPE_USER
from .coordinator import YowConfigEntry, YowCoordinator, YowUserData

PARALLEL_UPDATES = 0

BEATS_PER_MINUTE = "bpm"


def _mass(key: str) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.WEIGHT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        suggested_display_precision=2,
    )


# Keys follow the `metrics` object of the readings API.
METRIC_SENSORS: dict[str, SensorEntityDescription] = {
    description.key: description
    for description in (
        _mass("weight_kg"),
        _mass("fat_mass_kg"),
        SensorEntityDescription(
            key="fat_ratio_pct",
            translation_key="fat_ratio_pct",
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=PERCENTAGE,
            suggested_display_precision=2,
        ),
        _mass("fat_free_mass_kg"),
        _mass("muscle_mass_kg"),
        _mass("water_mass_kg"),
        _mass("bone_mass_kg"),
        SensorEntityDescription(
            key="heart_rate_bpm",
            translation_key="heart_rate_bpm",
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=BEATS_PER_MINUTE,
            suggested_display_precision=0,
        ),
        SensorEntityDescription(
            key="visceral_fat_index",
            translation_key="visceral_fat_index",
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=0,
        ),
        SensorEntityDescription(
            key="basal_metabolic_rate_kcal",
            translation_key="basal_metabolic_rate_kcal",
            state_class=SensorStateClass.MEASUREMENT,
            # Energy per day; the energy device class only allows totals.
            native_unit_of_measurement=UnitOfEnergy.KILO_CALORIE,
            suggested_display_precision=0,
        ),
        SensorEntityDescription(
            key="metabolic_age_years",
            translation_key="metabolic_age_years",
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfTime.YEARS,
            suggested_display_precision=0,
        ),
        SensorEntityDescription(
            key="pulse_wave_velocity_mps",
            translation_key="pulse_wave_velocity_mps",
            device_class=SensorDeviceClass.SPEED,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
            suggested_display_precision=2,
        ),
        SensorEntityDescription(
            key="vascular_age_years",
            translation_key="vascular_age_years",
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfTime.YEARS,
            suggested_display_precision=0,
        ),
    )
}


@dataclass(frozen=True, kw_only=True)
class YowUserSensorEntityDescription(SensorEntityDescription):
    """Describes a sensor derived from a user's newest reading."""

    value_fn: Callable[[YowUserData], datetime | str | None]


USER_SENSORS: tuple[YowUserSensorEntityDescription, ...] = (
    YowUserSensorEntityDescription(
        key="last_measurement",
        translation_key="last_measurement",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: (
            data.last_reading.measured_at if data.last_reading else None
        ),
    ),
    YowUserSensorEntityDescription(
        key="last_scale",
        translation_key="last_scale",
        entity_registry_enabled_default=False,
        value_fn=lambda data: data.last_reading.scale if data.last_reading else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: YowConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of all configured users."""
    coordinator = entry.runtime_data
    added: set[tuple[int, str]] = set()

    @callback
    def _async_add_new_entities() -> None:
        """Add entities for users and for metrics that appeared since setup."""
        for subentry in entry.subentries.values():
            if subentry.subentry_type != SUBENTRY_TYPE_USER:
                continue
            user_id: int = subentry.data[CONF_USER_ID]
            data = (coordinator.data or {}).get(user_id)
            new: list[SensorEntity] = []
            for description in USER_SENSORS:
                if (user_id, description.key) not in added:
                    added.add((user_id, description.key))
                    new.append(
                        YowUserSensor(coordinator, user_id, subentry.title, description)
                    )
            if data is not None:
                for key in [*data.available_metrics, *data.latest]:
                    description = METRIC_SENSORS.get(key)
                    if description is None or (user_id, key) in added:
                        continue
                    added.add((user_id, key))
                    new.append(
                        YowMetricSensor(
                            coordinator, user_id, subentry.title, description
                        )
                    )
            if new:
                async_add_entities(new, config_subentry_id=subentry.subentry_id)

    _async_add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_entities))


class YowEntity(CoordinatorEntity[YowCoordinator]):
    """Base entity bound to one household user."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: YowCoordinator,
        user_id: int,
        user_name: str,
        description: SensorEntityDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self._user_id = user_id
        entry = coordinator.config_entry
        base = entry.unique_id or entry.entry_id
        self._attr_unique_id = f"{base}_{user_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{base}_{user_id}")},
            name=user_name,
            manufacturer=MANUFACTURER,
            model="Household user",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=coordinator.client.base_url,
        )

    @property
    def user_data(self) -> YowUserData | None:
        """Return the coordinator data of this entity's user."""
        return (self.coordinator.data or {}).get(self._user_id)

    @property
    def available(self) -> bool:
        """Return if the user is known to the server."""
        return super().available and self.user_data is not None


class YowMetricSensor(YowEntity, SensorEntity):
    """Most recent value of one body metric."""

    async def async_added_to_hass(self) -> None:
        """Import the readings from before this sensor existed."""
        await super().async_added_to_hass()
        if (registry_entry := self.registry_entry) is not None:
            self.coordinator.history.async_request(
                self._user_id,
                registry_entry.unique_id,
                self.entity_id,
                self.entity_description,
                registry_entry.created_at,
            )

    @property
    def available(self) -> bool:
        """Return if a value of this metric has been received."""
        data = self.user_data
        return (
            super().available
            and data is not None
            and self.entity_description.key in data.latest
        )

    @property
    def native_value(self) -> float | None:
        """Return the metric value."""
        data = self.user_data
        if (
            data is None
            or (value := data.latest.get(self.entity_description.key)) is None
        ):
            return None
        return value.value

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return when and where the value was measured."""
        data = self.user_data
        if (
            data is None
            or (value := data.latest.get(self.entity_description.key)) is None
        ):
            return None
        return {
            "measured_at": value.measured_at.isoformat(),
            "time_trusted": value.time_trusted,
            "scale": value.scale,
            "reading_id": value.reading_id,
        }


class YowUserSensor(YowEntity, SensorEntity):
    """Sensor describing a user's newest measurement group."""

    entity_description: YowUserSensorEntityDescription

    @property
    def native_value(self) -> datetime | str | None:
        """Return the value."""
        data = self.user_data
        return self.entity_description.value_fn(data) if data else None
