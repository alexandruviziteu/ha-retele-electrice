"""Teste pentru coordinator, config flow și senzori."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.retele_electrice_ro.api import (
    InstantReading,
    OfficialReading,
)
from custom_components.retele_electrice_ro.const import (
    CONF_PRICE_PER_KWH,
    CONF_REFERENCE_READING,
    DOMAIN,
)
from custom_components.retele_electrice_ro.coordinator import (
    compute_consumption,
    compute_cost,
)

from .helpers import enable_identity_sensors
from .portal import FAKE_CNP, INSTANT_OK, PASSWORD, POD, USERNAME


def _instant(v: float) -> InstantReading:
    return InstantReading(v, None, None)


def _ref(v: float) -> OfficialReading:
    return OfficialReading(v, dt_util.now().date(), "real")


def test_consumption_and_cost_formulas() -> None:
    assert compute_consumption(_instant(8762.306), _ref(8582.0)) == 180.306
    assert compute_consumption(_instant(8500.0), _ref(8582.0)) is None  # fără clamp
    assert compute_consumption(None, _ref(1.0)) is None
    assert compute_consumption(_instant(1.0), None) is None
    assert compute_cost(100.0, 1.5) == 150.0
    assert compute_cost(100.0, None) is None
    assert compute_cost(None, 1.5) is None
    assert compute_cost(33.333, 1.0) == 33.33


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _state(hass: HomeAssistant, key: str):
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor",
        DOMAIN,
        f"{hass.config_entries.async_entries(DOMAIN)[0].entry_id}_{POD}_{key}",
    )
    assert entity_id, key
    return hass.states.get(entity_id)


@pytest.mark.usefixtures("patched_session")
async def test_setup_and_sensors(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    enable_identity_sensors(hass, entry)
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert float(_state(hass, "meter_index").state) == 8762.306
    assert float(_state(hass, "reference_index").state) == 8736.0  # `any` implicit
    assert _state(hass, "reference_index").attributes["reading_type"] == "auto"
    assert float(_state(hass, "consumption_since_reading").state) == 26.306
    assert _state(hass, "estimated_cost").state == "unknown"  # fără preț
    assert _state(hass, "location_details").state == "Casnic"
    details = _state(hass, "location_details").attributes
    assert FAKE_CNP not in repr(dict(details)) and "Nume Fictiv" not in repr(
        dict(details)
    )
    assert _state(hass, "meter_serial").state == "SER12345"
    assert _state(hass, "address").state == "Str. Fictiva 1, Oras Fictiv"


@pytest.mark.usefixtures("patched_session")
async def test_option_any_and_price(hass: HomeAssistant, portal) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USERNAME,
        data={"username": USERNAME, "password": PASSWORD, "pods": [POD]},
        options={CONF_REFERENCE_READING: "any", CONF_PRICE_PER_KWH: 1.5},
    )
    await _setup(hass, entry)
    assert float(_state(hass, "reference_index").state) == 8736.0
    assert float(_state(hass, "consumption_since_reading").state) == 26.306
    assert float(_state(hass, "estimated_cost").state) == 39.46


@pytest.mark.usefixtures("patched_session")
async def test_no_real_reading_is_unknown(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    fake, _ = portal
    fake.history = {**fake.history, "XML_Readings": fake.history["XML_Readings"][:1]}
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USERNAME,
        data=dict(entry.data),
        options={CONF_REFERENCE_READING: "real"},
    )
    await _setup(hass, entry)
    assert _state(hass, "reference_index").state == "unknown"
    assert _state(hass, "consumption_since_reading").state == "unknown"


@pytest.mark.usefixtures("patched_session")
async def test_history_refreshed_only_every_6h(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    fake, _ = portal
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    history_calls = lambda: sum(1 for p in fake.vf_params if p.startswith(",,"))
    assert history_calls() == 1
    coordinator._history_at = dt_util.utcnow() - timedelta(hours=5)
    await coordinator.async_refresh()
    assert history_calls() == 1  # sub 6 ore: doar indexul instant
    coordinator._history_at = dt_util.utcnow() - timedelta(hours=6, minutes=1)
    await coordinator.async_refresh()
    assert history_calls() == 2


@pytest.mark.usefixtures("patched_session")
async def test_invalid_index_keeps_last_value(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    fake, _ = portal
    await _setup(hass, entry)
    fake.instant = {
        "Result": "OK",
        "dataIstantValueList": [
            {"energyReadingList": [{"ENERGY_TYPE": "EA", "VALUE": "0"}]}
        ],
    }
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert float(_state(hass, "meter_index").state) == 8762.306


@pytest.mark.usefixtures("patched_session")
async def test_login_failure_first_setup_retries(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    fake, _ = portal
    fake.login_ok = False
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.usefixtures("patched_session")
async def test_two_consecutive_login_failures_start_reauth(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    fake, _ = portal
    await _setup(hass, entry)
    fake.login_ok = False
    fake.session_valid = False
    for _ in range(2):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert any(f["context"]["source"] == "reauth" for f in flows)


@pytest.mark.usefixtures("patched_session")
async def test_cnp_not_in_logs_or_coordinator_data(
    hass: HomeAssistant, entry: MockConfigEntry, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    await _setup(hass, entry)
    assert FAKE_CNP not in caplog.text
    assert FAKE_CNP not in repr(entry.runtime_data.data)
    assert "TESTSERIAL" not in repr(entry.runtime_data.data)


@pytest.mark.usefixtures("patched_session")
async def test_config_flow_success(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "User@Example.com", "password": PASSWORD}
    )
    assert result["step_id"] == "select_pods"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"pods": [POD]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["username"] == "user@example.com"
    assert result["result"].unique_id == "user@example.com"


@pytest.mark.usefixtures("patched_session")
async def test_config_flow_invalid_auth_then_recovery(
    hass: HomeAssistant, portal
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": USERNAME, "password": "gresita"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": USERNAME, "password": PASSWORD}
    )
    assert result["step_id"] == "select_pods"


@pytest.mark.usefixtures("patched_session")
async def test_config_flow_cannot_connect_and_no_pods(
    hass: HomeAssistant, portal
) -> None:
    fake, _ = portal
    fake.status_override = 500
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": USERNAME, "password": PASSWORD}
    )
    assert result["errors"] == {"base": "cannot_connect"}
    fake.status_override = None
    fake.records = []
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": USERNAME, "password": PASSWORD}
    )
    assert result["errors"] == {"base": "no_pods"}


@pytest.mark.usefixtures("patched_session")
async def test_config_flow_duplicate(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": USERNAME.upper(), "password": PASSWORD}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.usefixtures("patched_session")
async def test_reauth_flow(hass: HomeAssistant, entry: MockConfigEntry, portal) -> None:
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "gresita"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    with patch.object(hass.config_entries, "async_schedule_reload"):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": PASSWORD}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"


@pytest.mark.usefixtures("patched_session")
async def test_options_flow(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await _setup(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"scan_interval": 90, "reference_reading": "any", "price_per_kwh": 1.2},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["scan_interval"] == 90
    assert entry.options["reference_reading"] == "any"
    assert entry.options["price_per_kwh"] == 1.2
    # preț lipsă/0 => ieșit din opțiuni
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 90, "reference_reading": "real"}
    )
    assert "price_per_kwh" not in entry.options


@pytest.mark.usefixtures("patched_session")
async def test_warning_once_after_repeated_missing_index(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    portal,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake, _ = portal
    await _setup(hass, entry)
    fake.instant = {"Result": "KO", "ErrorMessage": "x"}
    caplog.clear()
    for _ in range(5):
        await entry.runtime_data.async_refresh()
    warnings = [r for r in caplog.records if "niciun index valid" in r.getMessage()]
    assert len(warnings) == 1
    assert float(_state(hass, "meter_index").state) == 8762.306  # ultima valoare
    fake.instant = INSTANT_OK
    await entry.runtime_data.async_refresh()
    assert "din nou disponibil" in caplog.text


async def test_silent_expiry_recovers_without_unavailable(
    hass, entry, portal, patched_session
) -> None:
    """Regresie: sesiune expirată tăcut nu lasă entitățile Unavailable."""
    fake, _ = portal
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    fake.silent_expiry = True
    fake.session_valid = False
    await entry.runtime_data.async_refresh()
    assert entry.runtime_data.last_update_success
    assert fake.logins == 2
