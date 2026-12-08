"""Poll status without blocking Home Assistant's event loop."""

from datetime import timedelta
import logging

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import NETWORK_ERRORS
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
MAX_PENDING_STATUS_ACTIONS = 500


class LockCoordinator(DataUpdateCoordinator):
    """Share a status poll across every entity of one account."""

    def __init__(self, hass, entry, client, devices):
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=5),
        )
        self.client = client
        self.devices = devices
        self._status_replayers = {}
        self._pending_status_history = {}

    def register_status_replayer(self, device_id, replay):
        """Connect a status sensor and flush actions fetched during setup."""
        self._status_replayers[device_id] = replay
        if pending := self._pending_status_history.pop(device_id, None):
            replay(pending)

        def remove():
            if self._status_replayers.get(device_id) is replay:
                self._status_replayers.pop(device_id, None)

        return remove

    def replay_status_history(self, device_id, actions):
        """Deliver all inferred transitions in order, even during setup."""
        if not actions:
            return
        if replay := self._status_replayers.get(device_id):
            replay(actions)
        else:
            pending = self._pending_status_history.setdefault(device_id, [])
            pending.extend(actions)
            # Keep setup races safe without retaining unlimited actions if
            # the status sensor has been disabled.
            del pending[:-MAX_PENDING_STATUS_ACTIONS]

    async def _async_update_data(self):
        try:
            results = {}
            for device in self.devices:
                results[device["device_id"]] = await self.client.async_status(device)
            return results
        except ConfigEntryAuthFailed:
            raise
        except NETWORK_ERRORS as exc:
            raise UpdateFailed(str(exc)) from exc
