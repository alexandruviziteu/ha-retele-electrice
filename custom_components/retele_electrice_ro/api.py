"""Client pentru portalul contulmeu.reteleelectrice.ro.

Portalul nu are API documentat: este un site Salesforce (Visualforce + Aura).
Tot ce depinde de structura paginilor (câmpuri ascunse, id-uri generate, numele
cookie-ului cu token) se citește dinamic din răspunsuri, nu se hardcodează.

Regula CNP: apelurile Visualforce cer ca primul element din `params` să fie codul
fiscal al titularului, luat din `getPODs`. Valoarea trăiește doar în variabile
locale ale metodei care construiește cererea. Nu se loghează, nu apare în
mesajele excepțiilor și nu se păstrează în rezultat. Din răspunsuri se extrag
imediat doar valorile necesare (index, dată, tip).
"""

from __future__ import annotations

import asyncio
import html as htmllib
import itertools
import json
import logging
import math
import re
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from typing import Any
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import aiohttp
from yarl import URL

from .const import (
    ADDRESS_FALLBACK_FIELDS,
    AURA_PATH,
    BASE_URL,
    ENERGY_ACTIVE,
    HISTORY_WINDOW_DAYS,
    HOME_PATH,
    IDENTITY_FIELDS,
    LOGIN_PATH,
    PAGE_HISTORY,
    PAGE_INSTANT,
    POD_ATTRIBUTES,
    PORTAL_TIMEZONE,
    REFERENCE_REAL,
    TOKEN_COOKIE_PREFIX,
)

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)

# Creat o singură dată, la importul modulului (în executor), ca să nu citim
# fișierul de fus orar de pe disc pe event loop.
PORTAL_TZ = ZoneInfo(PORTAL_TIMEZONE)
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) HomeAssistant-retele_electrice_ro"
MAX_JS_REDIRECTS = 4

_JSFCLJS_ID = re.compile(r"jsfcljs\([^;]*?'(loginPage:loginForm:j_id\d+)[,']")
_JS_REDIRECT = re.compile(
    r"""(?:window\.location(?:\.href)?|location\.href|location\.replace|location\.assign)
        \s*(?:=|\()\s*["']([^"']+)["']""",
    re.VERBOSE,
)
_META_REDIRECT = re.compile(
    r"""<meta[^>]+http-equiv=["']refresh["'][^>]+url=([^"'>\s]+)""", re.IGNORECASE
)
_SCRIPT_CONTEXT = re.compile(r"/s/sfsites/l/(%7B.*?%7D)/")
_VF_SUBMIT_ID = re.compile(r"'(j_id0:j_id2:j_id\d+)'")
_ASYNC_RESPONSE = re.compile(
    r'<span id="[^"]*:asyncResponse"[^>]*>(.*?)</span>', re.DOTALL
)


class ReteleError(Exception):
    """Eroare de bază a clientului."""


class ReteleConnectionError(ReteleError):
    """Rețea, timeout sau răspuns HTTP neașteptat."""


class ReteleAuthError(ReteleError):
    """Portalul a respins autentificarea (formularul de login a reapărut)."""


class ReteleCredentialsExpiredError(ReteleAuthError):
    """Portalul cere schimbarea parolei (parolă expirată sau resetare forțată)."""


class ReteleSessionExpiredError(ReteleError):
    """Sesiunea nu mai e validă; e nevoie de un login nou."""


class ReteleResponseError(ReteleError):
    """Răspuns cu structură neașteptată (portalul s-a schimbat?)."""


class ReteleLoginResponseError(ReteleResponseError):
    """Răspuns neașteptat după trimiterea formularului de login."""


class ReteleRateLimitError(ReteleError):
    """HTTP 429."""

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True)
class InstantReading:
    """Indexul 1.8.0 de la ultima transmisie a contorului."""

    index_kwh: float
    last_updated: datetime | None
    reading_date: date | None


