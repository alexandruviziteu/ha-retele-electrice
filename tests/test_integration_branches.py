"""Teste suplimentare: erori în coordinator, config flow, opțiuni și regula CNP pe stări."""

from __future__ import annotations

import logging
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
)

from custom_components.retele_electrice_ro.api import (
    ReteleApi,
    ReteleConnectionError,
    ReteleRateLimitError,
    ReteleResponseError,
)
from custom_components.retele_electrice_ro.const import (
    CONF_PRICE_PER_KWH,
    CONF_SCAN_INTERVAL,
    DOMAIN,
)

from .helpers import enable_identity_sensors
from .portal import FAKE_CNP, PASSWORD, POD, SERIAL, USERNAME

FORBIDDEN = (FAKE_CNP, SERIAL, "Nume Fictiv", "Strada Fictivă", PASSWORD)


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("patched_session")
async def test_no_personal_data_in_any_entity_state(
    hass: HomeAssistant, entry: MockConfigEntry, caplog: pytest.LogCaptureFixture
) -> None:
    """Regula CNP: nicio stare/atribut/registru/dispozitiv nu conține date personale."""
    caplog.set_level(logging.DEBUG)
    entry.add_to_hass(hass)
    enable_identity_sensors(hass, entry)
    await _setup(hass, entry)
    states = [s for s in hass.states.async_all() if s.entity_id.startswith("sensor.")]
    assert len(states) == 9
    # Seria și adresa apar doar în senzorii lor explicit de diagnostic.
    shown = [
        s
        for s in states
        if not s.entity_id.endswith(("_meter_serial", "_consumption_place_address"))
    ]
    dump = repr([(s.entity_id, s.state, dict(s.attributes)) for s in shown])
    registry = er.async_get(hass)
    dump += repr([e.as_partial_dict for e in registry.entities.values()])
    dump += repr(hass.config_entries.async_entries(DOMAIN)[0].options)
    from homeassistant.helpers import device_registry as dr

    dump += repr([d.dict_repr for d in dr.async_get(hass).devices.values()])
    for value in (FAKE_CNP, "Nume Fictiv", "Strada Fictivă"):
        assert value not in dump, value
    for value in FORBIDDEN[:4]:
        assert value not in caplog.text, value
    assert PASSWORD not in caplog.text


@pytest.mark.usefixtures("patched_session")
async def test_rate_limit_keeps_values_and_logs_warning(
    hass: HomeAssistant, entry: MockConfigEntry, caplog: pytest.LogCaptureFixture
) -> None:
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    last = coordinator.data
    err = ReteleRateLimitError("Portalul a limitat cererile (HTTP 429)", 120)
    with patch.object(coordinator.api, "async_fetch", AsyncMock(side_effect=err)):
        await coordinator.async_refresh()
    assert coordinator.last_update_success is False
    assert coordinator.data is last  # valorile bune rămân
    assert "429" in caplog.text and "120" in caplog.text


@pytest.mark.usefixtures("patched_session")
@pytest.mark.parametrize(
    "error", [ReteleConnectionError("HTTP 500"), ReteleResponseError("x")]
)
async def test_generic_errors_become_update_failed(
    hass: HomeAssistant, entry: MockConfigEntry, error: Exception
) -> None:
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    with patch.object(coordinator.api, "async_fetch", AsyncMock(side_effect=error)):
        await coordinator.async_refresh()
    assert coordinator.last_update_success is False
    assert entry.state is ConfigEntryState.LOADED
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert not flows  # fără reauth pentru erori de rețea/structură


@pytest.mark.usefixtures("patched_session")
async def test_single_auth_failure_then_success_resets_counter(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    fake, _ = portal
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    fake.login_ok = False
    fake.session_valid = False
    await coordinator.async_refresh()
    assert coordinator._auth_failures == 1
    fake.login_ok = True
    await coordinator.async_refresh()
    assert coordinator._auth_failures == 0 and coordinator.last_update_success
    fake.login_ok = False
    fake.session_valid = False
    await coordinator.async_refresh()  # un singur eșec nou: încă fără reauth
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


@pytest.mark.usefixtures("patched_session")
async def test_selected_pod_missing_from_account(hass: HomeAssistant, portal) -> None:
    fake, _ = portal
    fake.records = []
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USERNAME,
        data={"username": USERNAME, "password": PASSWORD, "pods": [POD]},
    )
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.usefixtures("patched_session")
async def test_history_failure_retried_after_one_hour_not_every_cycle(
    hass: HomeAssistant, entry: MockConfigEntry, portal, freezer
) -> None:
    fake, _ = portal
    fake.history = {"Result": "KO"}
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    calls = 0
    original = ReteleApi._fetch_pod

    async def counting(self, record, include_history):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += int(include_history)
        return await original(self, record, include_history)

    with patch.object(ReteleApi, "_fetch_pod", counting):
        freezer.tick(timedelta(minutes=30))
        await coordinator.async_refresh()
        assert calls == 0  # 30 min: încă nu se reîncearcă istoricul
        freezer.tick(timedelta(minutes=31))
        await coordinator.async_refresh()
        assert calls == 1  # peste o oră: reîncercare


