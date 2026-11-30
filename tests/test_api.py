"""Teste pentru api.py: parsere pure și client contra portalului fals."""

from __future__ import annotations

import logging

import pytest

from custom_components.retele_electrice_ro.api import (
    ReteleApi,
    ReteleAuthError,
    ReteleConnectionError,
    ReteleRateLimitError,
    parse_history,
    parse_instant,
    parse_number,
)

from .portal import (
    FAKE_CNP,
    HISTORY_OK,
    INSTANT_OK,
    POD,
    POD2,
    pod_record,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12345,6", 12345.6),
        ("12345.6", 12345.6),
        ("1.234,5", 1234.5),
        ("", None),
        ("  ", None),
        (None, None),
        ("abc", None),
        (12.0, None),
    ],
)
def test_parse_number(raw, expected) -> None:
    assert parse_number(raw) == expected


def _instant(value: str, result: str = "OK") -> dict:
    return {
        "Result": result,
        "dataIstantValueList": [
            {"energyReadingList": [{"ENERGY_TYPE": "EA", "VALUE": value}]}
        ],
    }


@pytest.mark.parametrize("bad", ["", "abc", "0", "-5", "0,0"])
def test_instant_invalid_index_is_none(bad: str) -> None:
    assert parse_instant(_instant(bad)) is None


def test_instant_ko_and_malformed() -> None:
    assert parse_instant(_instant("10", result="KO")) is None
    assert parse_instant({"Result": "OK", "dataIstantValueList": []}) is None
    assert parse_instant({"Result": "OK"}) is None


def test_instant_ok() -> None:
    reading = parse_instant(INSTANT_OK)
    assert reading is not None
    assert reading.index_kwh == 8762.306
    assert reading.last_updated is not None and reading.last_updated.tzinfo is not None
    assert reading.reading_date is not None


def test_history_real_vs_any() -> None:
    snap = parse_history(HISTORY_OK)
    assert snap is not None
    assert snap.pick("any").reading_type == "auto"
    assert snap.pick("any").index_kwh == 8736.0
    assert snap.pick("real").reading_type == "real"
    assert snap.pick("real").index_kwh == 8582.0


def test_history_without_real_reading() -> None:
    payload = {**HISTORY_OK, "XML_Readings": [HISTORY_OK["XML_Readings"][0]]}
    snap = parse_history(payload)
    assert snap is not None
    assert snap.pick("real") is None  # fără fallback tăcut
    assert snap.pick("any") is not None


def test_history_empty_or_ko() -> None:
    assert parse_history({"Result": "KO"}) is None
    snap = parse_history({"Result": "OK", "XML_Readings": []})
    assert snap is not None and snap.pick("any") is None


async def test_login_and_list_pods(api: ReteleApi) -> None:
    assert await api.async_list_pods() == [POD]


async def test_login_rejected(api: ReteleApi, portal) -> None:
    fake, _ = portal
    fake.login_ok = False
    with pytest.raises(ReteleAuthError):
        await api.async_login()
    assert fake.logins == 1  # un singur login pe încercare


async def test_fetch_full_cycle(api: ReteleApi, portal) -> None:
    fake, _ = portal
    result = await api.async_fetch([POD], include_history=True)
    snap = result[POD]
    assert snap.instant is not None and snap.instant.index_kwh == 8762.306
    assert snap.history is not None
    assert fake.logins == 1
    assert fake.vf_params[0] == f"{FAKE_CNP},,{POD}"


async def test_session_reused_between_cycles(api: ReteleApi, portal) -> None:
    fake, _ = portal
    await api.async_fetch([POD], include_history=False)
    await api.async_fetch([POD], include_history=False)
    assert fake.logins == 1


async def test_relogin_when_session_expires(api: ReteleApi, portal) -> None:
    fake, _ = portal
    await api.async_fetch([POD], include_history=False)
    fake.session_valid = False
    # la relogin portalul acceptă din nou datele corecte
    result = await api.async_fetch([POD], include_history=False)
    assert fake.logins == 2
    assert POD in result


async def test_pod_filter_and_non_smart(api: ReteleApi, portal) -> None:
    fake, _ = portal
    fake.records = [pod_record(POD), pod_record(POD2, smart=False)]
    result = await api.async_fetch([POD2], include_history=True)
    assert list(result) == [POD2]
    assert result[POD2].instant is None
    assert fake.vf_params == []  # fără contor inteligent nu se apelează VF


async def test_details_whitelist_has_no_personal_data(api: ReteleApi) -> None:
    result = await api.async_fetch([POD], include_history=False)
    flat = repr(result[POD].details)
    for forbidden in (FAKE_CNP, "Nume Fictiv", "Strada Fictivă", "TESTSERIAL"):
        assert forbidden not in flat
    assert result[POD].details["contract_type"] == "Casnic"


