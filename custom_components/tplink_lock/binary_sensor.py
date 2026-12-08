"""A read-only locked indicator with no lock/unlock commands."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .entity import device_info


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(LockedSensor(coordinator, device) for device in coordinator.devices)


class LockedSensor(CoordinatorEntity, BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_name = "已上锁"

    def __init__(self, coordinator, device):
        super().__init__(coordinator)
        self._device_id = device["device_id"]
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{self._device_id}_locked"
        self._attr_device_info = device_info(device)

    @property
    def is_on(self):
        # A door position or damage warning does not prove the bolt position.
        # "Not locked properly" does explicitly rule out a confirmed lock.
        code = self.coordinator.data[self._device_id]["lock_status_code"]
        if code == 2:
            return True
        if code in (5, 7):
            return False
        return None
