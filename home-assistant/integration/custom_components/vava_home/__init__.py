"""VAVA Home: local Server application or independently deployed Server."""
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import config_validation as cv

from .api import Client
from .const import CONF_TOKEN, CONF_URL, DOMAIN, PLATFORMS
from .coordinator import VavaCoordinator

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant,config) -> bool:
    from .hls import VavaHlsMasterView
    hass.http.register_view(VavaHlsMasterView())
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = VavaCoordinator(hass, entry, Client(async_get_clientsession(hass), entry.data[CONF_URL], entry.data[CONF_TOKEN]))
    await coordinator.async_config_entry_first_refresh()
    dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, coordinator.instance)}, name='VAVA Home Server',
        manufacturer='VAVA Home', model='Local Server')
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded and entry.runtime_data.media:
        await entry.runtime_data.media.close()
    return unloaded
