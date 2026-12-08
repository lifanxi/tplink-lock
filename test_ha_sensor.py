"""Check which battery reading Home Assistant may use for the device header."""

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


class SensorEntity:
    pass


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
    "homeassistant.helpers": fake_module("homeassistant.helpers"),
    "homeassistant.helpers.update_coordinator": fake_module(
        "homeassistant.helpers.update_coordinator", CoordinatorEntity=CoordinatorEntity
    ),
    "homeassistant.helpers.device_registry": fake_module(
        "homeassistant.helpers.device_registry", DeviceInfo=dict
    ),
}

with patch.dict(sys.modules, stubs):
    for name in ("const", "entity", "sensor"):
        spec = importlib.util.spec_from_file_location(f"{PACKAGE}.{name}", ROOT / f"{name}.py")
        loaded = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = loaded
        spec.loader.exec_module(loaded)
    BatterySensor = loaded.BatterySensor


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


if __name__ == "__main__":
    unittest.main()
