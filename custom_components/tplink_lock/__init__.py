"""Read-only TP-LINK smart lock integration for Home Assistant."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .client import LockClient, NETWORK_ERRORS
from .const import DOMAIN
from .coordinator import LockCoordinator

PLATFORMS = (Platform.SENSOR, Platform.BINARY_SENSOR, Platform.EVENT)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Discover locks, fetch their state, then create read-only entities."""
    client = LockClient(hass, entry)
    try:
        devices = await client.async_list_locks()
    except ConfigEntryAuthFailed:
        raise
    except NETWORK_ERRORS as exc:
        raise ConfigEntryNotReady(str(exc)) from exc
    if not devices:
        raise ConfigEntryNotReady("No TP-LINK smart locks found in this account")
    coordinator = LockCoordinator(hass, entry, client, devices)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Remove all entities and their polling callbacks."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
