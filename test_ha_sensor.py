"""Check battery selection and history corrections for Home Assistant sensors."""

import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).parent / "custom_components" / "tplink_lock"
PACKAGE = "_tplink_ha_sensor_test"


def fake_module(name, **members):
    result = types.ModuleType(name)
    result.__dict__.update(members)
    return result


class CoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator

    async def async_added_to_hass(self):
        pass

    def async_on_remove(self, callback):
        self.remove_callback = callback


class DataUpdateCoordinator:
    def __init__(self, hass, logger, *, config_entry, **kwargs):
        self.config_entry = config_entry


class SensorEntity:
    def async_write_ha_state(self):
        self.written.append((self.native_value, self.extra_state_attributes.copy()))


package = fake_module(PACKAGE)
package.__path__ = [str(ROOT)]
stubs = {
    PACKAGE: package,
    "homeassistant": fake_module("homeassistant"),
    "homeassistant.components": fake_module("homeassistant.components"),
    "homeassistant.components.sensor": fake_module(
        "homeassistant.components.sensor",
        SensorDeviceClass=types.SimpleNamespace(BATTERY="battery"),
        SensorEntity=SensorEntity,
        SensorStateClass=types.SimpleNamespace(MEASUREMENT="measurement"),
    ),
    "homeassistant.const": fake_module("homeassistant.const", PERCENTAGE="%"),
    "homeassistant.exceptions": fake_module(
        "homeassistant.exceptions", ConfigEntryAuthFailed=type("ConfigEntryAuthFailed", (Exception,), {})
    ),
    "homeassistant.helpers": fake_module("homeassistant.helpers"),
    "homeassistant.helpers.update_coordinator": fake_module(
        "homeassistant.helpers.update_coordinator", CoordinatorEntity=CoordinatorEntity,
        DataUpdateCoordinator=DataUpdateCoordinator, UpdateFailed=type("UpdateFailed", (Exception,), {})
    ),
    "homeassistant.helpers.device_registry": fake_module(
        "homeassistant.helpers.device_registry", DeviceInfo=dict
    ),
    f"{PACKAGE}.client": fake_module(f"{PACKAGE}.client", NETWORK_ERRORS=(OSError, ValueError)),
}

with patch.dict(sys.modules, stubs):
    for name in ("const", "entity", "sensor", "coordinator"):
        spec = importlib.util.spec_from_file_location(f"{PACKAGE}.{name}", ROOT / f"{name}.py")
        loaded = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = loaded
        spec.loader.exec_module(loaded)
        if name == "sensor":
            BatterySensor = loaded.BatterySensor
            LockStatusSensor = loaded.LockStatusSensor
        elif name == "coordinator":
            LockCoordinator = loaded.LockCoordinator


class BatterySelectionTests(unittest.TestCase):
    def test_lithium_is_the_only_primary_battery(self):
        coordinator = types.SimpleNamespace(
            config_entry=types.SimpleNamespace(entry_id="entry"),
            data={"lock": {"dry_battery_percent": 42, "lithium_battery_percent": 83}},
        )
        device = {"device_id": "lock"}
        dry = BatterySensor(coordinator, device, "dry", "干电池电量", "dry_battery_percent")
        lithium = BatterySensor(
            coordinator, device, "lithium", "锂电池电量", "lithium_battery_percent"
        )
        self.assertEqual((dry.native_value, lithium.native_value), (42, 83))
        self.assertIsNone(dry._attr_device_class)
        self.assertEqual(lithium._attr_device_class, "battery")
        self.assertEqual((dry._attr_native_unit_of_measurement, lithium._attr_native_unit_of_measurement), ("%", "%"))

    def test_history_replays_each_transition_then_restores_cloud_snapshot(self):
        coordinator = types.SimpleNamespace(
            config_entry=types.SimpleNamespace(entry_id="entry"),
            data={"lock": {"lock_status": "已上锁", "lock_status_code": 2,
                           "queried_at": "2023-01-01T00:10:00+00:00"}},
        )
        sensor = LockStatusSensor(coordinator, {"device_id": "lock"})
        sensor.written = []
        sensor.replay_history([
            {"lock_status": "已开锁", "lock_status_code": 5,
             "occurred_at": "2023-01-01T00:01:00+00:00", "message_index": 1},
            {"lock_status": "已上锁", "lock_status_code": 2,
             "occurred_at": "2023-01-01T00:02:00+00:00", "message_index": 2},
        ])
        self.assertEqual([value for value, _ in sensor.written],
                         ["已开锁", "已上锁", "已上锁"])
        self.assertEqual([attrs["source"] for _, attrs in sensor.written],
                         ["history_action", "history_action", "cloud_poll"])
        self.assertEqual(sensor.written[0][1]["message_index"], 1)

    def test_newer_action_remains_current_until_next_cloud_sample(self):
        coordinator = types.SimpleNamespace(
            config_entry=types.SimpleNamespace(entry_id="entry"),
            data={"lock": {"lock_status": "已上锁", "lock_status_code": 2,
                           "queried_at": "2023-01-01T00:01:00+00:00"}},
        )
        sensor = LockStatusSensor(coordinator, {"device_id": "lock"})
        sensor.written = []
        sensor.replay_history([{"lock_status": "已开锁", "lock_status_code": 5,
                                "occurred_at": "2023-01-01T00:02:00+00:00",
                                "message_index": 3}])
        self.assertEqual(sensor.native_value, "已开锁")
        coordinator.data["lock"]["queried_at"] = "2023-01-01T00:03:00+00:00"
        self.assertEqual(sensor.native_value, "已上锁")


class HistorySetupTests(unittest.IsolatedAsyncioTestCase):
    async def test_actions_fetched_before_sensor_setup_are_replayed(self):
        entry = types.SimpleNamespace(entry_id="entry")
        coordinator = LockCoordinator(None, entry, None, [{"device_id": "lock"}])
        coordinator.data = {"lock": {"lock_status": "已上锁", "lock_status_code": 2,
                                     "queried_at": "2023-01-01T00:10:00+00:00"}}
        coordinator.replay_status_history("lock", [
            {"lock_status": "已开锁", "lock_status_code": 5,
             "occurred_at": "2023-01-01T00:02:00+00:00", "message_index": 1}
        ])
        sensor = LockStatusSensor(coordinator, {"device_id": "lock"})
        sensor.written = []
        await sensor.async_added_to_hass()
        self.assertEqual([value for value, _ in sensor.written], ["已开锁", "已上锁"])
        self.assertEqual(coordinator._pending_status_history, {})


if __name__ == "__main__":
    unittest.main()
