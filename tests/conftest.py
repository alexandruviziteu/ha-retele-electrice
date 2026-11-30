"""Fixturi comune; toate valorile sunt fictive."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp.test_utils import TestServer
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.retele_electrice_ro.api import ReteleApi
from custom_components.retele_electrice_ro.const import CONF_PODS, DOMAIN

from .portal import PASSWORD, POD, USERNAME, FakePortal


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    return None


@pytest.fixture
async def portal(
    socket_enabled: None,
) -> AsyncGenerator[tuple[FakePortal, TestServer], None]:
    fake = FakePortal()
    server = TestServer(fake.app())
    await server.start_server()
    yield fake, server
    await server.close()


@pytest.fixture
async def session() -> AsyncGenerator[aiohttp.ClientSession, None]:
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
        yield s


@pytest.fixture
def api(
    portal: tuple[FakePortal, TestServer], session: aiohttp.ClientSession
) -> ReteleApi:
    _, server = portal
    return ReteleApi(session, USERNAME, PASSWORD, base_url=str(server.make_url("")))


@pytest.fixture
def entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=USERNAME,
        data={"username": USERNAME, "password": PASSWORD, CONF_PODS: [POD]},
    )


@pytest.fixture
async def patched_session(
    portal: tuple[FakePortal, TestServer],
) -> AsyncGenerator[None, None]:
    """Ruta HA către portalul fals: același BASE_URL, cookie jar nesigur (localhost)."""
    _, server = portal
    base = str(server.make_url("")).rstrip("/")

    real = ReteleApi.__init__
    opened: list[aiohttp.ClientSession] = []

    def make_session(hass: Any, cookie_jar: Any = None) -> aiohttp.ClientSession:
        sess = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        opened.append(sess)
        return sess

    def init(
        self: ReteleApi, session: Any, u: str, p: str, base_url: str = base
    ) -> None:
        real(self, session, u, p, base_url=base)

    with (
        patch.object(ReteleApi, "__init__", init),
        patch(
            "custom_components.retele_electrice_ro.async_create_clientsession",
            make_session,
        ),
        patch(
            "custom_components.retele_electrice_ro.config_flow.async_create_clientsession",
            make_session,
        ),
    ):
        yield
    for sess in opened:
        await sess.close()
