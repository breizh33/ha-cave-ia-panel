from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN, EVENT_UI_UPDATED
from .helpers import notify_updated
from .sensor import device_info


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    store = hass.data[DOMAIN][entry.entry_id]
    ui = store["ui"]

    entities: list[SwitchEntity] = [
        CaveSwitchEntity(
            hass,
            entry,
            ui,
            "dark_mode",
            "Cave IA Dark Mode",
            "mdi:theme-light-dark",
            bool(entry.options.get("dark_mode", False)),
        ),
        CaveSwitchEntity(hass, entry, ui, "show_add", "Cave IA Show Add", "mdi:plus-box", False),
        CaveSwitchEntity(hass, entry, ui, "show_management", "Cave IA Show Management", "mdi:cog", True),
        CaveSwitchEntity(hass, entry, ui, "show_legend", "Cave IA Show Legend", "mdi:information", False),
    ]
    async_add_entities(entities)


class CaveSwitchEntity(SwitchEntity, RestoreEntity):
    _attr_should_poll = False

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        ui: dict[str, Any],
        key: str,
        name: str,
        icon: str,
        default_on: bool,
    ) -> None:
        self.hass = hass
        self._entry = entry
        self._ui = ui
        self._key = key
        self.entity_id = f"switch.cave_ia_{key}"
        self._attr_name = name
        self._attr_unique_id = f"{entry.entry_id}_switch_{key}"
        self._attr_icon = icon
        self._attr_device_info = device_info(entry)
        self._ui.setdefault(key, default_on)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in ("on", "off"):
            restored = last_state.state == "on"
            self._ui[self._key] = restored
            self.async_write_ha_state()
            if self._key == "dark_mode":
                notify_updated(self.hass, self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id))

    @property
    def is_on(self) -> bool:
        return bool(self._ui.get(self._key, False))

    async def _set_state(self, value: bool) -> None:
        self._ui[self._key] = value
        self.async_write_ha_state()
        self.hass.bus.async_fire(EVENT_UI_UPDATED, {"key": self._key, "value": value})
        if self._key == "dark_mode":
            self.hass.config_entries.async_update_entry(self._entry, options={**self._entry.options, "dark_mode": value})
            notify_updated(self.hass, self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_state(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_state(False)
