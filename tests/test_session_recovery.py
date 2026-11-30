"""Sesiune expirată tăcut / listă de POD-uri goală: recuperare, limite de login, fără reauth fals.

Valori fictive. Verificăm scenariul de bază (expirare), varianta „listă goală tranzitorie"
(portal sub încărcare), cât de multe login-uri se fac pe ciclu și că regula CNP rămâne
valabilă pe noile căi.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.retele_electrice_ro.api import ReteleApi
from custom_components.retele_electrice_ro.const import DOMAIN

from .portal import FAKE_CNP, PASSWORD, POD, pod_record

IDENTITY = ("SER12345", "Str. Fictiva 1, Oras Fictiv")


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _reauth_flows(hass: HomeAssistant) -> list:
    return [
        f
        for f in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if f["context"]["source"] == "reauth"
    ]


# ------------------------------------------------------------------ nivel API


async def test_transient_empty_list_with_valid_session_one_relogin(
    api: ReteleApi, portal
) -> None:
    """Portal sub încărcare: o listă goală, apoi normal. Un singur login nou, date primite."""
    fake, _ = portal
    await api.async_fetch([POD], include_history=False)
    assert fake.logins == 1
    real = ReteleApi._pod_records
    calls = {"n": 0}

    async def flaky(self):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        return [] if calls["n"] == 1 else await real(self)

    with patch.object(ReteleApi, "_pod_records", flaky):
        result = await api.async_fetch([POD], include_history=False)
    assert POD in result
    assert fake.logins == 2  # exact un login suplimentar
    assert api._authenticated  # sesiunea nouă rămâne valabilă pentru ciclul următor


async def test_persistent_empty_list_is_one_login_per_cycle_never_more(
    api: ReteleApi, portal
) -> None:
    fake, _ = portal
    await api.async_fetch([POD], include_history=False)
    fake.records = []
    for cycle in range(1, 4):
        before = fake.logins
        assert await api.async_fetch([POD], include_history=False) == {}
        assert fake.logins - before == 1, f"ciclul {cycle}"
    fake.records = [pod_record()]
    result = await api.async_fetch([POD], include_history=False)
    assert POD in result  # recuperare imediată când portalul revine
    before = fake.logins
    await api.async_fetch([POD], include_history=False)
    assert fake.logins == before  # sesiunea valabilă e reutilizată din nou


async def test_selected_pod_missing_but_account_not_empty_keeps_logging_in_once_per_cycle(
    api: ReteleApi, portal
) -> None:
    """Cont ne-gol, dar POD-ul ales dispărut: rezultat gol, login nou la ciclul următor."""
    fake, _ = portal
    await api.async_fetch([POD], include_history=False)
    for _ in range(2):
        before = fake.logins
        assert await api.async_fetch(["ROFAKEOTHERPOD"], include_history=False) == {}
        assert fake.logins - before <= 1


async def test_empty_after_fresh_login_does_not_try_second_login_in_same_cycle(
    api: ReteleApi, portal
) -> None:
    fake, _ = portal
    fake.records = []
    assert await api.async_fetch([POD], include_history=False) == {}
    assert fake.logins == 1


async def test_silent_expiry_then_rate_limited_login_does_not_loop(
    api: ReteleApi, portal
) -> None:
    from custom_components.retele_electrice_ro.api import ReteleRateLimitError

    fake, _ = portal
    await api.async_fetch([POD], include_history=False)
    fake.silent_expiry = True
    fake.session_valid = False
    with (
        patch.object(
            api, "_login", AsyncMock(side_effect=ReteleRateLimitError("HTTP 429", 60))
        ) as login,
        pytest.raises(ReteleRateLimitError),
    ):
        await api.async_fetch([POD], include_history=False)
    assert login.await_count == 1  # o singură încercare pe ciclu
    assert not api._authenticated  # ciclul următor reia login-ul
    result = await api.async_fetch([POD], include_history=False)
    assert POD in result


# ------------------------------------------------------------------ nivel integrare


@pytest.mark.usefixtures("patched_session")
async def test_overnight_style_many_cycles_with_expiry_each_few_cycles(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    """Simulează zile de funcționare: sesiunea expiră tăcut din când în când; niciodată Unavailable."""
    fake, _ = portal
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    start = fake.logins
    expiries = 0
    for cycle in range(1, 13):
        if cycle % 4 == 0:
            fake.silent_expiry = True
            fake.session_valid = False
            expiries += 1
        await coordinator.async_refresh()
        assert coordinator.last_update_success, f"ciclul {cycle}"
        assert coordinator._auth_failures == 0
        assert coordinator.data[POD].instant is not None
    assert fake.logins - start == expiries
    assert not _reauth_flows(hass)


@pytest.mark.usefixtures("patched_session")
async def test_silent_expiry_then_password_changed_goes_to_reauth_after_two_cycles(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    fake, _ = portal
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    fake.silent_expiry = True
    fake.session_valid = False
    fake.login_ok = False
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert not _reauth_flows(hass)  # primul eșec: încă fără reauth
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _reauth_flows(hass)  # al doilea consecutiv


@pytest.mark.usefixtures("patched_session")
async def test_transient_empty_list_never_causes_reauth(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    fake, _ = portal
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    fake.records = []
    for _ in range(5):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not coordinator.last_update_success
    assert coordinator._auth_failures == 0
    assert not _reauth_flows(hass)
    fake.records = [pod_record()]
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data[POD].instant is not None


@pytest.mark.usefixtures("patched_session")
async def test_recovery_paths_keep_secrets_out_of_logs(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    portal,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake, _ = portal
    caplog.set_level(logging.DEBUG)
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    fake.silent_expiry = True
    fake.session_valid = False
    await coordinator.async_refresh()  # recuperare
    fake.records = []
    await coordinator.async_refresh()  # cont gol
    with (
        patch.object(
            coordinator.api, "async_fetch", AsyncMock(side_effect=RuntimeError("x"))
        ),
        pytest.raises(RuntimeError),
    ):
        await coordinator._async_update_data()
    for value in (FAKE_CNP, PASSWORD, *IDENTITY, "TESTSERIAL"):
        assert value not in caplog.text, value