@dataclass(frozen=True)
class OfficialReading:
    """O citire din „Istoric index" (fără date personale)."""

    index_kwh: float
    reading_date: date
    reading_type: str | None


@dataclass(frozen=True)
class HistorySnapshot:
    """Cea mai nouă citire de orice tip și cea mai nouă de tip `real`."""

    newest_any: OfficialReading | None
    newest_real: OfficialReading | None

    def pick(self, reference: str) -> OfficialReading | None:
        return self.newest_real if reference == REFERENCE_REAL else self.newest_any


@dataclass
class PodSnapshot:
    """Rezultatul unui ciclu pentru un POD; nu conține date personale."""

    pod: str
    details: dict[str, Any]
    smart_meter: bool
    instant: InstantReading | None = None
    history: HistorySnapshot | None = None
    history_fetched: bool = field(default=False)
    identity: dict[str, str] = field(default_factory=dict, repr=False)


# ------------------------------------------------------------------ parsere pure


class _InputParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.inputs: list[tuple[str, str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "input":
            return
        a = dict(attrs)
        if name := a.get("name"):
            self.inputs.append((name, a.get("type") or "text", a.get("value") or ""))


def parse_inputs(page: str) -> list[tuple[str, str, str]]:
    parser = _InputParser()
    parser.feed(page)
    return parser.inputs


def has_login_form(page: str) -> bool:
    return "loginPage:loginForm:username" in page


# Semnale Salesforce generale pentru „schimbă parola”. Neconfirmate încă pe acest
# portal: se ajustează aici când avem pagina reală.
_CHANGE_PASSWORD_PATH = "changepassword"
_CHANGE_PASSWORD_FIELDS = ("newpassword", "verifynewpassword", "confirmpassword")


def is_password_change_page(url: str | None, page: str | None) -> bool:
    """Adevărat dacă URL-ul sau pagina indică o schimbare de parolă cerută."""
    if url:
        try:
            path = URL(url).path
        except ValueError:
            path = url
        if _CHANGE_PASSWORD_PATH in path.lower():
            return True
    if page:
        for name, _, _ in parse_inputs(page):
            if name.lower().endswith(_CHANGE_PASSWORD_FIELDS):
                return True
    return False


@dataclass(frozen=True)
class LoginForm:
    fields: dict[str, str]
    user_field: str
    password_field: str


def parse_login_form(page: str) -> LoginForm:
    inputs = parse_inputs(page)
    user_field = next((n for n, _, _ in inputs if n.endswith(":username")), None)
    password_field = next((n for n, _, _ in inputs if n.endswith(":password")), None)
    submit = _JSFCLJS_ID.search(page)
    if not (user_field and password_field and submit):
        raise ReteleResponseError("Pagina de login are o structură neașteptată")
    fields = {n: v for n, t, v in inputs if t == "hidden"}
    fields[submit.group(1)] = submit.group(1)  # butonul JS trimite „nume,valoare"
    return LoginForm(fields, user_field, password_field)


def _unescape_js(value: str) -> str:
    value = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), value)
    value = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), value)
    return value.replace("\\/", "/")


def js_redirect_target(page: str) -> str | None:
    """URL-ul unei redirecționări JavaScript sau meta, dacă pagina conține una."""
    match = _JS_REDIRECT.search(page) or _META_REDIRECT.search(page)
    return _unescape_js(match.group(1)) if match else None


def extract_aura_context(page: str) -> dict[str, Any]:
    """Contextul Aura e codat în URL-urile scripturilor `/s/sfsites/l/...`."""
    for match in _SCRIPT_CONTEXT.finditer(page):
        try:
            context = json.loads(unquote(match.group(1)))
        except ValueError:
            continue
        if isinstance(context, dict) and "fwuid" in context and "app" in context:
            return context
    raise ReteleResponseError("Contextul Aura nu a fost găsit în pagină")


def parse_aura_response(text: str) -> dict[str, Any]:
    """Aura poate învălui erorile în `*/ ... /*ERROR*/`."""
    body = text.strip()
    body = body.removeprefix("*/").removesuffix("/*ERROR*/")
    data = json.loads(body)
    if not isinstance(data, dict):
        raise TypeError("not an object")
    return data


