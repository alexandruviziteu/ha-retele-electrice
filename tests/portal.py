"""Portal fals (aiohttp) cu pagini sanitizate; toate valorile sunt fictive."""

from __future__ import annotations

import html
import json
import urllib.parse
from typing import Any

from aiohttp import web

USERNAME = "user@example.com"
PASSWORD = "test-password"  # valoare fictivă
FAKE_CNP = "9999999999999"  # CNP fictiv, nu aparține nimănui
POD = "RO000TESTPOD0001"
POD2 = "RO000TESTPOD0002"
SERIAL = "TESTSERIAL000"
TOKEN = "fake.token.value"

CONTEXT = {
    "mode": "PROD",
    "fwuid": "abc",
    "app": "siteforce:communityApp",
    "loaded": {},
}
CONTEXT_URL = urllib.parse.quote(json.dumps(CONTEXT, separators=(",", ":")), safe="")

LOGIN_PAGE = """<html><form id="loginPage:loginForm" method="post">
<input type="hidden" name="loginPage:loginForm" value="loginPage:loginForm"/>
<input type="hidden" name="com.salesforce.visualforce.ViewState" value="vs"/>
<input type="text" name="loginPage:loginForm:username" value=""/>
<input type="password" name="loginPage:loginForm:password" value=""/>
<a onclick="jsfcljs(document.getElementById('loginPage:loginForm'),'loginPage:loginForm:j_id77,loginPage:loginForm:j_id77','');">Login</a>
</form></html>"""

# Pagina Salesforce generică de schimbare a parolei (ipoteză, fără date reale).
CHANGE_PASSWORD_PATH = "/_ui/system/security/ChangePassword"
FORCE_PW_PATH = "/secur/forcepw"
CHANGE_PASSWORD_FORM = """<html><form id="thePage:cpForm" method="post">
<input type="hidden" name="com.salesforce.visualforce.ViewState" value="vs"/>
<input type="password" name="thePage:cpForm:currentpassword" value=""/>
<input type="password" name="thePage:cpForm:newpassword" value=""/>
<input type="password" name="thePage:cpForm:verifynewpassword" value=""/>
</form></html>"""
UNEXPECTED_PAGE = "<html><p>Pagină de întreținere</p></html>"

HOME_PAGE = f'<html><script src="/s/sfsites/l/{CONTEXT_URL}/app.js"></script></html>'


def vf_page(extra: str = "") -> str:
    return f"""<html><form>
<input type="hidden" name="j_id0:j_id2" value="j_id0:j_id2"/>
<input type="hidden" name="com.salesforce.visualforce.ViewState" value="vs"/>
<input type="hidden" name="com.salesforce.visualforce.ViewStateCSRF" value="csrf"/>
<input type="text" name="method1" value=""/>
<input type="text" name="params" value=""/>
<a onclick="A4J.AJAX.Submit('j_id0:j_id2',event,{{'similarityGroupingId':'j_id0:j_id2:j_id9'}})">x</a>
{extra}</form></html>"""


def async_response(payload: dict[str, Any]) -> str:
    body = html.escape(json.dumps(payload), quote=True)
    return f'<partial-response><span id="j_id0:j_id2:asyncResponse">{body}</span></partial-response>'


def pod_record(pod: str = POD, smart: bool = True) -> dict[str, Any]:
    return {
        "POD__c": pod,
        "Fiscal_Code__c": FAKE_CNP,
        "EA_METER_SERIE__c": "SER12345",
        "POD_Address__c": "Str. Fictiva 1, Oras Fictiv",
        "Holder_Name__c": "Nume Fictiv",
        "Address__c": "Strada Fictivă 1",
        "Meter_Serial__c": SERIAL,
        "Contract_Type__c": "Casnic",
        "IsSmartMeter__c": smart,
        "Remotely_read_meter__c": "D",
        "Absorbed_Power_KW__c": 5,
    }


INSTANT_OK = {
    "Result": "OK",
    "ErrorMessage": "",
    "dataIstantValueList": [
        {
            "METER": SERIAL,
            "READING_DATE": "30.11.2026",
            "LAST_UPDATED": "30.11.2026 00:15:00",
            "energyReadingList": [
                {"ENERGY_TYPE": "EA", "VALUE": "8762,306"},
                {"ENERGY_TYPE": "ER", "VALUE": "1,0"},
            ],
        }
    ],
}

HISTORY_OK = {
    "Result": "OK",
    "pod": POD,
    "XML_Readings": [
        {
            "typeOfReading": "auto",
            "SerialNumber": SERIAL,
            "finalCustomerCode": FAKE_CNP,
            "measureDate": "26.11.2026",
            "meter": [{"Value": "8736,0", "typeofenergy_measured": "EA"}],
        },
        {
            "typeOfReading": "real",
            "SerialNumber": SERIAL,
            "finalCustomerCode": FAKE_CNP,
            "measureDate": "01.11.2026",
            "meter": [{"Value": "8582.0", "typeofenergy_measured": "EA"}],
        },
    ],
}


