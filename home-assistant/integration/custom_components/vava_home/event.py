"""Confirmed new camera notifications; no synthetic occupancy or face recognition."""
from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import callback

from .entity import VavaEntity, async_add_dynamic


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    entry.async_on_unload(async_add_dynamic(coordinator, async_add_entities, lambda station, serial:
        [VavaDetection(coordinator, station, serial, 'detection')] if serial else []))


class VavaDetection(VavaEntity, EventEntity):
    _attr_device_class = EventDeviceClass.MOTION
    _attr_event_types = ['movement', 'human', 'unclassified']

    def __init__(self, *args):
        super().__init__(*args)
        self.last_cursor = '0000000000000000'

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self._handle_coordinator_update()

    @callback
    def _handle_coordinator_update(self):
        for row in (self.coordinator.data or {}).get('events', []):
            event = row['event']
            if row['station'] != self.station or event['serial'] != self.serial or row['id'] <= self.last_cursor:
                continue
            self.last_cursor = row['id']
            self._trigger_event(row['detection_type'], {
                'event_id':':'.join((self.coordinator.instance, self.station, event['origin'], event['sequence'])),
                'station':self.station, 'camera_serial':self.serial,
                'received_at':row['received_at'], 'device_unix_ms':event['unix_ms'] if event['clock_valid'] else None,
                'clock_valid':event['clock_valid'], 'type_raw':event['type_raw']})
            self.async_write_ha_state()
        super()._handle_coordinator_update()
