"""Senzori per loc de consum."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ReteleConfigEntry
from .coordinator import PodData, ReteleCoordinator
from .entity import RetelePodEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class ReteleSensorDescription(SensorEntityDescription):
    value_fn: Callable[[PodData], Any]
    attrs_fn: Callable[[PodData], dict[str, Any]] | None = None
    needs_smart_meter: bool = True


def _instant_attrs(d: PodData) -> dict[str, Any]:
    if d.instant is None:
        return {}
    return {
        "last_updated": d.instant.last_updated.isoformat()
        if d.instant.last_updated
        else None,
        "reading_date": d.instant.reading_date.isoformat()
        if d.instant.reading_date
        else None,
    }


def _reference_attrs(d: PodData) -> dict[str, Any]:
    if d.reference is None:
        return {}
    return {
        "reading_date": d.reference.reading_date.isoformat(),
        "reading_type": d.reference.reading_type,
    }


SENSORS: tuple[ReteleSensorDescription, ...] = (
    ReteleSensorDescription(
        key="meter_index",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
        value_fn=lambda d: d.instant.index_kwh if d.instant else None,
        attrs_fn=_instant_attrs,
    ),
    ReteleSensorDescription(
        key="last_transmission",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: d.instant.last_updated if d.instant else None,
    ),
    ReteleSensorDescription(
        key="reference_index",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
        value_fn=lambda d: d.reference.index_kwh if d.reference else None,
        attrs_fn=_reference_attrs,
    ),
    ReteleSensorDescription(
        key="consumption_since_reading",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        value_fn=lambda d: d.consumption_kwh,
    ),
    ReteleSensorDescription(
        key="estimated_cost",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="RON",
        suggested_display_precision=2,
        value_fn=lambda d: d.cost,
    ),
    ReteleSensorDescription(
        key="location_details",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.details.get("contract_type"),
        attrs_fn=lambda d: dict(d.details),
        needs_smart_meter=False,
    ),
    ReteleSensorDescription(
        key="meter_type",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.details.get("meter_type"),
        needs_smart_meter=False,
    ),
    ReteleSensorDescription(
        key="meter_serial",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda d: d.identity.get("meter_serial"),
        needs_smart_meter=False,
    ),
    ReteleSensorDescription(
        key="address",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda d: d.identity.get("address"),
        needs_smart_meter=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReteleConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities = [
        ReteleSensor(coordinator, pod, description)
        for pod, data in (coordinator.data or {}).items()
        for description in SENSORS
        if data.smart_meter or not description.needs_smart_meter
    ]
    async_add_entities(entities)


class ReteleSensor(RetelePodEntity, SensorEntity):
    entity_description: ReteleSensorDescription

    def __init__(
        self,
        coordinator: ReteleCoordinator,
        pod: str,
        description: ReteleSensorDescription,
    ) -> None:
        super().__init__(coordinator, pod, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        data = self.pod_data
        return self.entity_description.value_fn(data) if data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.pod_data
        fn = self.entity_description.attrs_fn
        return fn(data) if data and fn else None
