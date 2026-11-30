"""Teste pentru ramurile rare ale clientului: login, redirecționări, transport, Aura, Visualforce.

Toate valorile sunt fictive. Cererile HTTP sunt înlocuite cu răspunsuri scriptate.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from yarl import URL

from custom_components.retele_electrice_ro.api import (
    ReteleApi,
    ReteleAuthError,
    ReteleConnectionError,
    ReteleRateLimitError,
    ReteleResponseError,
    ReteleSessionExpiredError,
    _retry_after,
    extract_async_response,
    extract_aura_context,
    js_redirect_target,
    parse_aura_response,
    parse_history,
    parse_instant,
    parse_login_form,
)

from .portal import (
    FAKE_CNP,
    HOME_PAGE,
    LOGIN_PAGE,
    PASSWORD,
    POD,
    SERIAL,
    USERNAME,
    async_response,
    pod_record,
    vf_page,
)

BASE = "https://portal.example.test"
MAX_HOPS = 4  # design v3.1: cel mult 4 salturi JS, valoare fixă (nu constanta din cod)


def _api(session: aiohttp.ClientSession) -> ReteleApi:
    return ReteleApi(session, USERNAME, PASSWORD, base_url=BASE)


def _script(api: ReteleApi, steps: list[Any]) -> list[tuple[str, str]]:
    """Înlocuiește `_request` cu pași scriptați: (text, path) sau excepție."""
    calls: list[tuple[str, str]] = []
    queue = list(steps)

    async def fake(method: str, target: str, **kwargs: Any) -> tuple[str, URL]:
        calls.append((method, target))
        step = queue.pop(0)
        if isinstance(step, Exception):
            raise step
        text, path = step
        return text, URL(f"{BASE}{path}")

    api._request = fake  # type: ignore[method-assign]
    return calls


# ------------------------------------------------------------------ parsere pure


def test_js_redirect_variants() -> None:
    assert js_redirect_target("<script>location.replace('/a');</script>") == "/a"
    assert js_redirect_target("<script>window.location='\\u002Fb';</script>") == "/b"
    assert js_redirect_target('<meta http-equiv="refresh" content="0;url=/m">') == "/m"
    assert js_redirect_target("<html>nimic</html>") is None


def test_login_form_missing_parts() -> None:
    with pytest.raises(ReteleResponseError):
        parse_login_form("<html><input name='x:username'/></html>")


def test_aura_context_errors() -> None:
    with pytest.raises(ReteleResponseError):
        extract_aura_context("<html>fără script</html>")
    # JSON invalid, apoi JSON valid dar fără cheile cerute
    with pytest.raises(ReteleResponseError):
        extract_aura_context("/s/sfsites/l/%7Bnu-json%7D/a.js /s/sfsites/l/%7B%7D/b.js")


def test_parse_aura_response_variants() -> None:
    assert parse_aura_response('*/{"a":1}/*ERROR*/') == {"a": 1}
    with pytest.raises(TypeError):
        parse_aura_response("[1, 2]")
    with pytest.raises(ValueError):
        parse_aura_response("nu e json")


def test_extract_async_response_invalid() -> None:
    assert extract_async_response("fără span") is None
    bad = '<span id="x:asyncResponse">nu e json</span>'
    assert extract_async_response(bad) is None
    lst = '<span id="x:asyncResponse">[1]</span>'
    assert extract_async_response(lst) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [("30", 30), (" 7 ", 7), ("abc", None), (None, None), ("", None)],
)
def test_retry_after(value: str | None, expected: int | None) -> None:
    assert _retry_after(value) == expected


def test_parse_instant_shapes() -> None:
    assert parse_instant({"Result": "OK", "dataIstantValueList": "x"}) is None
    assert parse_instant({"Result": "OK", "dataIstantValueList": []}) is None
    assert parse_instant({"Result": "OK", "dataIstantValueList": [1]}) is None
    assert (
        parse_instant(
            {"Result": "OK", "dataIstantValueList": [{"energyReadingList": "x"}]}
        )
        is None
    )
    # fără EA
    row = {"energyReadingList": [{"ENERGY_TYPE": "ER", "VALUE": "5,0"}]}
    assert parse_instant({"Result": "OK", "dataIstantValueList": [row]}) is None


def test_parse_history_shapes() -> None:
    assert parse_history({"Result": "OK", "XML_Readings": "x"}) is None
    snap = parse_history(
        {
            "Result": "OK",
            "XML_Readings": [
                "nu e dict",
                {"measureDate": "x", "meter": []},
                {"measureDate": "01.11.2026", "meter": "x"},
                {
                    "measureDate": "01.11.2026",
                    "typeOfReading": 5,
                    "meter": [{"Value": "0", "typeofenergy_measured": "EA"}],
                },
            ],
        }
    )
    assert snap is not None and snap.newest_any is None and snap.newest_real is None


# ------------------------------------------------------------------ transport


async def test_connection_error_has_no_url(session: aiohttp.ClientSession) -> None:
    api = _api(session)
    with (
        patch.object(
            session, "request", side_effect=aiohttp.ClientError(f"{BASE}/secret?id=1")
        ),
        pytest.raises(ReteleConnectionError) as err,
    ):
        await api._request("GET", "/x")
    assert str(err.value) == "ClientError"
    assert err.value.__cause__ is None and err.value.__suppress_context__


async def test_timeout_is_connection_error(session: aiohttp.ClientSession) -> None:
    api = _api(session)
    with (
        patch.object(session, "request", side_effect=TimeoutError()),
        pytest.raises(ReteleConnectionError),
    ):
        await api._request("GET", "/x")


async def test_429_without_retry_after(api: ReteleApi, portal) -> None:
    fake, _ = portal
    fake.status_override = 429
    with pytest.raises(ReteleRateLimitError) as err:
        await api.async_login()
    assert err.value.retry_after is None


async def test_unexpected_status_message_has_only_code(api: ReteleApi, portal) -> None:
    fake, _ = portal
    fake.status_override = 503
    with pytest.raises(ReteleConnectionError) as err:
        await api.async_login()
    assert str(err.value) == "HTTP 503"


# ------------------------------------------------------------------ login


async def test_login_page_without_form(session: aiohttp.ClientSession) -> None:
    api = _api(session)
    _script(api, [("<html>mentenanță</html>", "/PEDRO_SiteLogin")])
    with pytest.raises(ReteleResponseError):
        await api.async_login()


async def test_login_unexpected_page_without_redirect(
    session: aiohttp.ClientSession,
) -> None:
    api = _api(session)
    _script(
        api,
        [
            (LOGIN_PAGE, "/PEDRO_SiteLogin"),
            ("<html>altceva</html>", "/PEDRO_SiteLogin"),
        ],
    )
    with pytest.raises(ReteleResponseError, match="neașteptată"):
        await api.async_login()


async def test_login_redirect_loop_is_bounded(session: aiohttp.ClientSession) -> None:
    api = _api(session)
    hop = ("<script>window.location='/loop';</script>", "/loop")
    calls = _script(
        api, [(LOGIN_PAGE, "/PEDRO_SiteLogin"), hop, *([hop] * (MAX_HOPS + 2))]
    )
    with pytest.raises(ReteleResponseError):
        await api.async_login()
    # GET login + POST login + exact MAX_HOPS salturi
    assert len(calls) == 2 + MAX_HOPS


async def test_login_exactly_max_redirects_succeeds(
    session: aiohttp.ClientSession,
) -> None:
    api = _api(session)
    hop = ("<script>window.location='/loop';</script>", "/loop")
    _script(
        api,
        [
            (LOGIN_PAGE, "/PEDRO_SiteLogin"),
            hop,
            *([hop] * (MAX_HOPS - 1)),
            (HOME_PAGE, "/s/"),
        ],
    )
    with patch.object(ReteleApi, "_find_token", return_value="tok"):
        await api.async_login()
    assert api._authenticated


async def test_login_redirect_to_other_host_is_refused(
    session: aiohttp.ClientSession,
) -> None:
    api = _api(session)
    calls = _script(
        api,
        [
            (LOGIN_PAGE, "/PEDRO_SiteLogin"),
            ("<script>window.location='https://evil.example/x';</script>", "/x"),
        ],
    )
    with pytest.raises(ReteleResponseError, match="gazdă"):
        await api.async_login()
    assert len(calls) == 2  # nicio cerere către gazda străină


async def test_login_redirect_to_lookalike_host_is_refused(
    session: aiohttp.ClientSession,
) -> None:
    api = _api(session)
    calls = _script(
        api,
        [
            (LOGIN_PAGE, "/PEDRO_SiteLogin"),
            (f"<script>window.location='{BASE}.evil.example/x';</script>", "/x"),
        ],
    )
    with pytest.raises(ReteleResponseError, match="gazdă"):
        await api.async_login()
    assert len(calls) == 2


async def test_login_without_token_cookie(session: aiohttp.ClientSession) -> None:
    api = _api(session)
    _script(api, [(LOGIN_PAGE, "/PEDRO_SiteLogin"), (HOME_PAGE, "/s/")])
    with pytest.raises(ReteleResponseError, match="Token"):
        await api.async_login()
    assert not api._authenticated


async def test_login_home_without_aura_context(session: aiohttp.ClientSession) -> None:
    api = _api(session)
    _script(api, [(LOGIN_PAGE, "/PEDRO_SiteLogin"), ("<html></html>", "/s/")])
    with pytest.raises(ReteleResponseError, match="Aura"):
        await api.async_login()


async def test_login_rejected_after_post(session: aiohttp.ClientSession) -> None:
    api = _api(session)
    _script(api, [(LOGIN_PAGE, "/PEDRO_SiteLogin"), (LOGIN_PAGE, "/PEDRO_SiteLogin")])
    with pytest.raises(ReteleAuthError):
        await api.async_login()


# ------------------------------------------------------------------ Aura


def _ready(api: ReteleApi) -> None:
    api._aura_context = {"fwuid": "x", "app": "y"}
    api._aura_token = "t"
    api._authenticated = True


async def test_aura_without_context_is_session_expired(
    session: aiohttp.ClientSession,
) -> None:
    with pytest.raises(ReteleSessionExpiredError):
        await _api(session)._aura("C", "m", {})


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("nu e json", ReteleSessionExpiredError),
        ("[1]", ReteleSessionExpiredError),
        (json.dumps({"actions": []}), ReteleSessionExpiredError),
        (json.dumps({"actions": ["x"]}), ReteleResponseError),
        (json.dumps({"actions": [{"state": "ERROR"}]}), ReteleResponseError),
    ],
)
async def test_aura_bad_responses(
    session: aiohttp.ClientSession, text: str, error: type[Exception]
) -> None:
    api = _api(session)
    _ready(api)
    _script(api, [(text, "/s/sfsites/aura")])
    with pytest.raises(error):
        await api._aura("C", "m", {})


async def test_pod_records_wrong_shape(session: aiohttp.ClientSession) -> None:
    api = _api(session)
    _ready(api)
    ok = json.dumps({"actions": [{"state": "SUCCESS", "returnValue": {"a": 1}}]})
    _script(api, [(ok, "/s/sfsites/aura")])
    with pytest.raises(ReteleResponseError):
        await api._pod_records()


async def test_pod_records_skip_invalid_entries(session: aiohttp.ClientSession) -> None:
    api = _api(session)
    _ready(api)
    value = [pod_record(), "x", {"Contract_Type__c": "fără POD"}]
    ok = json.dumps({"actions": [{"state": "SUCCESS", "returnValue": value}]})
    _script(api, [(ok, "/s/sfsites/aura")])
    assert [r["POD__c"] for r in await api._pod_records()] == [POD]


# ------------------------------------------------------------------ Visualforce


async def test_vf_redirected_to_login(session: aiohttp.ClientSession) -> None:
    api = _api(session)
    _script(api, [("<html></html>", "/PEDRO_SiteLogin")])
    with pytest.raises(ReteleSessionExpiredError):
        await api._visualforce("/p", "m", "params")


async def test_vf_changed_page_structure(session: aiohttp.ClientSession) -> None:
    api = _api(session)
    _script(api, [("<html><input name='altceva'/></html>", "/p")])
    with pytest.raises(ReteleResponseError, match="structură"):
        await api._visualforce("/p", "m", "params")


async def test_vf_method_field_is_found_by_last_segment(
    session: aiohttp.ClientSession,
) -> None:
    api = _api(session)
    page = vf_page().replace('name="method1"', 'name="j_id0:j_id2:j_id5:methodX"')
    sent: dict[str, Any] = {}

    async def fake(method: str, target: str, **kwargs: Any) -> tuple[str, URL]:
        if method == "GET":
            return page, URL(f"{BASE}{target}")
        sent.update(kwargs["data"])
        return async_response({"Result": "OK"}), URL(f"{BASE}{target}")

    api._request = fake  # type: ignore[method-assign]
    assert await api._visualforce("/p", "FindX", "a,b") == {"Result": "OK"}
    assert sent["j_id0:j_id2:j_id5:methodX"] == "FindX" and sent["params"] == "a,b"


@pytest.mark.parametrize(
    ("post_text", "error"),
    [
        (LOGIN_PAGE, ReteleSessionExpiredError),
        ("<html>fără span</html>", ReteleResponseError),
    ],
)
async def test_vf_post_without_async_response(
    session: aiohttp.ClientSession, post_text: str, error: type[Exception]
) -> None:
    api = _api(session)
    _script(api, [(vf_page(), "/p"), (post_text, "/p")])
    with pytest.raises(error):
        await api._visualforce("/p", "m", "params")


# ------------------------------------------------------------------ _fetch_pod / async_fetch


async def test_changed_vf_structure_gives_no_readings_and_no_cnp_leak(
    api: ReteleApi, portal, caplog: pytest.LogCaptureFixture
) -> None:
    fake, _ = portal
    caplog.set_level(logging.DEBUG)
    with patch(
        "tests.portal.vf_page", return_value="<html><input name='altceva'/></html>"
    ):
        result = await api.async_fetch([POD], include_history=True)
    assert result[POD].instant is None and result[POD].history is None
    assert not result[POD].history_fetched
    assert FAKE_CNP not in caplog.text and SERIAL not in caplog.text
    assert fake.vf_params == []


async def test_cnp_in_response_error_text_is_not_logged_or_kept(
    api: ReteleApi, portal, caplog: pytest.LogCaptureFixture
) -> None:
    """Portalul poate pune CNP-ul în ErrorMessage; nu trebuie să ajungă nicăieri."""
    fake, _ = portal
    caplog.set_level(logging.DEBUG)
    fake.instant = {"Result": "KO", "ErrorMessage": f"Eroare pentru {FAKE_CNP}"}
    fake.history = {"Result": "KO", "ErrorMessage": f"Eroare pentru {FAKE_CNP}"}
    result = await api.async_fetch([POD], include_history=True)
    assert result[POD].instant is None and result[POD].history is None
    assert FAKE_CNP not in caplog.text and FAKE_CNP not in repr(result)


async def test_cnp_not_in_exceptions_for_every_failure_path(
    api: ReteleApi, portal, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    await api.async_fetch([POD], include_history=False)  # login + sesiune validă

    error = aiohttp.ClientError(f"params={FAKE_CNP},,{POD}")
    with (
        patch.object(api._session, "request", side_effect=error),
        pytest.raises(ReteleConnectionError) as err,
    ):
        await api.async_fetch([POD], include_history=True)
    text = " ".join([str(err.value), repr(err.value), caplog.text])
    assert FAKE_CNP not in text


async def test_session_rejected_right_after_login_is_not_retried_forever(
    session: aiohttp.ClientSession,
) -> None:
    api = _api(session)

    async def login() -> None:
        api._authenticated = True
        api.logins += 1  # type: ignore[attr-defined]

    api.logins = 0  # type: ignore[attr-defined]

    async def fetch(*a: Any, **k: Any) -> Any:
        raise ReteleSessionExpiredError("x")

    with (
        patch.object(api, "_login", login),
        patch.object(api, "_fetch", fetch),
        pytest.raises(ReteleResponseError, match="imediat"),
    ):
        await api.async_fetch(None, False)
    assert api.logins == 1  # type: ignore[attr-defined]
    assert not api._authenticated


async def test_expired_then_second_expiry_is_error(
    session: aiohttp.ClientSession,
) -> None:
    api = _api(session)
    api._authenticated = True
    logins = 0

    async def login() -> None:
        nonlocal logins
        logins += 1
        api._authenticated = True

    async def fetch(*a: Any, **k: Any) -> Any:
        raise ReteleSessionExpiredError("x")

    with (
        patch.object(api, "_login", login),
        patch.object(api, "_fetch", fetch),
        pytest.raises(ReteleResponseError, match="imediat"),
    ):
        await api.async_fetch(None, False)
    assert logins == 1  # un singur login nou, apoi eroare


async def test_cnp_not_in_vf_exception_or_logs_when_response_has_no_data(
    session: aiohttp.ClientSession, caplog: pytest.LogCaptureFixture
) -> None:
    """Calea ReteleResponseError din `_visualforce`: nici mesajul, nici logul nu poartă CNP."""
    caplog.set_level(logging.DEBUG)
    api = _api(session)
    _ready(api)
    steps = [
        (vf_page(), "/i"),
        ("<html>fără span</html>", "/i"),
        (vf_page(), "/h"),
        ("<html>fără span</html>", "/h"),
    ]
    _script(api, steps)
    snap = await api._fetch_pod(pod_record(), include_history=True)
    assert snap.instant is None and snap.history is None
    assert FAKE_CNP not in caplog.text
    # și direct, pe excepție
    _script(api, [(vf_page(), "/i"), ("<html>fără span</html>", "/i")])
    with pytest.raises(ReteleResponseError) as err:
        await api._visualforce("/i", "m", f"{FAKE_CNP},,{POD}")
    assert FAKE_CNP not in str(err.value) and POD not in str(err.value)