class FakePortal:
    """Stare și comportament configurabile ale portalului."""

    def __init__(self) -> None:
        self.login_ok = True
        self.logins = 0
        self.session_valid = False
        self.records = [pod_record()]
        self.instant: dict[str, Any] = INSTANT_OK
        self.history: dict[str, Any] = HISTORY_OK
        self.vf_params: list[str] = []
        self.status_override: int | None = None
        self.retry_after: str | None = None
        # sesiune expirată „tăcut”: Aura răspunde SUCCESS cu listă goală
        self.silent_expiry = False
        # parolă expirată: None, "redirect" (salt JS spre ChangePassword) sau
        # "form" (doar formularul, pe o cale fără „changepassword”)
        self.password_expired: str | None = None
        # după login, o pagină fără redirecționare (structură necunoscută)
        self.unexpected_after_login = False
        self.requests: list[tuple[str, str]] = []

    @web.middleware
    async def _log(self, request: web.Request, handler: Any) -> web.StreamResponse:
        self.requests.append((request.method, request.path))
        return await handler(request)

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self._log])
        app.router.add_route("*", CHANGE_PASSWORD_PATH, self.change_password)
        app.router.add_route("*", FORCE_PW_PATH, self.force_pw)
        app.router.add_get("/PEDRO_SiteLogin", self.login_get)
        app.router.add_post("/PEDRO_SiteLogin", self.login_post)
        app.router.add_get("/redir", self.redir)
        app.router.add_get("/s/", self.home)
        app.router.add_post("/s/sfsites/aura", self.aura)
        app.router.add_get("/PED_ProxyCallWSAsynSmartMeterIstantData", self.vf_get)
        app.router.add_post("/PED_ProxyCallWSAsynSmartMeterIstantData", self.vf_instant)
        app.router.add_get("/PED_ProxyCallWSAsync_SmartMeter_Vf", self.vf_get)
        app.router.add_post("/PED_ProxyCallWSAsync_SmartMeter_Vf", self.vf_history)
        return app

    def _guard(self) -> web.Response | None:
        if self.status_override:
            headers = {"Retry-After": self.retry_after} if self.retry_after else {}
            return web.Response(status=self.status_override, headers=headers)
        return None

    async def login_get(self, request: web.Request) -> web.Response:
        if (r := self._guard()) is not None:
            return r
        return web.Response(text=LOGIN_PAGE, content_type="text/html")

    async def login_post(self, request: web.Request) -> web.Response:
        self.logins += 1
        form = await request.post()
        ok = (
            self.login_ok
            and form.get("loginPage:loginForm:username") == USERNAME
            and form.get("loginPage:loginForm:password") == PASSWORD
        )
        if not ok:
            return web.Response(text=LOGIN_PAGE, content_type="text/html")
        if self.password_expired == "redirect":
            return web.Response(
                text=f"<script>window.location.href='{CHANGE_PASSWORD_PATH}"
                "?retURL=%2Fs%2F';</script>",
                content_type="text/html",
            )
        if self.password_expired == "form":
            return web.Response(
                text=f"<script>window.location.href='{FORCE_PW_PATH}';</script>",
                content_type="text/html",
            )
        if self.unexpected_after_login:
            return web.Response(text=UNEXPECTED_PAGE, content_type="text/html")
        self.session_valid = True
        # două salturi JS, cu escape-uri \x și \/ ca pe portal
        return web.Response(
            text="<script>window.location.href='\\/redir';</script>",
            content_type="text/html",
        )

    async def change_password(self, request: web.Request) -> web.Response:
        return web.Response(text=CHANGE_PASSWORD_FORM, content_type="text/html")

    async def force_pw(self, request: web.Request) -> web.Response:
        return web.Response(text=CHANGE_PASSWORD_FORM, content_type="text/html")

    async def redir(self, request: web.Request) -> web.Response:
        return web.Response(
            text="<script>window.location='\\x2Fs\\x2F';</script>",
            content_type="text/html",
        )

    async def home(self, request: web.Request) -> web.Response:
        if not self.session_valid:
            return web.Response(text=LOGIN_PAGE, content_type="text/html")
        response = web.Response(text=HOME_PAGE, content_type="text/html")
        response.set_cookie("__Host-ERIC_PROD-abc", TOKEN, path="/")
        response.set_cookie("__Host-ERIC_PROD-def", TOKEN, path="/")
        return response

    async def aura(self, request: web.Request) -> web.Response:
        if (r := self._guard()) is not None:
            return r
        form = await request.post()
        if self.silent_expiry and not self.session_valid:
            action = {"id": "1;a", "state": "SUCCESS", "returnValue": []}
            return web.json_response({"actions": [action]})
        if not self.session_valid or form.get("aura.token") != TOKEN:
            return web.Response(
                text='*/{"event":{"descriptor":"markup://aura:invalidSession"}}/*ERROR*/'
            )
        action = {"id": "1;a", "state": "SUCCESS", "returnValue": self.records}
        return web.json_response({"actions": [action]})

    async def vf_get(self, request: web.Request) -> web.Response:
        if (r := self._guard()) is not None:
            return r
        if not self.session_valid:
            return web.Response(text=LOGIN_PAGE, content_type="text/html")
        return web.Response(text=vf_page(), content_type="text/html")

    async def _vf_post(
        self, request: web.Request, payload: dict[str, Any]
    ) -> web.Response:
        form = await request.post()
        assert form.get("com.salesforce.visualforce.ViewStateCSRF") == "csrf"
        self.vf_params.append(str(form.get("params")))
        return web.Response(text=async_response(payload), content_type="text/xml")

    async def vf_instant(self, request: web.Request) -> web.Response:
        return await self._vf_post(request, self.instant)

    async def vf_history(self, request: web.Request) -> web.Response:
        return await self._vf_post(request, self.history)
