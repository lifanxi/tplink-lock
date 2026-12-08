"""Status and battery sensors."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .entity import device_info


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    entities = []
    for device in coordinator.devices:
        entities.extend(
            [
                LockStatusSensor(coordinator, device),
                BatterySensor(coordinator, device, "dry", "干电池电量", "dry_battery_percent"),
                BatterySensor(coordinator, device, "lithium", "锂电池电量", "lithium_battery_percent"),
            ]
        )
    async_add_entities(entities)


class BaseLockSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, device, suffix, name):
        super().__init__(coordinator)
        self._device_id = device["device_id"]
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{self._device_id}_{suffix}"
        self._attr_name = name
        self._attr_device_info = device_info(device)

    @property
    def _status(self):
        return self.coordinator.data[self._device_id]


class LockStatusSensor(BaseLockSensor):
    _attr_icon = "mdi:door-closed-lock"

    def __init__(self, coordinator, device):
        super().__init__(coordinator, device, "status", "门锁状态")

    @property
    def native_value(self):
        return self._status["lock_status"]

    @property
    def extra_state_attributes(self):
        return {
            "status_code": self._status["lock_status_code"],
        }


class BatterySensor(BaseLockSensor):
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, device, suffix, name, field):
        super().__init__(coordinator, device, suffix + "_battery", name)
        self._field = field
        # The HA device page selects the first sensor with battery device
        # class. Only the lithium reading should represent the device there.
        self._attr_device_class = SensorDeviceClass.BATTERY if suffix == "lithium" else None
        if suffix == "dry":
            self._attr_icon = "mdi:battery"

    @property
    def native_value(self):
        return self._status[self._field]
