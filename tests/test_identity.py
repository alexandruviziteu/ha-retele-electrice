"""Seria și adresa (senzori de diagnostic ceruți de utilizator): unde au voie și unde nu.

Valorile sunt fictive. Regula: apar DOAR ca stare a celor doi senzori de identificare.
Nu apar în loguri (nici debug), în atributele altor senzori, în registre, în opțiuni,
în excepții sau în `entry.data`. CNP-ul nu apare nicăieri.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.retele_electrice_ro.api import (
    ReteleApi,
    ReteleConnectionError,
    ReteleRateLimitError,
    _identity,
)
from custom_components.retele_electrice_ro.const import DOMAIN

from .helpers import enable_identity_sensors
from .portal import (
    FAKE_CNP,
    INSTANT_OK,
    PASSWORD,
    POD,
    USERNAME,
    pod_record,
)

IDENTITY_SERIAL = "SER12345"
IDENTITY_ADDRESS = "Str. Fictiva 1, Oras Fictiv"
SECRETS = (FAKE_CNP, "Nume Fictiv", "Strada Fictivă", "TESTSERIAL", PASSWORD)
IDENTITY = (IDENTITY_SERIAL, IDENTITY_ADDRESS, "Str. Fictiva")
IDENTITY_KEYS = ("_meter_serial", "_consumption_place_address")


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _sensor_states(hass: HomeAssistant) -> list:
    return [s for s in hass.states.async_all() if s.entity_id.startswith("sensor.")]


# ------------------------------------------------------------------ _identity (pur)


def test_identity_from_dedicated_field() -> None:
    assert _identity(pod_record()) == {
        "meter_serial": IDENTITY_SERIAL,
        "address": IDENTITY_ADDRESS,
    }


def test_identity_ignores_other_personal_fields() -> None:
    result = _identity(pod_record())
    flat = repr(result)
    for secret in SECRETS:
        assert secret not in flat


def test_identity_address_fallback_from_parts() -> None:
    record = pod_record()
    record.pop("POD_Address__c")
    record.update(
        {
            "Description_Street__c": "Str. Test",
            "House_Number__c": 7,
            "City__c": "Oras Fictiv",
            "County__c": "  ",  # gol: se omite
        }
    )
    assert _identity(record)["address"] == "Str. Test, 7, Oras Fictiv"


@pytest.mark.parametrize(
    "bad", [None, "", "   ", 5, ["x"], {"a": 1}], ids=lambda v: repr(v)
)
def test_identity_rejects_non_string_or_empty(bad: object) -> None:
    record = pod_record()
    record["EA_METER_SERIE__c"] = bad
    record["POD_Address__c"] = bad
    assert _identity(record) == {}


def test_identity_strips_whitespace() -> None:
    record = pod_record()
    record["EA_METER_SERIE__c"] = "  SER1  "
    assert _identity(record)["meter_serial"] == "SER1"


# ------------------------------------------------------------------ senzori


@pytest.mark.usefixtures("patched_session")
async def test_identity_sensors_show_values_and_nothing_else(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    entry.add_to_hass(hass)
    enable_identity_sensors(hass, entry)
    await _setup(hass, entry)
    states = {s.entity_id: s for s in _sensor_states(hass)}
    serial = next(s for e, s in states.items() if e.endswith("_meter_serial"))
    address = next(
        s for e, s in states.items() if e.endswith("_consumption_place_address")
    )
    assert serial.state == IDENTITY_SERIAL and address.state == IDENTITY_ADDRESS
    allowed = {"friendly_name", "icon"}
    assert set(serial.attributes) <= allowed
    assert set(address.attributes) <= allowed


@pytest.mark.usefixtures("patched_session")
async def test_identity_not_in_other_sensors_registries_or_options(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    await _setup(hass, entry)
    others = [
        s for s in _sensor_states(hass) if not s.entity_id.endswith(IDENTITY_KEYS)
    ]
    assert len(others) == 7
    dump = repr([(s.entity_id, s.state, dict(s.attributes)) for s in others])
    dump += repr([e.as_partial_dict for e in er.async_get(hass).entities.values()])
    dump += repr([d.dict_repr for d in dr.async_get(hass).devices.values()])
    cfg = hass.config_entries.async_entries(DOMAIN)[0]
    dump += repr(dict(cfg.options))
    dump += repr({k: v for k, v in cfg.data.items() if k != "password"})
    for value in (*IDENTITY, *SECRETS):
        assert value not in dump, value


@pytest.mark.usefixtures("patched_session")
async def test_identity_and_secrets_not_in_logs_on_any_path(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    portal,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake, _ = portal
    caplog.set_level(logging.DEBUG)
    entry.add_to_hass(hass)
    enable_identity_sensors(hass, entry)
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    await coordinator.async_refresh()

    # structură Visualforce schimbată / răspuns KO / 429 / rețea căzută
    fake.instant = {"Result": "KO", "ErrorMessage": f"{IDENTITY_SERIAL} {FAKE_CNP}"}
    fake.history = {"Result": "KO", "ErrorMessage": IDENTITY_ADDRESS}
    for _ in range(4):  # trece și de pragul avertismentului de portal schimbat
        await coordinator.async_refresh()
    fake.instant = INSTANT_OK
    for error in (
        ReteleRateLimitError("HTTP 429", 60),
        ReteleConnectionError("HTTP 500"),
    ):
        with patch.object(coordinator.api, "async_fetch", AsyncMock(side_effect=error)):
            await coordinator.async_refresh()
    fake.login_ok = False
    fake.session_valid = False
    await coordinator.async_refresh()

    for value in (*IDENTITY, *SECRETS):
        assert value not in caplog.text, value


@pytest.mark.usefixtures("patched_session")
async def test_non_smart_pod_gets_only_non_reading_sensors(
    hass: HomeAssistant, portal
) -> None:
    fake, _ = portal
    fake.records = [pod_record(smart=False)]
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USERNAME,
        data={"username": USERNAME, "password": PASSWORD, "pods": [POD]},
    )
    await _setup(hass, entry)
    keys = sorted(
        s.entity_id.split(".")[1].removeprefix("retele_electrice_" + POD.lower() + "_")
        for s in _sensor_states(hass)
    )
    assert len(keys) == 2  # detalii, tip contor (serie/adresă: dezactivate implicit)
    assert not any(
        "index" in k or "cost" in k or "consumption_since" in k for k in keys
    )


def test_pod_data_repr_does_not_carry_identity() -> None:
    """Un `repr(coordinator.data)` accidental în log nu trebuie să scurgă identitatea."""
    from custom_components.retele_electrice_ro.coordinator import PodData

    data = PodData(
        pod=POD,
        details={},
        identity={"meter_serial": IDENTITY_SERIAL, "address": IDENTITY_ADDRESS},
        smart_meter=True,
        instant=None,
        history=None,
        reference=None,
        consumption_kwh=None,
        cost=None,
    )
    assert IDENTITY_SERIAL not in repr(data)
    assert IDENTITY_ADDRESS not in repr(data)


async def test_api_fetch_returns_identity_without_cnp(api: ReteleApi) -> None:
    result = await api.async_fetch([POD], include_history=False)
    snap = result[POD]
    assert snap.identity == {
        "meter_serial": IDENTITY_SERIAL,
        "address": IDENTITY_ADDRESS,
    }
    assert FAKE_CNP not in repr(snap)
