"""Common device metadata for TP-LINK lock entities."""

from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN


def device_info(device):
    return DeviceInfo(
        identifiers={(DOMAIN, device["device_id"])},
        name=device.get("name") or "TP-LINK 智能门锁",
        manufacturer="TP-LINK",
        model=device.get("model"),
    )
