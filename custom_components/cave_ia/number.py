from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, EVENT_UI_UPDATED
from .sensor import device_info


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    store = hass.data[DOMAIN][entry.entry_id]
    ui = store["ui"]
    async_add_entities([CaveAddQuantityNumber(hass, entry, ui)])


class CaveAddQuantityNumber(NumberEntity):
    _attr_should_poll = False
    _attr_name = "Cave IA Bottle Quantity"
    _attr_icon = "mdi:numeric"
    _attr_native_min_value = 1
    _attr_native_max_value = 240
    _attr_native_step = 1

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, ui: dict[str, Any]) -> None:
        self.hass = hass
        self._entry = entry
        self._ui = ui
        self.entity_id = "number.cave_ia_bottle_quantity"
        self._attr_unique_id = f"{entry.entry_id}_number_add_quantity"
        self._attr_device_info = device_info(entry)
        self._ui.setdefault("add_quantity", 1)

    @property
    def native_value(self) -> float:
        return float(self._ui.get("add_quantity", 1))

    async def async_set_native_value(self, value: float) -> None:
        qty = max(1, int(value))
        self._ui["add_quantity"] = qty
        self.async_write_ha_state()
        self.hass.bus.async_fire(EVENT_UI_UPDATED, {"key": "add_quantity", "value": qty})
