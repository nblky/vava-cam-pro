"""Bounded native camera parameters; custom PIR values are disabled outside custom mode."""
from homeassistant.components.number import NumberEntity,NumberMode
from .entity import async_add_dynamic
from .settings import SettingEntity,value_for

LIMITS={'volume':(0,100,1), 'clip_length':(5,60,5), 'retrigger_interval':(5,120,5)}


async def async_setup_entry(hass,entry,async_add_entities):
    c=entry.runtime_data
    entry.async_on_unload(async_add_dynamic(c,async_add_entities,
        lambda station,serial:[VavaNumber(c,station,serial,k) for k in LIMITS] if serial and c.data.get('permissions',1)&4 else []))


class VavaNumber(SettingEntity,NumberEntity):
    _attr_mode=NumberMode.BOX

    def __init__(self,c,station,serial,key):
        super().__init__(c,station,serial,key,key!='volume')
        self._attr_native_min_value,self._attr_native_max_value,self._attr_native_step=LIMITS[key]
        self._attr_native_unit_of_measurement='%' if key=='volume' else 's'

    @property
    def native_value(self):
        value=value_for(self.settings,self.key)
        return value if type(value) is int else None

    async def async_set_native_value(self,value):
        await self.set_value(int(value))
