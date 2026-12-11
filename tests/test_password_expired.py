"""Parolă expirată / schimbare forțată de parolă (design v3.3). Valori fictive."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.retele_electrice_ro.api import (
    ReteleApi,
    ReteleAuthError,
    ReteleConnectionError,
    ReteleCredentialsExpiredError,
    ReteleLoginResponseError,
    ReteleResponseError,
    ReteleSessionExpiredError,
    is_password_change_page,
)
from custom_components.retele_electrice_ro.const import DOMAIN
from custom_components.retele_electrice_ro.coordinator import login_issue_id

from .portal import (
    CHANGE_PASSWORD_FORM,
    CHANGE_PASSWORD_PATH,
    FORCE_PW_PATH,
    PASSWORD,
    USERNAME,
)

NEW_PASSWORD = "parola-noua-fictiva"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _reauth_flows(hass: HomeAssistant) -> list:
    return [
        f
        for f in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if f["context"]["source"] == "reauth"
    ]


# ------------------------------------------------------------------ detectare


@pytest.mark.parametrize(
    "url",
    [
        "/_ui/system/security/ChangePassword?retURL=%2Fs%2F",
        "https://contulmeu.reteleelectrice.ro/ChangePassword",
        "/s/changepassword",
        "/PEDRO_ChangePassword",
        "/S/CHANGEPASSWORD",
        "http://[/ChangePassword",  # URL invalid: se verifică textul brut
    ],
)
def test_change_password_detected_from_url(url: str) -> None:
    assert is_password_change_page(url, None)


@pytest.mark.parametrize(
    "field",
    ["p:f:newpassword", "p:f:NewPassword", "p:f:verifynewpassword", "confirmPassword"],
)
def test_change_password_detected_from_form(field: str) -> None:
    page = f'<form><input type="password" name="{field}"/></form>'
    assert is_password_change_page("/secur/forcepw", page)


@pytest.mark.parametrize(
    ("url", "page"),
    [
        ("/s/", "<html></html>"),
        ("/PEDRO_SiteLogin", '<input name="loginPage:loginForm:password"/>'),
        ("/redir?retURL=%2Fs%2Fchangepassword", None),  # doar în query, nu în cale
        (None, None),
        ("", ""),
    ],
)
def test_normal_pages_not_detected(url: str | None, page: str | None) -> None:
    assert not is_password_change_page(url, page)


async def test_redirect_to_change_password_raises_without_following(
    api: ReteleApi, portal
) -> None:
    fake, _ = portal
    fake.password_expired = "redirect"
    with pytest.raises(ReteleCredentialsExpiredError) as err:
        await api.async_login()
    assert isinstance(err.value, ReteleAuthError)
    # Ultima cerere e POST-ul de login: pagina de schimbare nu a fost deschisă.
    assert fake.requests[-1] == ("POST", "/PEDRO_SiteLogin")
    assert all(path != CHANGE_PASSWORD_PATH for _, path in fake.requests)


async def test_change_password_form_on_neutral_path(api: ReteleApi, portal) -> None:
    fake, _ = portal
    fake.password_expired = "form"
    with pytest.raises(ReteleCredentialsExpiredError):
        await api.async_login()
    # Pagina a trebuit citită ca să vedem formularul, dar nimic nu s-a trimis pe ea.
    assert fake.requests[-1] == ("GET", FORCE_PW_PATH)
    assert ("POST", FORCE_PW_PATH) not in fake.requests


async def test_change_password_form_in_login_response(api: ReteleApi, portal) -> None:
    """Formularul apare direct în răspunsul POST-ului de login, fără salt."""
    login_page, login_url = await api._request("GET", "/PEDRO_SiteLogin")
    responses = [(login_page, login_url), (CHANGE_PASSWORD_FORM, login_url)]
    with (
        patch.object(api, "_request", AsyncMock(side_effect=responses)) as request,
        pytest.raises(ReteleCredentialsExpiredError),
    ):
        await api.async_login()
    assert request.await_count == 2  # GET login + POST login, nimic după


async def test_unexpected_page_after_login_is_login_response_error(
    api: ReteleApi, portal
) -> None:
    fake, _ = portal
    fake.unexpected_after_login = True
    with pytest.raises(ReteleLoginResponseError):
        await api.async_login()


async def test_session_rejected_after_login_is_not_login_error(
    api: ReteleApi, portal
) -> None:
    """Eșecurile după login (Aura) nu intră în numărătoarea pentru repair issue."""
    expired = AsyncMock(side_effect=ReteleSessionExpiredError("x"))
    with (
        patch.object(api, "_pod_records", expired),
        pytest.raises(ReteleResponseError) as err,
    ):
        await api.async_fetch(None, False)
    assert not isinstance(err.value, ReteleLoginResponseError)


async def test_error_messages_have_no_secrets(api: ReteleApi, portal) -> None:
    fake, server = portal
    fake.password_expired = "redirect"
    with pytest.raises(ReteleCredentialsExpiredError) as err:
        await api.async_login()
    text = f"{err.value!s} {err.value!r}"
    for secret in (PASSWORD, USERNAME, CHANGE_PASSWORD_PATH, str(server.make_url(""))):
        assert secret not in text


# ------------------------------------------------------------------ coordinator


@pytest.mark.usefixtures("patched_session")
async def test_expired_password_at_setup_starts_reauth(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    fake, _ = portal
    fake.password_expired = "redirect"
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(_reauth_flows(hass)) == 1
    assert fake.logins == 1


@pytest.mark.usefixtures("patched_session")
async def test_expired_password_reauth_on_first_cycle(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    portal,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake, server = portal
    await _setup(hass, entry)
    logins = fake.logins
    fake.password_expired = "redirect"
    fake.session_valid = False
    caplog.set_level(logging.DEBUG)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(_reauth_flows(hass)) == 1
    assert fake.logins == logins + 1  # un singur login în acest ciclu
    ours = "\n".join(
        f"{r.getMessage()} {r.exc_text or ''}"
        for r in caplog.records
        if not r.name.startswith("aiohttp")  # jurnalul de acces al portalului fals
    )
    assert "cere schimbarea parolei" in ours
    for secret in (PASSWORD, USERNAME, CHANGE_PASSWORD_PATH, str(server.make_url(""))):
        assert secret not in ours


@pytest.mark.usefixtures("patched_session")
async def test_plain_auth_error_keeps_two_cycle_rule(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    fake, _ = portal
    await _setup(hass, entry)
    fake.login_ok = False
    fake.session_valid = False
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert not _reauth_flows(hass)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(_reauth_flows(hass)) == 1


# ------------------------------------------------------------------ config flow


@pytest.mark.usefixtures("patched_session")
async def test_user_step_password_expired(hass: HomeAssistant, portal) -> None:
    fake, _ = portal
    fake.password_expired = "redirect"
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": USERNAME, "password": PASSWORD}
    )
    assert result["errors"] == {"base": "password_expired"}


@pytest.mark.usefixtures("patched_session")
async def test_reauth_with_old_password_shows_password_expired(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    fake, _ = portal
    fake.password_expired = "form"
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["description_placeholders"]["username"] == USERNAME
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": PASSWORD}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "password_expired"}


@pytest.mark.usefixtures("patched_session")
async def test_reauth_stores_new_password_keeps_other_data(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    """Fluxul real după expirare: parola nouă intră, e-mailul și POD-urile rămân."""
    entry.add_to_hass(hass)
    old = dict(entry.data)
    result = await entry.start_reauth_flow(hass)
    with (
        patch(
            "custom_components.retele_electrice_ro.config_flow.ReteleConfigFlow._login",
            AsyncMock(return_value=(["x"], None)),
        ),
        patch.object(hass.config_entries, "async_schedule_reload"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": NEW_PASSWORD}
        )
    assert result["reason"] == "reauth_successful"
    assert entry.data == {**old, CONF_PASSWORD: NEW_PASSWORD}
    assert entry.unique_id == USERNAME


@pytest.mark.usefixtures("patched_session")
async def test_reconfigure_success_updates_only_password(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    await _setup(hass, entry)
    old = dict(entry.data)
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["description_placeholders"]["username"] == USERNAME
    # Portalul fals acceptă PASSWORD; îl folosim ca „parolă nouă” validată.
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": PASSWORD}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    reload.assert_called_once_with(entry.entry_id)
    assert entry.data == old  # aceeași parolă: restul datelor neschimbate
    assert entry.unique_id == USERNAME


@pytest.mark.usefixtures("patched_session")
async def test_reconfigure_stores_new_password(
    hass: HomeAssistant, entry: MockConfigEntry, portal
) -> None:
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    with (
        patch(
            "custom_components.retele_electrice_ro.config_flow.ReteleConfigFlow._login",
            AsyncMock(return_value=(["x"], None)),
        ),
        patch.object(hass.config_entries, "async_schedule_reload"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": NEW_PASSWORD}
        )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_PASSWORD] == NEW_PASSWORD
    assert entry.data["username"] == USERNAME
    assert entry.data["pods"]


@pytest.mark.usefixtures("patched_session")
@pytest.mark.parametrize(
    ("mode", "password", "error"),
    [
        ("redirect", PASSWORD, "password_expired"),
        (None, "gresita", "invalid_auth"),
    ],
)
async def test_reconfigure_errors(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    portal,
    mode: str | None,
    password: str,
    error: str,
) -> None:
    fake, _ = portal
    fake.password_expired = mode
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": password}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    assert entry.data[CONF_PASSWORD] == PASSWORD


# ------------------------------------------------------------------ repair issue


@pytest.mark.usefixtures("patched_session")
async def test_repair_issue_after_three_unexpected_login_pages(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    portal,
    issue_registry: ir.IssueRegistry,
) -> None:
    fake, _ = portal
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    issue_id = login_issue_id(entry.entry_id)
    fake.unexpected_after_login = True
    for expected in (False, False, True):
        fake.session_valid = False
        await coordinator.async_refresh()
        assert (issue_registry.async_get_issue(DOMAIN, issue_id) is not None) is (
            expected
        )
    assert not _reauth_flows(hass)  # pagina neașteptată nu cere reauth
    issue = issue_registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.is_fixable is False
    assert issue.translation_key == "login_unexpected_page"
    assert not issue.translation_placeholders  # fără e-mail, parolă sau URL-uri

    fake.session_valid = False
    await coordinator.async_refresh()  # al 4-lea: nu se recreează / dublează
    assert len([i for i in issue_registry.issues if i[0] == DOMAIN]) == 1

    fake.unexpected_after_login = False
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.usefixtures("patched_session")
async def test_no_repair_issue_for_network_errors(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    portal,
    issue_registry: ir.IssueRegistry,
) -> None:
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    for err in (ReteleConnectionError("x"), ReteleResponseError("Acțiune Aura eșuată")):
        with patch.object(coordinator.api, "async_fetch", AsyncMock(side_effect=err)):
            for _ in range(4):
                await coordinator.async_refresh()
    assert (
        issue_registry.async_get_issue(DOMAIN, login_issue_id(entry.entry_id)) is None
    )


@pytest.mark.usefixtures("patched_session")
async def test_counter_resets_between_unexpected_pages(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    portal,
    issue_registry: ir.IssueRegistry,
) -> None:
    fake, _ = portal
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    for unexpected in (True, True, False, True, True):
        fake.unexpected_after_login = unexpected
        fake.session_valid = False
        await coordinator.async_refresh()
    assert (
        issue_registry.async_get_issue(DOMAIN, login_issue_id(entry.entry_id)) is None
    )


@pytest.mark.usefixtures("patched_session")
async def test_repair_issue_removed_on_unload(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    portal,
    issue_registry: ir.IssueRegistry,
) -> None:
    fake, _ = portal
    await _setup(hass, entry)
    fake.unexpected_after_login = True
    for _ in range(3):
        fake.session_valid = False
        await entry.runtime_data.async_refresh()
    issue_id = login_issue_id(entry.entry_id)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


def test_translations_have_new_keys() -> None:
    import json
    from pathlib import Path

    base = Path(__file__).parent.parent / "custom_components" / DOMAIN / "translations"
    for lang in ("ro", "en"):
        data = json.loads((base / f"{lang}.json").read_text(encoding="utf-8"))
        config = data["config"]
        assert "password_expired" in config["error"]
        assert "reconfigure" in config["step"]
        assert "{username}" in config["step"]["reconfigure"]["description"]
        assert "reconfigure_successful" in config["abort"]
        issue = data["issues"]["login_unexpected_page"]
        assert issue["title"] and issue["description"]
        assert "{" not in issue["description"]
