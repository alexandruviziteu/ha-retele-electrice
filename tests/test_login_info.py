"""Linia INFO de la login: conținut, durata sesiunii în minute, fără secrete."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest

from custom_components.retele_electrice_ro.api import ReteleApi

from .portal import FAKE_CNP, PASSWORD, USERNAME


def _info(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.levelno == logging.INFO and r.name.endswith("retele_electrice_ro.api")
    ]


async def test_info_line_reports_session_duration_in_minutes(
    api: ReteleApi, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    clock = {"t": 1000.0}
    with patch(
        "custom_components.retele_electrice_ro.api.time.monotonic",
        side_effect=lambda: clock["t"],
    ):
        await api.async_login()
        clock["t"] += 90 * 60  # 90 de minute
        await api.async_login()
        clock["t"] += 59  # sub un minut
        await api.async_login()
    lines = _info(caplog)
    assert lines == [
        "Login reușit în portal (prima sesiune)",
        "Login nou reușit în portal; sesiunea anterioară a durat 90 min",
        "Login nou reușit în portal; sesiunea anterioară a durat 0 min",
    ]


async def test_info_line_has_no_secrets(
    api: ReteleApi, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    await api.async_login()
    await api.async_login()
    for value in (USERNAME, PASSWORD, FAKE_CNP, "SER12345", "Fictiva"):
        assert value not in caplog.text, value
