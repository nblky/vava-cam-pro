"""Configure a dedicated read-only credential; never save Web or recording passwords."""
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import selector

from .api import ApiError, AuthenticationError, Client, normalize_url
from .const import CONF_TOKEN, CONF_URL, DOMAIN


class VavaConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _configure(self, user_input, step_id):
        errors = {}
        entry = self._get_reauth_entry() if step_id == 'reauth_confirm' else self._get_reconfigure_entry() if step_id == 'reconfigure' else None
        default = entry.data.get(CONF_URL, '') if entry else ''
        if user_input is not None:
            try:
                url = normalize_url(user_input[CONF_URL])
                data = await Client(async_get_clientsession(self.hass), url, user_input[CONF_TOKEN]).directory()
            except (ValueError, AuthenticationError):
                errors['base'] = 'invalid_auth'
            except ApiError:
                errors['base'] = 'cannot_connect'
            else:
                await self.async_set_unique_id(data['instance'])
                if entry:
                    if entry.unique_id != data['instance']:
                        errors['base'] = 'wrong_server'
                    else:
                        return self.async_update_reload_and_abort(entry, data={CONF_URL:url, CONF_TOKEN:user_input[CONF_TOKEN]})
                else:
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(title='VAVA Home', data={CONF_URL:url, CONF_TOKEN:user_input[CONF_TOKEN]})
            default = user_input.get(CONF_URL, default)
        schema = vol.Schema({vol.Required(CONF_URL, default=default):selector.TextSelector(),
                             vol.Required(CONF_TOKEN):selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))})
        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        return await self._configure(user_input, 'user')

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        return await self._configure(user_input, 'reconfigure')

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None) -> ConfigFlowResult:
        return await self._configure(user_input, 'reauth_confirm')