async def test_rate_limit(api: ReteleApi, portal) -> None:
    fake, _ = portal
    fake.status_override = 429
    fake.retry_after = "120"
    with pytest.raises(ReteleRateLimitError) as err:
        await api.async_login()
    assert err.value.retry_after == 120


async def test_http_error_is_connection_error(api: ReteleApi, portal) -> None:
    fake, _ = portal
    fake.status_override = 500
    with pytest.raises(ReteleConnectionError):
        await api.async_login()


async def test_cnp_not_in_logs_or_results(
    api: ReteleApi, caplog: pytest.LogCaptureFixture, portal
) -> None:
    """Regula CNP: nici în loguri, nici în rezultat, nici în excepții."""
    fake, _ = portal
    caplog.set_level(logging.DEBUG)
    result = await api.async_fetch([POD], include_history=True)
    assert FAKE_CNP not in caplog.text
    assert FAKE_CNP not in repr(result)
    assert "TESTSERIAL" not in repr(result)

    fake.status_override = 500
    with pytest.raises(ReteleConnectionError) as err:
        await api.async_fetch([POD], include_history=True)
    fake.session_valid = True
    assert FAKE_CNP not in str(err.value) and FAKE_CNP not in caplog.text


async def test_cnp_missing_skips_readings(api: ReteleApi, portal) -> None:
    fake, _ = portal
    record = pod_record()
    record.pop("Fiscal_Code__c")
    fake.records = [record]
    result = await api.async_fetch([POD], include_history=True)
    assert result[POD].instant is None and fake.vf_params == []


async def test_host_prefixed_cookie_in_default_jar() -> None:
    """Cookie-ul `__Host-` (Secure, Path=/, fără Domain) ajunge în jar pe https."""
    from http.cookies import SimpleCookie

    import aiohttp
    from yarl import URL

    jar = aiohttp.CookieJar()
    cookie: SimpleCookie = SimpleCookie()
    cookie["__Host-ERIC_PROD-abc"] = "tok"
    cookie["__Host-ERIC_PROD-abc"]["secure"] = True
    cookie["__Host-ERIC_PROD-abc"]["path"] = "/"
    jar.update_cookies(cookie, URL("https://portal.example.com/s/"))
    async with aiohttp.ClientSession(cookie_jar=jar) as sess:
        assert ReteleApi(sess, "u", "p")._find_token() == "tok"


@pytest.mark.parametrize(
    ("target", "ok"),
    [
        ("/s/", True),
        ("//evil.example/x", False),
        ("https://portal.example.com/s/", True),
        ("https://portal.example.com.evil.example/x", False),
        ("http://portal.example.com/s/", False),
        ("https://portal.example.com:8443/s/", False),
        ("https://evil.example/", False),
    ],
)
async def test_same_host_rules(target: str, ok: bool) -> None:
    import aiohttp

    from custom_components.retele_electrice_ro.api import ReteleResponseError

    async with aiohttp.ClientSession() as sess:
        api = ReteleApi(sess, "u", "p", base_url="https://portal.example.com")
        if ok:
            assert api._same_host(target) == target
        else:
            with pytest.raises(ReteleResponseError):
                api._same_host(target)


async def test_identity_separate_from_details(api: ReteleApi) -> None:
    result = await api.async_fetch([POD], include_history=False)
    assert result[POD].identity == {
        "meter_serial": "SER12345",
        "address": "Str. Fictiva 1, Oras Fictiv",
    }
    assert "SER12345" not in repr(result[POD].details)


async def test_silent_expiry_empty_pod_list_triggers_relogin(
    api: ReteleApi, portal
) -> None:
    """Sesiune expirată fără semnal: Aura întoarce SUCCESS cu listă goală."""
    fake, _ = portal
    await api.async_fetch([POD], include_history=False)
    assert fake.logins == 1
    fake.silent_expiry = True
    fake.session_valid = False  # login-ul următor o restabilește
    result = await api.async_fetch([POD], include_history=False)
    assert fake.logins == 2
    assert POD in result


async def test_empty_account_after_fresh_login_is_not_looped(
    api: ReteleApi, portal
) -> None:
    """Cont cu adevărat gol: un singur login pe ciclu, sesiunea nu rămâne marcată."""
    fake, _ = portal
    fake.records = []
    assert await api.async_fetch([POD], include_history=False) == {}
    assert fake.logins == 1
    assert not api._authenticated
    await api.async_fetch([POD], include_history=False)
    assert fake.logins == 2  # ciclul următor reia login-ul