@pytest.mark.usefixtures("patched_session")
async def test_history_failure_keeps_previous_reference(
    hass: HomeAssistant, entry: MockConfigEntry, portal, freezer
) -> None:
    fake, _ = portal
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    before = coordinator.data[POD].reference
    assert before is not None
    fake.history = {"Result": "KO"}
    freezer.tick(timedelta(hours=7))
    await coordinator.async_refresh()
    assert coordinator.data[POD].reference == before


@pytest.mark.usefixtures("patched_session")
async def test_scan_interval_option_is_used(hass: HomeAssistant, portal) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USERNAME,
        data={"username": USERNAME, "password": PASSWORD, "pods": [POD]},
        options={CONF_SCAN_INTERVAL: 90},
    )
    await _setup(hass, entry)
    assert entry.runtime_data.update_interval == timedelta(minutes=90)


# ------------------------------------------------------------------ config flow


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ReteleResponseError("structură"), "cannot_connect"),
        (RuntimeError("x"), "unknown"),
    ],
)
async def test_config_flow_other_errors(
    hass: HomeAssistant, error: Exception, expected: str
) -> None:
    with patch.object(ReteleApi, "async_list_pods", AsyncMock(side_effect=error)):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"username": USERNAME, "password": PASSWORD}
        )
    assert result["errors"] == {"base": expected}


async def test_config_flow_errors_do_not_log_password_or_username(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    with patch.object(
        ReteleApi, "async_list_pods", AsyncMock(side_effect=RuntimeError("x"))
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"username": USERNAME, "password": PASSWORD}
        )
    assert PASSWORD not in caplog.text


@pytest.mark.usefixtures("patched_session")
async def test_reauth_wrong_password_keeps_form(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "gresita"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data["password"] == PASSWORD


# ------------------------------------------------------------------ opțiuni


@pytest.mark.usefixtures("patched_session")
async def test_options_validation(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await _setup(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    for bad in (
        {CONF_SCAN_INTERVAL: 29, "reference_reading": "real"},
        {CONF_SCAN_INTERVAL: 60, "reference_reading": "real", CONF_PRICE_PER_KWH: 0},
        {CONF_SCAN_INTERVAL: 60, "reference_reading": "real", CONF_PRICE_PER_KWH: -1},
        {
            CONF_SCAN_INTERVAL: 60,
            "reference_reading": "real",
            CONF_PRICE_PER_KWH: "abc",
        },
    ):
        with pytest.raises(vol.Invalid):
            result["data_schema"](bad)


@pytest.mark.usefixtures("patched_session")
async def test_options_clear_price(hass: HomeAssistant, portal) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USERNAME,
        data={"username": USERNAME, "password": PASSWORD, "pods": [POD]},
        options={
            CONF_PRICE_PER_KWH: 1.5,
            CONF_SCAN_INTERVAL: 60,
            "reference_reading": "real",
        },
    )
    await _setup(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 60, "reference_reading": "real"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_PRICE_PER_KWH not in entry.options


@pytest.mark.usefixtures("patched_session")
async def test_stale_warning_threshold_is_three_cycles_and_resets(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    portal,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from .portal import INSTANT_OK

    fake, _ = portal
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    fake.instant = {"Result": "KO"}
    caplog.clear()
    for _ in range(2):
        await coordinator.async_refresh()
    assert "niciun index valid" not in caplog.text  # sub prag: fără avertisment
    await coordinator.async_refresh()
    assert caplog.text.count("niciun index valid") == 1  # exact la al treilea

    # revenire, apoi din nou 2 cicluri lipsă: contorul a fost resetat
    fake.instant = INSTANT_OK
    await coordinator.async_refresh()
    assert "din nou disponibil" in caplog.text
    caplog.clear()
    fake.instant = {"Result": "KO"}
    for _ in range(2):
        await coordinator.async_refresh()
    assert "niciun index valid" not in caplog.text
    await coordinator.async_refresh()
    assert caplog.text.count("niciun index valid") == 1


@pytest.mark.usefixtures("patched_session")
async def test_isolated_missing_index_resets_counter(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    portal,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from .portal import INSTANT_OK

    fake, _ = portal
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    caplog.clear()
    for ok in (False, False, True, False, False, True):
        fake.instant = INSTANT_OK if ok else {"Result": "KO"}
        await coordinator.async_refresh()
    assert "niciun index valid" not in caplog.text
