"""Integrare Rețele Electrice România (contulmeu.reteleelectrice.ro)."""

from __future__ import annotations

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import ReteleApi
from .const import (
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
)
from .coordinator import ReteleCoordinator, login_issue_id

PLATFORMS = [Platform.SENSOR]

type ReteleConfigEntry = ConfigEntry[ReteleCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: ReteleConfigEntry) -> bool:
    # Sesiune proprie, cu cookie jar propriu: portalul se bazează pe cookie-uri de
    # sesiune care nu trebuie amestecate cu sesiunea partajată a Home Assistant.
    session = async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
    api = ReteleApi(session, entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD])
    # Valorile salvate sub minim (versiuni vechi) se tratează ca minimul.
    minutes = max(
        entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL), MIN_SCAN_INTERVAL
    )
    coordinator = ReteleCoordinator(hass, entry, api, minutes)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ReteleConfigEntry) -> bool:
    ir.async_delete_issue(hass, DOMAIN, login_issue_id(entry.entry_id))
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
