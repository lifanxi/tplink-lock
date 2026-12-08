"""Record cloud message actions as Home Assistant event entity states."""

import asyncio
from datetime import timedelta
from hashlib import sha256
import logging

from homeassistant.components.event import EventEntity
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .api import EVENT_LABELS, optional_uint, status_from_event
from .client import NETWORK_ERRORS
from .entity import device_info

_LOGGER = logging.getLogger(__name__)
EVENT_TYPES = sorted({"未知事件", *(label for kinds in EVENT_LABELS.values() for label in kinds.values())})


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(
        LockHistoryEvent(hass, entry, coordinator, device)
        for device in coordinator.devices
    )


class LockHistoryEvent(EventEntity):
    """Poll one lock's messages and publish each new action once."""

    _attr_has_entity_name = True
    _attr_name = "历史动作"
    _attr_event_types = EVENT_TYPES

    def __init__(self, hass, entry, coordinator, device):
        self._coordinator = coordinator
        self._client = coordinator.client
        self._device = device
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{device['device_id']}_history"
        self._attr_device_info = device_info(device)
        key = sha256(device["device_id"].encode()).hexdigest()[:20]
        self._store = Store(hass, 1, f"tplink_lock_{entry.entry_id}_{key}")
        self._cursor = 0
        self._poll_lock = asyncio.Lock()

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        saved = await self._store.async_load()
        if isinstance(saved, dict) and (cursor := optional_uint(saved.get("cursor"))) is not None:
            self._cursor = cursor
        self.async_on_remove(
            async_track_time_interval(self.hass, self._async_poll, timedelta(minutes=5))
        )
        await self._async_poll()

    async def _async_poll(self, _now=None):
        if self._poll_lock.locked():
            return
        async with self._poll_lock:
            try:
                history = await self._client.async_history(self._device, self._cursor)
            except ConfigEntryAuthFailed:
                self._entry.async_start_reauth(self.hass)
                return
            except NETWORK_ERRORS as exc:
                _LOGGER.warning("Cannot read TP-LINK lock history: %s", exc)
                return
            status_actions = []
            for event in history["events"]:
                index = optional_uint(event["index"])
                if index is None or index <= self._cursor:
                    continue
                action = event["event"]
                attributes = {
                    "action": action,
                    "occurred_at": event["occurred_at"],
                    "message_index": index,
                }
                if isinstance(content := event.get("content"), str) and content.strip():
                    attributes["detail"] = content.strip()
                self._trigger_event(
                    action if action in EVENT_TYPES else "未知事件",
                    attributes,
                )
                self.async_write_ha_state()
                if status := status_from_event(event):
                    status_actions.append(status)
                self._cursor = index
            self._coordinator.replay_status_history(self._device["device_id"], status_actions)
            if history["next_start"] > self._cursor:
                self._cursor = history["next_start"]
            await self._store.async_save({"cursor": self._cursor})
