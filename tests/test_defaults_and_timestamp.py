"""Teste de acceptare pentru decizia utilizatorului (2026-11-30).

1. Citirea de referință implicită devine `any` („Orice tip"), ca „ultimul index" din portal.
2. Senzor nou `last_transmission` (TIMESTAMP): data și ora ultimei transmisii a contorului
   (`LAST_UPDATED` din portal), în fusul României.

Aceste teste cad până la implementare (vezi fișa Vlad → Dan).
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.retele_electrice_ro.const import (
    CONF_REFERENCE_READING,
    DEFAULT_REFERENCE_READING,
    DOMAIN,
)

from .portal import INSTANT_OK, PASSWORD, POD, USERNAME, pod_record

BUCHAREST = ZoneInfo("Europe/Bucharest")


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _state(hass: HomeAssistant, key: str):
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{POD}_{key}"
    )
    assert entity_id, key
    return hass.states.get(entity_id)


def _entry(options: dict | None = None) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=USERNAME,
        data={"username": USERNAME, "password": PASSWORD, "pods": [POD]},
        options=options or {},
    )


def test_default_reference_is_any() -> None:
    assert DEFAULT_REFERENCE_READING == "any"


@pytest.mark.usefixtures("patched_session")
async def test_without_option_uses_newest_reading_of_any_type(
    hass: HomeAssistant, portal
) -> None:
    await _setup(hass, _entry())
    ref = _state(hass, "reference_index")
    assert float(ref.state) == 8736.0
    assert ref.attributes["reading_type"] == "auto"
    assert float(_state(hass, "consumption_since_reading").state) == 26.306


@pytest.mark.usefixtures("patched_session")
async def test_real_is_still_selectable(hass: HomeAssistant, portal) -> None:
    await _setup(hass, _entry({CONF_REFERENCE_READING: "real"}))
    assert float(_state(hass, "reference_index").state) == 8582.0
    assert float(_state(hass, "consumption_since_reading").state) == 180.306


@pytest.mark.usefixtures("patched_session")
async def test_options_form_defaults_to_any(hass: HomeAssistant, portal) -> None:
    entry = _entry()
    await _setup(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    defaults = result["data_schema"]({})
    assert defaults[CONF_REFERENCE_READING] == "any"
    assert defaults["scan_interval"] == 60


@pytest.mark.usefixtures("patched_session")
async def test_last_transmission_is_timestamp_in_portal_timezone(
    hass: HomeAssistant, portal
) -> None:
    await _setup(hass, _entry())
    state = _state(hass, "last_transmission")
    assert state.attributes["device_class"] == SensorDeviceClass.TIMESTAMP
    parsed = dt_util.parse_datetime(state.state)
    assert parsed is not None and parsed.tzinfo is not None
    # INSTANT_OK: LAST_UPDATED = 30.11.2026 00:15:00, ora României
    assert parsed == datetime(2026, 11, 30, 0, 15, 0, tzinfo=BUCHAREST)


@pytest.mark.usefixtures("patched_session")
async def test_last_transmission_follows_newer_value_and_keeps_last_good(
    hass: HomeAssistant, portal
) -> None:
    fake, _ = portal
    entry = _entry()
    await _setup(hass, entry)
    newer = {
        **INSTANT_OK,
        "dataIstantValueList": [
            {
                **INSTANT_OK["dataIstantValueList"][0],
                "LAST_UPDATED": "30.11.2026 11:15:00",
            }
        ],
    }
    fake.instant = newer
    await entry.runtime_data.async_refresh()
    assert dt_util.parse_datetime(_state(hass, "last_transmission").state) == datetime(
        2026, 11, 30, 11, 15, 0, tzinfo=BUCHAREST
    )
    # indexul lipsește într-un ciclu: se păstrează ultima valoare bună, inclusiv ora
    fake.instant = {"Result": "KO"}
    await entry.runtime_data.async_refresh()
    assert dt_util.parse_datetime(_state(hass, "last_transmission").state) == datetime(
        2026, 11, 30, 11, 15, 0, tzinfo=BUCHAREST
    )


@pytest.mark.usefixtures("patched_session")
async def test_last_transmission_unknown_without_any_index(
    hass: HomeAssistant, portal
) -> None:
    fake, _ = portal
    fake.instant = {"Result": "KO"}
    await _setup(hass, _entry())
    assert _state(hass, "last_transmission").state == "unknown"


@pytest.mark.usefixtures("patched_session")
async def test_last_transmission_not_created_for_non_smart_pod(
    hass: HomeAssistant, portal
) -> None:
    fake, _ = portal
    fake.records = [pod_record(smart=False)]
    entry = _entry()
    await _setup(hass, entry)
    unique = f"{entry.entry_id}_{POD}_last_transmission"
    assert er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique) is None
