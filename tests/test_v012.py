"""v0.1.2: interval minim 60, senzori de identificare dezactivați implicit,
nume de device scurt, linie INFO la login. Valori fictive."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import InvalidData
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.retele_electrice_ro.api import ReteleApi
from custom_components.retele_electrice_ro.const import (
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
)

from .helpers import enable_identity_sensors
from .portal import FAKE_CNP, PASSWORD, POD, SERIAL, TOKEN, USERNAME

ROOT = Path(__file__).resolve().parent.parent
IDENTITY_SUFFIXES = ("_meter_serial", "_consumption_place_address")


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _entry(options: dict | None = None) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=USERNAME,
        data={"username": USERNAME, "password": PASSWORD, "pods": [POD]},
        options=options or {},
    )


# ------------------------------------------------------------ interval minim


def test_minimum_interval_is_60_and_default_is_not_below() -> None:
    assert MIN_SCAN_INTERVAL == 60
    assert DEFAULT_SCAN_INTERVAL >= MIN_SCAN_INTERVAL


@pytest.mark.usefixtures("patched_session")
@pytest.mark.parametrize("saved", [1, 30, 59])
async def test_saved_value_below_minimum_runs_as_minimum(
    hass: HomeAssistant, portal, saved: int
) -> None:
    entry = _entry({CONF_SCAN_INTERVAL: saved})
    await _setup(hass, entry)
    assert entry.runtime_data.update_interval.total_seconds() == 60 * 60
    assert entry.options[CONF_SCAN_INTERVAL] == saved  # intrarea nu e rescrisă


@pytest.mark.usefixtures("patched_session")
async def test_value_above_minimum_is_kept(hass: HomeAssistant, portal) -> None:
    entry = _entry({CONF_SCAN_INTERVAL: 120})
    await _setup(hass, entry)
    assert entry.runtime_data.update_interval.total_seconds() == 120 * 60


@pytest.mark.usefixtures("patched_session")
async def test_options_flow_rejects_below_minimum(hass: HomeAssistant, portal) -> None:
    entry = _entry()
    await _setup(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_SCAN_INTERVAL: 59, "reference_reading": "any"}
        )
    ok = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 60, "reference_reading": "any"}
    )
    assert ok["type"] == "create_entry" and ok["data"][CONF_SCAN_INTERVAL] == 60


@pytest.mark.usefixtures("patched_session")
async def test_options_form_default_is_clamped_for_old_saved_value(
    hass: HomeAssistant, portal
) -> None:
    entry = _entry({CONF_SCAN_INTERVAL: 30})
    await _setup(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    marker = next(k for k in result["data_schema"].schema if k == CONF_SCAN_INTERVAL)
    assert marker.default() == 60
    # trimiterea formularului cu valorile implicite trebuie să treacă validarea
    ok = await hass.config_entries.options.async_configure(
        result["flow_id"], {"reference_reading": "any"}
    )
    assert ok["type"] == "create_entry" and ok["data"][CONF_SCAN_INTERVAL] == 60


def test_texts_and_readme_state_the_new_minimum() -> None:
    for lang in ("en", "ro"):
        text = (
            ROOT / f"custom_components/retele_electrice_ro/translations/{lang}.json"
        ).read_text(encoding="utf-8")
        assert "60" in text and not re.search(r"\b30 (min|de min)", text)
    assert "minim 60" in (ROOT / "README.md").read_text(encoding="utf-8")


# ------------------------------------------- senzori de identificare implicit off


@pytest.mark.usefixtures("patched_session")
async def test_identity_sensors_disabled_by_default_on_new_install(
    hass: HomeAssistant, portal
) -> None:
    entry = _entry()
    await _setup(hass, entry)
    registry = er.async_get(hass)
    by_suffix = {
        e.entity_id: e
        for e in registry.entities.values()
        if e.entity_id.endswith(IDENTITY_SUFFIXES)
    }
    assert len(by_suffix) == 2
    for reg in by_suffix.values():
        assert reg.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(reg.entity_id) is None
    # restul senzorilor (inclusiv „Tip contor”) rămân activi
    meter_type = next(
        e for e in registry.entities.values() if e.entity_id.endswith("_meter_type")
    )
    assert meter_type.disabled_by is None
    assert hass.states.get(meter_type.entity_id) is not None
    # nicio valoare de identificare nu ajunge în baza de entități
    assert SERIAL not in repr([e.as_partial_dict for e in registry.entities.values()])


@pytest.mark.usefixtures("patched_session")
async def test_existing_enabled_identity_sensors_stay_enabled(
    hass: HomeAssistant, portal
) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    enable_identity_sensors(hass, entry)  # intrare creată de o versiune veche
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    for e in registry.entities.values():
        if e.entity_id.endswith(IDENTITY_SUFFIXES):
            assert e.disabled_by is None
            assert hass.states.get(e.entity_id) is not None


@pytest.mark.usefixtures("patched_session")
async def test_user_disabled_state_survives_reload(hass: HomeAssistant, portal) -> None:
    entry = _entry()
    await _setup(hass, entry)
    registry = er.async_get(hass)
    target = next(
        e for e in registry.entities.values() if e.entity_id.endswith("_meter_type")
    )
    registry.async_update_entity(
        target.entity_id, disabled_by=er.RegistryEntryDisabler.USER
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert (
        registry.async_get(target.entity_id).disabled_by
        is er.RegistryEntryDisabler.USER
    )


# ------------------------------------------------------------- nume device


@pytest.mark.usefixtures("patched_session")
async def test_device_name_has_only_last_four_pod_characters(
    hass: HomeAssistant, portal
) -> None:
    entry = _entry()
    await _setup(hass, entry)
    devices = list(dr.async_get(hass).devices.values())
    assert len(devices) == 1
    assert devices[0].name == f"Rețele Electrice {POD[-4:]}"
    assert POD not in devices[0].name
    # unique_id-urile rămân neschimbate
    registry = er.async_get(hass)
    uids = {e.unique_id for e in registry.entities.values()}
    assert f"{entry.entry_id}_{POD}_meter_index" in uids
    assert (DOMAIN, f"{entry.entry_id}_{POD}") in devices[0].identifiers


@pytest.mark.usefixtures("patched_session")
async def test_existing_entity_ids_and_old_device_name_are_handled(
    hass: HomeAssistant, portal
) -> None:
    """Entity ID-ul existent se păstrează; device-ul vechi primește numele scurt."""
    entry = _entry()
    entry.add_to_hass(hass)
    old_name = f"Rețele Electrice {POD}"
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"{entry.entry_id}_{POD}")},
        name=old_name,
    )
    old_id = f"sensor.retele_electrice_{POD.lower()}_instant_index"
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}_{POD}_meter_index",
        config_entry=entry,
        device_id=device.id,
        suggested_object_id=old_id.split(".")[1],
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert (
        registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_{POD}_meter_index"
        )
        == old_id
    )
    assert hass.states.get(old_id) is not None
    assert (
        dr.async_get(hass).async_get(device.id).name == f"Rețele Electrice {POD[-4:]}"
    )


def test_docs_do_not_show_a_real_looking_pod() -> None:
    for name in ("README.md", "CHANGELOG.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not re.search(r"RO\d{3}E\d{6,}", text), name


# ------------------------------------------------------------ INFO la login


async def test_login_logged_at_info_without_secrets(
    api: ReteleApi, portal, caplog: pytest.LogCaptureFixture
) -> None:
    fake, _ = portal
    caplog.set_level(logging.INFO)
    await api.async_fetch([POD], include_history=False)
    await api.async_fetch([POD], include_history=False)  # sesiune reutilizată
    lines = [r for r in caplog.records if r.name.endswith(".api")]
    assert len(lines) == 1 and lines[0].levelno == logging.INFO
    assert "prima sesiune" in lines[0].getMessage()

    fake.session_valid = False
    fake.silent_expiry = True
    await api.async_fetch([POD], include_history=False)
    lines = [r for r in caplog.records if r.name.endswith(".api")]
    assert len(lines) == 2
    assert "sesiunea anterioară a durat" in lines[1].getMessage()

    ours = " ".join(
        r.getMessage() for r in caplog.records if "retele_electrice_ro" in r.name
    )
    assert ours  # logurile serverului de test (aiohttp.access) nu se numără
    for secret in (PASSWORD, USERNAME, FAKE_CNP, TOKEN, SERIAL, POD, "__Host", "aura"):
        assert secret not in ours, secret


async def test_failed_login_is_not_logged_as_success(
    api: ReteleApi, portal, caplog: pytest.LogCaptureFixture
) -> None:
    fake, _ = portal
    fake.login_ok = False
    caplog.set_level(logging.INFO)
    with pytest.raises(Exception):  # noqa: B017
        await api.async_fetch([POD], include_history=False)
    assert not [r for r in caplog.records if "reușit" in r.getMessage()]


# ------------------------------------------------------------ card „Device info”


@pytest.mark.usefixtures("patched_session")
async def test_device_card_shows_model_by_manufacturer(
    hass: HomeAssistant, portal
) -> None:
    entry = _entry()
    await _setup(hass, entry)
    (device,) = dr.async_get(hass).devices.values()
    assert device.model == "Rețele Electrice România"
    assert device.manufacturer == "Alexandru Viziteu"
    assert f"{device.model} by {device.manufacturer}" == (
        "Rețele Electrice România by Alexandru Viziteu"
    )


@pytest.mark.usefixtures("patched_session")
@pytest.mark.parametrize(
    ("old_manufacturer", "old_model"),
    [
        ("Rețele Electrice România", "Loc de consum"),  # valorile din v0.1.2
        ("Alexandru Viziteu", "Rețele Electrice"),  # valorile din v0.1.3
    ],
)
async def test_existing_device_gets_new_manufacturer_and_model_on_setup(
    hass: HomeAssistant, portal, old_manufacturer: str, old_model: str
) -> None:
    entry = _entry()
    entry.add_to_hass(hass)
    old = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"{entry.entry_id}_{POD}")},
        name=f"Rețele Electrice {POD[-4:]}",
        manufacturer=old_manufacturer,
        model=old_model,
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    new = dr.async_get(hass).async_get(old.id)
    assert new.manufacturer == "Alexandru Viziteu"
    assert new.model == "Rețele Electrice România"
    assert len(dr.async_get(hass).devices) == 1  # același device, nu unul nou
    assert new.identifiers == old.identifiers and new.name == old.name
