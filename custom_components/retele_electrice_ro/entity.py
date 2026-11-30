"""Entitate de bază per loc de consum (POD)."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import PodData, ReteleCoordinator


class RetelePodEntity(CoordinatorEntity[ReteleCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: ReteleCoordinator, pod: str, key: str) -> None:
        super().__init__(coordinator)
        self._pod = pod
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{pod}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry_id}_{pod}")},
            name=f"Rețele Electrice {pod[-4:]}",
            manufacturer="Alexandru Viziteu",
            model="Rețele Electrice România",
        )

    @property
    def pod_data(self) -> PodData | None:
        return (self.coordinator.data or {}).get(self._pod)

    @property
    def available(self) -> bool:
        return super().available and self.pod_data is not None
