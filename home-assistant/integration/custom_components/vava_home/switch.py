"""Camera audio playback and detection rectangle controls."""
from homeassistant.components.switch import SwitchEntity
from .entity import async_add_dynamic
from .settings import SettingEntity,value_for


async def async_setup_entry(hass,entry,async_add_entities):
    c=entry.runtime_data
    entry.async_on_unload(async_add_dynamic(c,async_add_entities,
        lambda station,serial:[VavaSwitch(c,station,serial,k) for k in ('playback-audio','detection-box')] if serial and c.data.get('permissions',1)&4 else []))


class VavaSwitch(SettingEntity,SwitchEntity):
    @property
    def is_on(self):
        value=value_for(self.settings,self.key)
        return bool(value) if value in (0,1) else None

    async def async_turn_on(self,**kwargs):
        await self.set_value(1)

    async def async_turn_off(self,**kwargs):
        await self.set_value(0)
