"""Saved intent and camera reports are distinct; an echo is not visual verification."""
import time
from homeassistant.const import EntityCategory
from .entity import VavaEntity

PIR = {'mode':'mode_raw','sensitivity':'sensitivity_raw','clip_length':'record_seconds_raw','retrigger_interval':'wait_seconds_raw'}
FIELDS = {'mirror':('first_connect','mirror_raw'), 'ir':('first_connect','ir_raw'),
          'antiflicker':('first_connect','antiflicker_wire_raw'),
          'playback-audio':('first_connect','audio_playback_raw'),
          'volume':('volume_37','volume_raw'), 'detection-box':('algorithm_203','pd_rect_raw')}


def reported(data, key):
    source, field = ('pir_config_42',PIR[key]) if key in PIR else FIELDS[key]
    report = data.get('settings',{}).get('reports',{}).get(source,{})
    value = report.get('values',{}).get(field)
    if type(value) is not int or not report.get('current_connection'):
        return None
    if key=='mode':return ['battery','monitor','custom'][value] if 0<=value<=2 else None
    if key=='antiflicker':return {0:50,1:60}.get(value)
    return value


def value_for(data, key):
    desired = data.get('desired',{}).get('values',{})
    if key in PIR:
        pir = desired.get('pir-mode',{})
        if key=='mode':
            raw=pir.get('mode')
            if type(raw) is int and 0<=raw<=2:return ['battery','monitor','custom'][raw]
        else:
            field={'sensitivity':'sensitivity','clip_length':'record_seconds','retrigger_interval':'wait_seconds'}[key]
            if field in pir:return pir[field]
    elif key in desired:
        return desired[key]
    return reported(data,key)


def pir_values(data):
    return {key:value_for(data,key) for key in ('sensitivity','clip_length','retrigger_interval')}


class SettingEntity(VavaEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, station, serial, key, custom=False):
        super().__init__(coordinator,station,serial,key.replace('-','_'))
        self.key, self.custom = key, custom

    @property
    def settings(self):
        return self.coordinator.settings.get((self.station,self.serial),{})

    @property
    def available(self):
        return (super().available and bool(self.coordinator.data.get('permissions',1)&4) and
                bool(self.settings) and time.monotonic()-self.coordinator.settings_success_at.get((self.station,self.serial),0)<90 and (not self.custom or value_for(self.settings,'mode')=='custom'))

    @property
    def extra_state_attributes(self):
        data=self.settings; desired=data.get('desired',{})
        item=desired.get('items',{}).get('pir-mode' if self.key in PIR else self.key,{})
        return {'station_saved_value':value_for({'desired':desired},self.key),
                'camera_reported_value':reported(data,self.key),
                'revision':desired.get('revision'),
                'settings_age_seconds':round(max(0,time.monotonic()-self.coordinator.settings_success_at.get((self.station,self.serial),0))),
                'settings_refresh_error':self.coordinator.settings_errors.get((self.station,self.serial)), 'delivery':item.get('phase',desired.get('delivery')),
                'report_current_connection':item.get('current_connection',False),
                'physical_effect_verified':False}

    async def set_value(self,value):
        await self.coordinator.configure(self.station,self.serial,self.key,value)