def parse_number(value: Any) -> float | None:
    """Numerele din portal sunt șiruri, cu virgulă zecimală: '12345,6'."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def parse_portal_datetime(value: Any) -> datetime | None:
    """`dd.mm.yyyy hh:mm:ss`, ora locală a României."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value.strip(), "%d.%m.%Y %H:%M:%S").replace(
            tzinfo=PORTAL_TZ
        )
    except ValueError:
        return None


def parse_portal_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value.strip(), "%d.%m.%Y").date()
    except ValueError:
        return None


def parse_instant(payload: dict[str, Any]) -> InstantReading | None:
    """Index instant valid (`EA`, număr > 0), altfel None."""
    if payload.get("Result") != "OK":
        return None
    rows = payload.get("dataIstantValueList")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    readings = row.get("energyReadingList")
    if not isinstance(readings, list):
        return None
    entry = next(
        (
            r
            for r in readings
            if isinstance(r, dict) and r.get("ENERGY_TYPE") == ENERGY_ACTIVE
        ),
        None,
    )
    index = parse_number(entry.get("VALUE")) if entry else None
    if index is None or index <= 0:
        return None
    return InstantReading(
        index_kwh=index,
        last_updated=parse_portal_datetime(row.get("LAST_UPDATED")),
        reading_date=parse_portal_date(row.get("READING_DATE")),
    )


def _identity(record: dict[str, Any]) -> dict[str, str]:
    """Serie contor și adresă: doar șiruri nevide, doar câmpurile din whitelist."""
    out: dict[str, str] = {}
    for key, name in IDENTITY_FIELDS.items():
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            out[name] = value.strip()
    if "address" not in out:
        parts = [
            str(record[k]).strip()
            for k in ADDRESS_FALLBACK_FIELDS
            if isinstance(record.get(k), (str, int)) and str(record[k]).strip()
        ]
        if parts:
            out["address"] = ", ".join(parts)
    return out


def parse_history(payload: dict[str, Any]) -> HistorySnapshot | None:
    """Extrage doar data, tipul și valoarea; restul (CNP, serie) se aruncă."""
    if payload.get("Result") != "OK":
        return None
    rows = payload.get("XML_Readings")
    if not isinstance(rows, list):
        return None
    parsed: list[OfficialReading] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        when = parse_portal_date(row.get("measureDate"))
        meters = row.get("meter")
        entry = next(
            (
                m
                for m in (meters if isinstance(meters, list) else [])
                if isinstance(m, dict)
                and m.get("typeofenergy_measured") == ENERGY_ACTIVE
            ),
            None,
        )
        value = parse_number(entry.get("Value")) if entry else None
        if when is None or value is None or value <= 0:
            continue
        kind = row.get("typeOfReading")
        parsed.append(
            OfficialReading(value, when, kind if isinstance(kind, str) else None)
        )
    parsed.sort(key=lambda r: r.reading_date, reverse=True)
    newest_any = parsed[0] if parsed else None
    newest_real = next((r for r in parsed if r.reading_type == "real"), None)
    return HistorySnapshot(newest_any=newest_any, newest_real=newest_real)


def extract_async_response(text: str) -> dict[str, Any] | None:
    match = _ASYNC_RESPONSE.search(text)
    if not match:
        return None
    try:
        data = json.loads(htmllib.unescape(match.group(1)))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _retry_after(value: str | None) -> int | None:
    if value and value.strip().isdigit():
        return int(value.strip())
    return None


# ------------------------------------------------------------------ client


