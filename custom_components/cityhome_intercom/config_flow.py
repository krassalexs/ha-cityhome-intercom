import re
from uuid import uuid4

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback, valid_entity_id
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import IntercomAPI
from .const import (
    CONF_CONFIRM_CODE,
    CONF_PHONE_NUMBER,
    DOMAIN,
    PARAM_ACCESS_TOKEN,
    PARAM_DEVICE_TOKEN,
)
from .exceptions import CityHomeConnectionError, CityHomeError


class IntercomFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return Options()

    def __init__(self):
        self._phone_number = None
        self._device_token = str(uuid4())
        self._reauth_entry = None

    async def async_step_reauth(self, entry_data):
        self._reauth_entry = self._get_reauth_entry()
        self._device_token = entry_data.get(PARAM_DEVICE_TOKEN) or self._device_token
        return await self.async_step_user()

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            phone = re.sub(r"\D", "", user_input[CONF_PHONE_NUMBER])
            if not phone:
                errors["base"] = "authorization_failed"
            elif self._reauth_entry and phone != (
                self._reauth_entry.unique_id or self._reauth_entry.title
            ):
                errors["base"] = "wrong_account"
            else:
                if not self._reauth_entry:
                    await self.async_set_unique_id(phone)
                    self._abort_if_unique_id_configured()
                    # Entries created before 0.2.0 used the phone as title only.
                    if any(
                        not entry.unique_id and entry.title == phone
                        for entry in self._async_current_entries()
                    ):
                        return self.async_abort(reason="already_configured")
                self._phone_number = phone
                self._api = IntercomAPI(async_get_clientsession(self.hass))
                try:
                    await self._api.request_code(phone)
                except CityHomeConnectionError:
                    errors["base"] = "cannot_connect"
                except CityHomeError:
                    errors["base"] = "authorization_failed"
                else:
                    return await self.async_step_confirm()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PHONE_NUMBER): str,
                }
            ),
            errors=errors,
        )

    async def async_step_confirm(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                token = await self._api.confirm_code(
                    self._phone_number,
                    user_input[CONF_CONFIRM_CODE],
                    self._device_token,
                )
            except CityHomeConnectionError:
                errors["base"] = "cannot_connect"
            except CityHomeError:
                errors["base"] = "confirmation_failed"
            else:
                data = {
                    PARAM_ACCESS_TOKEN: token,
                    PARAM_DEVICE_TOKEN: self._device_token,
                }
                if self._reauth_entry:
                    return self.async_update_reload_and_abort(
                        self._reauth_entry,
                        data_updates=data,
                        unique_id=self._phone_number,
                    )
                return self.async_create_entry(title=self._phone_number, data=data)
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CONFIRM_CODE): str,
                }
            ),
            errors=errors,
        )


class Options(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        errors = {}
        options = self.config_entry.options
        if user_input is not None:
            user_input = {
                k: v.strip() if isinstance(v, str) else v for k, v in user_input.items()
            }
            options = user_input
            if user_input.get("relay_key") and not re.fullmatch(
                "[a-f0-9]{48}", user_input["relay_key"]
            ):
                errors["base"] = "bad_key"
            elif (
                user_input.get("source")
                and not valid_entity_id(user_input["source"])
                or bool(user_input.get("source")) != bool(user_input.get("package"))
            ):
                errors["base"] = "pair"
            else:
                return self.async_create_entry(title="", data=user_input)
        return self.async_show_form(
            step_id="init",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required("unread", default=options.get("unread", False)): bool,
                    vol.Required("journal", default=options.get("journal", True)): bool,
                    vol.Required(
                        "interval", default=options.get("interval", 60)
                    ): vol.All(vol.Coerce(int), vol.Range(min=30, max=3600)),
                    vol.Optional(
                        "relay_key", default=options.get("relay_key", "")
                    ): str,
                    vol.Optional("source", default=options.get("source", "")): str,
                    vol.Optional("package", default=options.get("package", "")): str,
                }
            ),
        )
