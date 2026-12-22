"""Shared HA poller: no per-entity network requests or camera wakeups."""
from datetime import timedelta
import logging
import asyncio
import time

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ApiError, AuthenticationError, Client, Poller

LOGGER = logging.getLogger(__name__)


class VavaCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, client: Client):
        super().__init__(hass, LOGGER, name='VAVA Home', config_entry=entry,
                         update_interval=timedelta(seconds=5))
        self.instance = entry.unique_id
        self.poller = Poller(client, self.instance)
        self.settings = {}
        self.settings_at = {}
        self.settings_success_at = {}
        self.settings_errors = {}
        self.command_locks = {}
        self.media = None

    async def _async_update_data(self):
        try:
            data = await self.poller.refresh()
            for station,state in data['stations'].items():
                previous=(self.data or {}).get('stations',{}).get(station,{})
                if previous.get('boot')!=state.get('boot'):
                    for key in list(self.settings):
                        if key[0]==station:
                            self.settings.pop(key,None);self.settings_at.pop(key,None)
                            self.settings_success_at.pop(key,None);self.settings_errors.pop(key,None)
            cameras = {(station, cam['serial']):cam for station, state in data['stations'].items()
                       for cam in (state.get('status') or {}).get('devices', []) if cam.get('paired')}
            for cache in (self.settings,self.settings_at,self.settings_success_at,self.settings_errors):
                for key in list(cache):
                    if key not in cameras:cache.pop(key,None)
            if data.get('permissions',1)&4:
                for (station,serial), cam in cameras.items():
                    if time.monotonic()-self.settings_at.get((station,serial),0)<30:
                        continue
                    self.settings_at[station,serial] = time.monotonic()
                    if data['stations'][station].get('stale',True):
                        continue
                    try:
                        async with self.lock(station):
                            self.settings[station,serial] = await self.poller.client.command(station,cam['slot'],serial,'settings')
                            self.settings_success_at[station,serial] = time.monotonic()
                            self.settings_errors.pop((station,serial),None)
                    except AuthenticationError:
                        raise
                    except ApiError as error:
                        LOGGER.warning("Camera settings refresh failed for %s slot %s: %s",station,cam['slot'],error)
                        self.settings_errors[station,serial] = str(error)
            return data
        except AuthenticationError as error:
            raise ConfigEntryAuthFailed(str(error)) from error
        except ApiError as error:
            raise UpdateFailed(str(error)) from error

    def cameras(self):
        return {(station, cam['serial']):cam
                for station, data in (self.data or {}).get('stations', {}).items()
                for cam in (data.get('status') or {}).get('devices', [])
                if cam.get('paired') and isinstance(cam.get('serial'), str) and cam['serial']}

    def lock(self, station):
        return self.command_locks.setdefault(station,asyncio.Lock())

    async def configure(self, station, serial, key, value):
        from homeassistant.exceptions import HomeAssistantError
        from .settings import value_for, pir_values
        try:
            async with self.lock(station):
                cam = self.cameras().get((station,serial))
                if not cam or not self.data.get('permissions',1)&4:
                    raise ApiError('Camera control is unavailable')
                current = await self.poller.client.command(station,cam['slot'],serial,'settings')
                revision = current['desired']['revision']
                if key in ('mode','sensitivity','clip_length','retrigger_interval'):
                    mode = value if key=='mode' else value_for(current,'mode')
                    if mode not in ('battery','monitor','custom') or (key!='mode' and mode!='custom'):
                        raise ApiError('Select custom working mode first')
                    args = [mode]
                    if mode=='custom':
                        params = pir_values(current)
                        if key!='mode':params[key]=int(value)
                        if any(params.get(k) is None for k in ('sensitivity','clip_length','retrigger_interval')):
                            raise ApiError('Custom parameters have not been reported yet')
                        args += [params['sensitivity'],max(5,params['retrigger_interval']),params['clip_length']]
                    name='configure-pir'
                else:
                    name='configure'; args=[key,int(value)]
                await self.poller.client.command(station,cam['slot'],serial,name,args,revision)
                self.settings[station,serial] = await self.poller.client.command(station,cam['slot'],serial,'settings')
                self.settings_at[station,serial] = time.monotonic()
                self.settings_success_at[station,serial] = time.monotonic()
                self.settings_errors.pop((station,serial),None)
            self.async_set_updated_data(self.data)
        except (ApiError,KeyError,TypeError,ValueError) as error:
            self.settings.pop((station,serial),None)
            self.settings_at.pop((station,serial),None)
            self.settings_success_at.pop((station,serial),None)
            self.async_set_updated_data(self.data)
            raise HomeAssistantError(str(error)) from error