class ReteleApi:
    """Client cu sesiune proprie (cookie jar propriu), reutilizată între cicluri."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        base_url: str = BASE_URL,
    ) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._base_url = base_url.rstrip("/")
        self._lock = asyncio.Lock()
        self._authenticated = False
        self._aura_context: dict[str, Any] | None = None
        self._aura_token: str | None = None
        self._aura_counter = itertools.count(1)
        self._login_at: float | None = None

    # --- transport

    def _url(self, target: str) -> str:
        return target if target.startswith("http") else f"{self._base_url}{target}"

    async def _request(
        self, method: str, target: str, **kwargs: Any
    ) -> tuple[str, URL]:
        """Cerere HTTP. Mesajele de eroare nu includ URL-uri sau corpuri."""
        headers = {"User-Agent": USER_AGENT, **kwargs.pop("headers", {})}
        try:
            async with self._session.request(
                method,
                self._url(target),
                headers=headers,
                timeout=REQUEST_TIMEOUT,
                **kwargs,
            ) as response:
                if response.status == 429:
                    raise ReteleRateLimitError(
                        "Portalul a limitat cererile (HTTP 429)",
                        _retry_after(response.headers.get("Retry-After")),
                    )
                if response.status != 200:
                    raise ReteleConnectionError(f"HTTP {response.status}")
                return await response.text(), response.url
        except ReteleError:
            raise
        except (aiohttp.ClientError, TimeoutError) as err:
            # `from None`: excepțiile aiohttp pot conține URL-uri cu identificatori de sesiune.
            raise ReteleConnectionError(type(err).__name__) from None

    # --- login

    def _find_token(self) -> str | None:
        token = None
        for cookie in self._session.cookie_jar:
            if cookie.key.startswith(TOKEN_COOKIE_PREFIX) and cookie.value:
                token = cookie.value
        return token

    def _same_host(self, target: str) -> str:
        """Acceptă doar căi relative sau URL-uri cu aceeași schemă, gazdă și port."""
        if target.startswith("/") and not target.startswith("//"):
            return target
        try:
            url, base = URL(target), URL(self._base_url)
        except ValueError:
            raise ReteleResponseError("Redirecționare invalidă") from None
        if (
            url.scheme == base.scheme
            and url.host == base.host
            and url.port == base.port
        ):
            return target
        raise ReteleResponseError("Redirecționare către o gazdă neașteptată")

    async def _login(self) -> None:
        """Un singur login: fără bucle de reîncercare."""
        self._authenticated = False
        self._aura_context = None
        self._aura_token = None
        self._session.cookie_jar.clear()

        page, _ = await self._request("GET", LOGIN_PATH)
        if not has_login_form(page):
            raise ReteleResponseError("Pagina de login nu conține formularul")
        form = parse_login_form(page)
        data = {
            **form.fields,
            form.user_field: self._username,
            form.password_field: self._password,
        }
        text, url = await self._request(
            "POST",
            LOGIN_PATH,
            data=data,
            headers={
                "Origin": self._base_url,
                "Referer": f"{self._base_url}{LOGIN_PATH}",
            },
        )
        try:
            await self._follow_login_redirects(text, url)
        except ReteleAuthError:
            raise
        except ReteleResponseError as err:
            raise ReteleLoginResponseError(str(err)) from None
        self._authenticated = True
        now = time.monotonic()
        if self._login_at is None:
            _LOGGER.info("Login reușit în portal (prima sesiune)")
        else:
            _LOGGER.info(
                "Login nou reușit în portal; sesiunea anterioară a durat %d min",
                (now - self._login_at) // 60,
            )
        self._login_at = now

    async def _follow_login_redirects(self, text: str, url: URL) -> None:
        """Urmează salturile JS până la `/s/`; oprește la schimbarea parolei.

        Pe pagina de schimbare a parolei nu se face nicio cerere (nici GET, nici
        POST): parola o schimbă utilizatorul pe portal, niciodată integrarea.
        """
        hops = 0
        while True:
            if is_password_change_page(str(url), text):
                raise ReteleCredentialsExpiredError("Portalul cere schimbarea parolei")
            if url.path.startswith(HOME_PATH):
                break
            if has_login_form(text):
                raise ReteleAuthError("Autentificare respinsă de portal")
            target = js_redirect_target(text)
            if target is None or hops >= MAX_JS_REDIRECTS:
                raise ReteleResponseError("Pagină neașteptată după login")
            if is_password_change_page(target, None):
                raise ReteleCredentialsExpiredError("Portalul cere schimbarea parolei")
            text, url = await self._request("GET", self._same_host(target))
            hops += 1

        self._aura_context = extract_aura_context(text)
        self._aura_token = self._find_token()
        if not self._aura_token:
            raise ReteleResponseError("Tokenul de sesiune nu a fost găsit")

    async def async_login(self) -> None:
        """Login explicit (config flow)."""
        async with self._lock:
            await self._login()

    # --- Aura

    async def _aura(self, controller: str, method: str, params: dict[str, Any]) -> Any:
        if self._aura_context is None or self._aura_token is None:
            raise ReteleSessionExpiredError("Fără context Aura")
        message = {
            "actions": [
                {
                    "id": "1;a",
                    "descriptor": f"apex://{controller}/ACTION${method}",
                    "callingDescriptor": "UNKNOWN",
                    "params": params,
                }
            ]
        }
        data = {
            "message": json.dumps(message),
            "aura.context": json.dumps(self._aura_context),
            "aura.pageURI": HOME_PATH,
            "aura.token": self._aura_token,
        }
        text, _ = await self._request(
            "POST",
            f"{AURA_PATH}?r={next(self._aura_counter)}&other.{controller}.{method}=1",
            data=data,
        )
        try:
            payload = parse_aura_response(text)
        except (ValueError, TypeError):
            raise ReteleSessionExpiredError("Răspuns Aura invalid") from None
        actions = payload.get("actions")
        if not isinstance(actions, list) or not actions:
            raise ReteleSessionExpiredError("Aura a respins sesiunea")
        action = actions[0]
        if not isinstance(action, dict) or action.get("state") != "SUCCESS":
            raise ReteleResponseError("Acțiune Aura eșuată")
        return action.get("returnValue")

    async def _pod_records(self) -> list[dict[str, Any]]:
        """Înregistrările POD brute. Conțin date personale: nu se păstrează."""
        value = await self._aura("PED_Utility", "getPODs", {})
        if not isinstance(value, list):
            raise ReteleResponseError("Lista de POD-uri are o formă neașteptată")
        return [r for r in value if isinstance(r, dict) and r.get("POD__c")]

    # --- Visualforce

    async def _visualforce(self, page: str, method: str, params: str) -> dict[str, Any]:
        """Apel A4J către o pagină proxy. `params` nu se loghează niciodată."""
        html, url = await self._request("GET", page)
        if url.path == LOGIN_PATH or has_login_form(html):
            raise ReteleSessionExpiredError("Redirecționat către login")
        inputs = parse_inputs(html)
        method_field = next(
            (n for n, _, _ in inputs if n.split(":")[-1].startswith("method")), None
        )
        submit = _VF_SUBMIT_ID.search(html)
        if not (method_field and submit):
            raise ReteleResponseError("Pagina Visualforce are o structură neașteptată")
        body = {
            "AJAXREQUEST": "_viewRoot",
            **{n: v for n, t, v in inputs if t == "hidden"},
            method_field: method,
            "params": params,
            "uniqueId": str(uuid.uuid4()),
            submit.group(1): submit.group(1),
        }
        text, _ = await self._request(
            "POST",
            page,
            data=body,
            headers={
                "Origin": self._base_url,
                "Referer": f"{self._base_url}{page}",
            },
        )
        payload = extract_async_response(text)
        if payload is None:
            if has_login_form(text):
                raise ReteleSessionExpiredError("Sesiune expirată")
            raise ReteleResponseError("Răspuns Visualforce fără date")
        return payload

    async def _fetch_pod(
        self, record: dict[str, Any], include_history: bool
    ) -> PodSnapshot:
        pod = str(record["POD__c"])
        details = {
            name: record[key] for key, name in POD_ATTRIBUTES.items() if key in record
        }
        smart = bool(record.get("IsSmartMeter__c"))
        snapshot = PodSnapshot(
            pod=pod,
            details=details,
            smart_meter=smart,
            identity=_identity(record),
        )
        if not smart:
            return snapshot

        # Regula CNP: variabilă locală, folosită doar pentru a construi `params`.
        cnp = str(record.get("Fiscal_Code__c") or "")
        if not cnp:
            _LOGGER.debug("POD fără identificatorul cerut de portal; se omit citirile")
            return snapshot

        try:
            payload = await self._visualforce(
                PAGE_INSTANT, "FindOutMeterInstantData", f"{cnp},,{pod}"
            )
            snapshot.instant = parse_instant(payload)
            if snapshot.instant is None:
                _LOGGER.debug("Indexul instant nu a putut fi citit pentru %s", pod)
        except ReteleResponseError as err:
            _LOGGER.debug("Index instant indisponibil pentru %s: %s", pod, err)

        if include_history:
            end = datetime.now(PORTAL_TZ).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            start = end - timedelta(days=HISTORY_WINDOW_DAYS)
            fmt = "%d/%m/%Y %H:%M:%S"
            try:
                payload = await self._visualforce(
                    PAGE_HISTORY,
                    "RetriveSingleSelf",
                    f",,{cnp},{pod},{start.strftime(fmt)},{end.strftime(fmt)}",
                )
                snapshot.history = parse_history(payload)
                snapshot.history_fetched = snapshot.history is not None
            except ReteleResponseError as err:
                _LOGGER.debug("Istoric indisponibil pentru %s: %s", pod, err)
        return snapshot

    # --- interfață publică

    async def _fetch(
        self, pods: Iterable[str] | None, include_history: bool, fresh: bool
    ) -> dict[str, PodSnapshot]:
        """Citește POD-urile. `fresh` = sesiunea tocmai a fost creată.

        O sesiune expirată poate întoarce `SUCCESS` cu o listă de POD-uri goală,
        fără semnal explicit. Dacă sesiunea nu e proaspătă, rezultatul gol e
        tratat ca expirare (se reia login-ul o singură dată).
        """
        records = await self._pod_records()
        if not records and not fresh:
            raise ReteleSessionExpiredError("Lista de POD-uri este goală")
        wanted = set(pods) if pods is not None else None
        result: dict[str, PodSnapshot] = {}
        for record in records:
            pod = str(record["POD__c"])
            if wanted is not None and pod not in wanted:
                continue
            result[pod] = await self._fetch_pod(record, include_history)
        return result

    async def async_list_pods(self) -> list[str]:
        """Login + lista identificatorilor de POD (config flow)."""
        async with self._lock:
            await self._login()
            return [str(r["POD__c"]) for r in await self._pod_records()]

    async def async_fetch(
        self, pods: Iterable[str] | None, include_history: bool
    ) -> dict[str, PodSnapshot]:
        """Un ciclu de actualizare. Cel mult un login pe ciclu."""
        async with self._lock:
            logged_in_now = False
            if not self._authenticated:
                await self._login()
                logged_in_now = True
            try:
                result = await self._fetch(pods, include_history, logged_in_now)
            except ReteleSessionExpiredError:
                self._authenticated = False
                if logged_in_now:
                    raise ReteleResponseError(
                        "Sesiunea a fost respinsă imediat după login"
                    ) from None
            else:
                return self._checked(result)
            await self._login()
            try:
                result = await self._fetch(pods, include_history, True)
            except ReteleSessionExpiredError:
                self._authenticated = False
                raise ReteleResponseError(
                    "Sesiunea a fost respinsă imediat după login"
                ) from None
            return self._checked(result)

    def _checked(self, result: dict[str, PodSnapshot]) -> dict[str, PodSnapshot]:
        """Un rezultat gol nu lasă sesiunea marcată ca valabilă."""
        if not result:
            self._authenticated = False
        return result
