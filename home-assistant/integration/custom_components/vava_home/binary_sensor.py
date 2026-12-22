"""Connectivity, charging and storage problems; sleep is separate from offline."""
from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory

from .entity import VavaEntity, async_add_dynamic


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    entry.async_on_unload(async_add_dynamic(coordinator, async_add_entities, lambda station, serial:
        [VavaBinarySensor(coordinator, station, serial, key) for key in
         (('connected', 'charging') if serial else ('connected', 'storage_problem', 'event_gap'))]))


class VavaBinarySensor(VavaEntity, BinarySensorEntity):
    def __init__(self, coordinator, station, serial, key):
        super().__init__(coordinator, station, serial, key)
        self.key = key
        self._attr_device_class = (BinarySensorDeviceClass.CONNECTIVITY if key == 'connected' else
                                   BinarySensorDeviceClass.BATTERY_CHARGING if key == 'charging' else BinarySensorDeviceClass.PROBLEM)
        if key in ('storage_problem', 'event_gap'):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self):
        snapshot = self.snapshot or {}
        camera = self.camera or {}
        if self.key == 'connected':
            return snapshot.get('online') is True and (not self.serial or any(camera.get('connections', [])))
        if self.key == 'event_gap':
            return self.coordinator.data.get('gaps', {}).get(self.station, 0) > 0
        if self.key == 'storage_problem':
            if snapshot.get('stale', True):
                return None
            value = (snapshot.get('status') or {}).get('storage', {}).get('available')
            return None if value is None else not value
        if camera.get('heartbeat_age_ms', -1) < 0:
            return None
        value = camera.get('power_raw')
        return value == 1 if value in (0, 1) else None
