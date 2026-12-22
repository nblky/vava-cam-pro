"""Stable Server/station/serial identities and cache freshness."""
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


class VavaEntity(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, station, serial, key):
        super().__init__(coordinator)
        self.station, self.serial = station, serial
        identity = ':'.join(filter(None, (coordinator.instance, station, serial)))
        self._attr_unique_id = identity+':'+key
        self._attr_translation_key = key

    @property
    def snapshot(self):
        return (self.coordinator.data or {}).get('stations', {}).get(self.station)

    @property
    def camera(self):
        return self.coordinator.cameras().get((self.station, self.serial))

    @property
    def available(self):
        if not super().available or not self.snapshot:
            return False
        return not self.serial or (not self.snapshot.get('stale', True) and self.camera is not None)

    @property
    def device_info(self):
        base = self.coordinator.instance+':'+self.station
        registry = dr.async_get(self.hass)
        lookup = lambda identifier:registry.async_get_device_by_identifier(identifier, self.coordinator.config_entry.entry_id)
        server = lookup((DOMAIN, self.coordinator.instance))
        if not self.serial:
            return DeviceInfo(identifiers={(DOMAIN, base)}, name=self.station, manufacturer='VAVA Home',
                              model='OpenWrt Agent', via_device_id=server.id if server else None)
        parent = lookup((DOMAIN, base))
        if parent is None:
            parent = registry.async_get_or_create(config_entry_id=self.coordinator.config_entry.entry_id,
                identifiers={(DOMAIN, base)}, name=self.station, manufacturer='VAVA Home',
                model='OpenWrt Agent', via_device_id=server.id if server else None)
        cam = self.camera or {}
        return DeviceInfo(identifiers={(DOMAIN, base+':'+self.serial)},
                          name=(cam.get('profile') or {}).get('name') or self.serial,
                          manufacturer='VAVA', model='Battery camera', serial_number=self.serial,
                          via_device_id=parent.id)


def async_add_dynamic(coordinator, async_add_entities, factory):
    """Create entities when a delayed snapshot or later pairing adds a serial."""
    known = set()

    @callback
    def update():
        for station in (coordinator.data or {}).get('stations', {}):
            for serial in [None]+[sn for base, sn in coordinator.cameras() if base == station]:
                identity = (station, serial)
                if identity not in known:
                    known.add(identity)
                    async_add_entities(factory(station, serial))
    update()
    return coordinator.async_add_listener(update)
