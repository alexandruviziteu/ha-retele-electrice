"""Config flow: login, locuri de consum, reauth, reconfigurare și opțiuni."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import (
    ReteleApi,
    ReteleAuthError,
    ReteleConnectionError,
    ReteleCredentialsExpiredError,
    ReteleError,
)
from .const import (
    CONF_PODS,
    CONF_PRICE_PER_KWH,
    CONF_REFERENCE_READING,
    CONF_SCAN_INTERVAL,
    DEFAULT_REFERENCE_READING,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
    REFERENCE_ANY,
    REFERENCE_REAL,
)

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)


def _api(hass: Any, username: str, password: str) -> ReteleApi:
    session = async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
    return ReteleApi(session, username, password)


class ReteleConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._username = ""
        self._password = ""
        self._pods: list[str] = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> ReteleOptionsFlow:
        return ReteleOptionsFlow()

    async def _login(
        self, username: str, password: str
    ) -> tuple[list[str], str | None]:
        try:
            pods = await _api(self.hass, username, password).async_list_pods()
        except ReteleCredentialsExpiredError:
            return [], "password_expired"
        except ReteleAuthError:
            return [], "invalid_auth"
        except ReteleConnectionError:
            return [], "cannot_connect"
        except ReteleError as err:
            _LOGGER.warning("Răspuns neașteptat de la portal: %s", err)
            return [], "cannot_connect"
        except Exception:
            _LOGGER.exception("Eroare neașteptată la autentificare")
            return [], "unknown"
        return pods, None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip().lower()
            await self.async_set_unique_id(username)
            self._abort_if_unique_id_configured()
            pods, error = await self._login(username, user_input[CONF_PASSWORD])
            if error:
                errors["base"] = error
            elif not pods:
                errors["base"] = "no_pods"
            else:
                self._username = username
                self._password = user_input[CONF_PASSWORD]
                self._pods = pods
                return await self.async_step_select_pods()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.EMAIL
                        )
                    ),
                    vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
                }
            ),
            errors=errors,
        )

    async def async_step_select_pods(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=self._username,
                data={
                    CONF_USERNAME: self._username,
                    CONF_PASSWORD: self._password,
                    CONF_PODS: user_input[CONF_PODS],
                },
            )
        return self.async_show_form(
            step_id="select_pods",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_PODS, default=self._pods
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=self._pods,
                            multiple=True,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            _, error = await self._login(
                entry.data[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if error:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Schimbă parola oricând (de exemplu după ce a fost schimbată pe portal).

        E-mailul nu se editează: alt e-mail înseamnă alt cont, deci altă intrare.
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            _, error = await self._login(
                entry.data[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if error:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )


class ReteleOptionsFlow(OptionsFlowWithReload):
    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        options = self.config_entry.options
        if user_input is not None:
            data = dict(user_input)
            if not data.get(CONF_PRICE_PER_KWH):
                data.pop(CONF_PRICE_PER_KWH, None)
            return self.async_create_entry(data=data)

        schema: dict[Any, Any] = {
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=max(
                    options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    MIN_SCAN_INTERVAL,
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=1440)),
            vol.Required(
                CONF_REFERENCE_READING,
                default=options.get(CONF_REFERENCE_READING, DEFAULT_REFERENCE_READING),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[REFERENCE_REAL, REFERENCE_ANY],
                    translation_key=CONF_REFERENCE_READING,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
        }
        price_key = (
            vol.Optional(
                CONF_PRICE_PER_KWH,
                description={"suggested_value": options[CONF_PRICE_PER_KWH]},
            )
            if CONF_PRICE_PER_KWH in options
            else vol.Optional(CONF_PRICE_PER_KWH)
        )
        schema[price_key] = vol.All(vol.Coerce(float), vol.Range(min=0.0001, max=100))
        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema))
