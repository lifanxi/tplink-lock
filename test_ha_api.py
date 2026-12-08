"""Contract checks for the protocol copy installed inside Home Assistant."""

import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


PACKAGE = "_tplink_ha_api_test"
ROOT = Path(__file__).parent / "custom_components" / "tplink_lock"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT)]
sys.modules[PACKAGE] = package
for name in ("cloud", "api"):
    spec = importlib.util.spec_from_file_location(f"{PACKAGE}.{name}", ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

api = sys.modules[f"{PACKAGE}.api"]
cloud = sys.modules[f"{PACKAGE}.cloud"]


class HomeAssistantProtocolTests(unittest.TestCase):
    def setUp(self):
        self.session = {"terminalUUID": "terminal", "token": "token"}
        self.device = {"device_id": "lock-id"}

    def message(self, index, msg_id):
        return {
            "msgId": msg_id,
            "index": index,
            "msgType": 1,
            "msgSubType": [55],
            "time": 1700000000,
        }

    def reply(self, messages):
        return {"error_code": 0, "result": {"deviceId": "lock-id", "msgs": messages}}

    def test_status_keeps_unknown_values_distinct_from_zero(self):
        status = {"config": {"dev_manager": {"dev_status": {
            "lock_status": "2", "power_level": "84", "power_level_li": "99"
        }}}}
        parsed = api.decode_status(status)
        self.assertEqual(parsed["lock_status"], "已上锁")
        self.assertEqual((parsed["power_level_percent"], parsed["power_level_li_percent"]), (84, 99))
        unknown = api.decode_status({"config": {"dev_manager": {"dev_status": {}}}})
        self.assertIsNone(unknown["lock_status_code"])
        self.assertIsNone(unknown["power_level_percent"])
        self.assertIsNone(unknown["power_level_li_percent"])

    def test_message_types_keep_damage_and_battery_warnings_separate(self):
        damaged = api.decode_event({**self.message(1, "damage"), "msgSubType": [42]})
        low_lithium = api.decode_event({**self.message(2, "battery"), "msgType": 2,
                                        "msgSubType": [42]})
        self.assertEqual(damaged["event"], "门锁破坏")
        self.assertEqual(low_lithium["event"], "锂电池电量低")

    def test_inclusive_boundary_is_not_re_emitted(self):
        with patch.object(cloud, "request_cloud", return_value=self.reply([self.message(100, "old")])):
            result = api.fetch_history(self.session, self.device, start=100)
        self.assertEqual(result["events"], [])
        self.assertEqual(result["next_start"], 100)
        self.assertFalse(result["may_have_more"])

    def test_boundary_plus_new_action_advances_once(self):
        messages = [self.message(100, "old"), self.message(101, "new")]
        with patch.object(cloud, "request_cloud", return_value=self.reply(messages)):
            result = api.fetch_history(self.session, self.device, start=100)
        self.assertEqual([event["index"] for event in result["events"]], [101])
        self.assertEqual(result["next_start"], 101)

    def test_backwards_history_cursor_is_rejected(self):
        with patch.object(cloud, "request_cloud", return_value=self.reply([self.message(99, "old")])):
            with self.assertRaisesRegex(ValueError, "游标"):
                api.fetch_history(self.session, self.device, start=100)


if __name__ == "__main__":
    unittest.main()
