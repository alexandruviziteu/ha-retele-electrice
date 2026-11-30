"""Ajutoare de test comune; valori fictive."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.retele_electrice_ro.const import DOMAIN

from .portal import POD


def enable_identity_sensors(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Simulează utilizatorul care a activat serie și adresă (înainte de setup)."""
    registry = er.async_get(hass)
    for key, object_id in (
        ("meter_serial", "meter_serial"),
        ("address", "consumption_place_address"),
    ):
        registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{entry.entry_id}_{POD}_{key}",
            config_entry=entry,
            suggested_object_id=f"retele_electrice_{POD.lower()}_{object_id}",
            disabled_by=None,
        )
