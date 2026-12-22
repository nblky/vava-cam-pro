"""Sensors read shared cached reports, including sleeping cameras."""
from datetime import UTC, datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory, PERCENTAGE, UnitOfInformation

from .entity import VavaEntity, async_add_dynamic


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    entry.async_on_unload(async_add_dynamic(coordinator, async_add_entities, lambda station, serial:
        [VavaSensor(coordinator, station, serial, key) for key in
         (('battery', 'reported_state', 'last_report') if serial else ('storage_used', 'clip_count'))]))


class VavaSensor(VavaEntity, SensorEntity):
    def __init__(self, coordinator, station, serial, key):
        super().__init__(coordinator, station, serial, key)
        self.key = key
        if key == 'battery':
            self._attr_device_class = SensorDeviceClass.BATTERY
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif key == 'last_report':
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        elif key == 'storage_used':
            self._attr_device_class = SensorDeviceClass.DATA_SIZE
            self._attr_native_unit_of_measurement = UnitOfInformation.BYTES
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self):
        snapshot = self.snapshot or {}
        status = snapshot.get('status') or {}
        camera = self.camera or {}
        if self.key == 'reported_state':
            return camera.get('state')
        if self.key in ('battery', 'last_report'):
            age = camera.get('heartbeat_age_ms', -1)
            if age < 0:
                return None
            if self.key == 'battery':
                value = camera.get('battery_raw')
                return value if isinstance(value, int) and 0 <= value <= 100 else None
            if status.get('clock_valid') is not True or not status.get('unix_seconds'):
                return None
            timestamp = status['unix_seconds']-age/1000
            return datetime.fromtimestamp(timestamp, UTC) if timestamp > 0 else None
        if snapshot.get('stale', True):
            return None
        storage = status.get('storage') or {}
        return storage.get('bytes' if self.key == 'storage_used' else 'records')
