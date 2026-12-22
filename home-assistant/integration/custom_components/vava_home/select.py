"""Native working-mode and image configuration selects."""
from homeassistant.components.select import SelectEntity
from .entity import async_add_dynamic
from .settings import SettingEntity, value_for

OPTIONS = {'mode':['battery','monitor','custom'], 'sensitivity':['high','middle','low'],
           'mirror':['normal','horizontal','vertical','both'], 'antiflicker':['50 Hz','60 Hz'],
           'ir':['policy_0','policy_1']}
VALUES = {'mode':['battery','monitor','custom'], 'sensitivity':[1,2,3], 'mirror':[0,1,2,3],
          'antiflicker':[50,60], 'ir':[0,1]}


async def async_setup_entry(hass,entry,async_add_entities):
    c=entry.runtime_data
    entry.async_on_unload(async_add_dynamic(c,async_add_entities,
        lambda station,serial:[VavaSelect(c,station,serial,k) for k in OPTIONS] if serial and c.data.get('permissions',1)&4 else []))


class VavaSelect(SettingEntity,SelectEntity):
    def __init__(self,c,station,serial,key):
        super().__init__(c,station,serial,key,key=='sensitivity')
        self._attr_options=OPTIONS[key]
        # Original wire values have not yet been confirmed as day/night labels.
        self._attr_entity_registry_enabled_default=key!='ir'

    @property
    def current_option(self):
        value=value_for(self.settings,self.key)
        return OPTIONS[self.key][VALUES[self.key].index(value)] if value in VALUES[self.key] else None

    async def async_select_option(self,option):
        await self.set_value(VALUES[self.key][OPTIONS[self.key].index(option)])
