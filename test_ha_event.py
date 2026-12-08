"""Exercise event recording and cursor persistence without a full HA install."""

import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).parent / "custom_components" / "tplink_lock"
PACKAGE = "_tplink_ha_event_test"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT)]
sys.modules[PACKAGE] = package


def module(name, **members):
    value = types.ModuleType(name)
    value.__dict__.update(members)
    sys.modules[name] = value
    return value


class FakeEventEntity:
    async def async_added_to_hass(self):
        pass

    def async_on_remove(self, callback):
        pass

    def _trigger_event(self, kind, attributes):
        self.seen.append((kind, attributes))

    def async_write_ha_state(self):
        pass


class FakeStore:
    saved = {}

    def __init__(self, hass, version, key):
        self.key = key

    async def async_load(self):
        return self.saved.get(self.key)

    async def async_save(self, value):
        self.saved[self.key] = value


module("homeassistant")
module("homeassistant.components")
module("homeassistant.components.event", EventEntity=FakeEventEntity)
module("homeassistant.exceptions", ConfigEntryAuthFailed=type("ConfigEntryAuthFailed", (Exception,), {}))
module("homeassistant.helpers")
module("homeassistant.helpers.event", async_track_time_interval=lambda *args: lambda: None)
module("homeassistant.helpers.storage", Store=FakeStore)
module("homeassistant.helpers.device_registry", DeviceInfo=dict)
module(f"{PACKAGE}.client", NETWORK_ERRORS=(OSError, ValueError))

for name in ("cloud", "api", "const", "entity", "event"):
    spec = importlib.util.spec_from_file_location(f"{PACKAGE}.{name}", ROOT / f"{name}.py")
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = loaded
    spec.loader.exec_module(loaded)

LockHistoryEvent = sys.modules[f"{PACKAGE}.event"].LockHistoryEvent
client_spec = importlib.util.spec_from_file_location(f"{PACKAGE}.client", ROOT / "client.py")
client_module = importlib.util.module_from_spec(client_spec)
sys.modules[client_spec.name] = client_module
client_spec.loader.exec_module(client_module)


class FakeClient:
    def __init__(self):
        self.starts = []

    async def async_history(self, device, start):
        self.starts.append(start)
        events = (
            [{"index": 10, "event": "关门上锁", "msg_type": 1,
              "msg_sub_types": [55], "content": " 室内关门上锁 ",
              "occurred_at": "2023-01-01T00:00:00+00:00"}]
            if start == 0 else []
        )
        return {"events": events, "next_start": 10 if events else start}


class FakeCoordinator:
    def __init__(self, client):
        self.client = client
        self.replayed = []

    def replay_status_history(self, device_id, actions):
        self.replayed.append((device_id, actions))


class HomeAssistantEventTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_action_is_recorded_once_across_restart(self):
        FakeStore.saved.clear()
        client = FakeClient()
        coordinator = FakeCoordinator(client)
        entry = types.SimpleNamespace(entry_id="entry-1")
        device = {"device_id": "lock-1", "name": "Door"}
        first = LockHistoryEvent(None, entry, coordinator, device)
        first.hass = None
        first.seen = []
        await first.async_added_to_hass()
        self.assertEqual(len(first.seen), 1)
        self.assertEqual(first.seen[0][0], "关门上锁")
        self.assertEqual(first.seen[0][1]["occurred_at"], "2023-01-01T00:00:00+00:00")
        self.assertEqual(first.seen[0][1]["detail"], "室内关门上锁")
        self.assertEqual(coordinator.replayed[0][1][0]["lock_status"], "已上锁")

        second = LockHistoryEvent(None, entry, coordinator, device)
        second.hass = None
        second.seen = []
        await second.async_added_to_hass()
        self.assertEqual(second.seen, [])
        self.assertEqual(client.starts, [0, 10])

    async def test_expired_token_refreshes_without_saving_password(self):
        old = {"cloudUserName": "account", "terminalUUID": "terminal", "token": "old",
               "refreshToken": "refresh"}
        entry = types.SimpleNamespace(data={"session": old})

        class FakeHass:
            def __init__(self):
                self.config_entries = self

            async def async_add_executor_job(self, function, *args):
                return function(*args)

            def async_update_entry(self, target, *, data):
                target.data = data

        client = client_module.LockClient(FakeHass(), entry)
        refreshed = {**old, "token": "new"}
        with patch.object(client_module.api, "fetch_status", side_effect=[
            client_module.cloud.CloudError({"error_code": -1}), {"lock_status": "已上锁"}
        ]) as status, patch.object(client_module.cloud, "refresh_session", return_value=refreshed):
            result = await client.async_status({"device_id": "lock-1"})
        self.assertEqual(result["lock_status"], "已上锁")
        self.assertEqual(entry.data["session"]["token"], "new")
        self.assertEqual(status.call_count, 2)
        self.assertNotIn("password", entry.data["session"])


if __name__ == "__main__":
    unittest.main()
