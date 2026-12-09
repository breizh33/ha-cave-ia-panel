from __future__ import annotations

from typing import Any

from homeassistant.components.text import TextEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, EVENT_UI_UPDATED
from .helpers import notify_updated
from .sensor import device_info


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    store = hass.data[DOMAIN][entry.entry_id]
    ui = store["ui"]

    entities: list[TextEntity] = [
        CaveTextEntity(hass, entry, ui, "search_name", "Cave IA Search Name", "mdi:bottle-wine"),
        CaveTextEntity(hass, entry, ui, "search_color", "Cave IA Search Color", "mdi:palette"),
        CaveTextEntity(hass, entry, ui, "search_year", "Cave IA Search Year", "mdi:calendar"),
        CaveTextEntity(hass, entry, ui, "catalog_filter", "Cave IA Catalog Filter", "mdi:magnify"),
        CaveTextEntity(hass, entry, ui, "target_slot", "Cave IA Target Slot", "mdi:grid", "R1C1"),
        CaveTextEntity(hass, entry, ui, "selected_wine_id", "Cave IA Selected Wine ID", "mdi:barcode"),
    ]
    async_add_entities(entities)


class CaveTextEntity(TextEntity):
    _attr_should_poll = False

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        ui: dict[str, Any],
        key: str,
        name: str,
        icon: str,
        default_val: str = "",
    ) -> None:
        self.hass = hass
        self._entry = entry
        self._ui = ui
        self._key = key
        self.entity_id = f"text.cave_ia_{key}"
        self._attr_name = name
        self._attr_unique_id = f"{entry.entry_id}_text_{key}"
        self._attr_icon = icon
        self._attr_native_max = 200
        self._attr_device_info = device_info(entry)
        self._ui.setdefault(key, default_val)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_UI_UPDATED, self._handle_ui_sync)
        )

    @callback
    def _handle_ui_sync(self, event: Any) -> None:
        if event.data.get("key") == self._key:
            self.async_write_ha_state()

    @property
    def native_value(self) -> str:
        return str(self._ui.get(self._key, ""))

    async def async_set_value(self, value: str) -> None:
        self._ui[self._key] = value
        self.async_write_ha_state()
        self.hass.bus.async_fire(EVENT_UI_UPDATED, {"key": self._key, "value": value})

        store = self.hass.data[DOMAIN][self._entry.entry_id]
        if self._key == "catalog_filter":
            query = value.strip()
            store["last_query"] = query
            store["last_query_limit"] = 200
            if query:
                matches = await self.hass.async_add_executor_job(
                    store["db"].search_wines, query, 1
                )
                found_id = matches[0]["wine_id"] if matches else ""
            else:
                found_id = ""

            store["selected_wine_id"] = found_id
            self._ui["selected_wine_id"] = found_id
            self.hass.bus.async_fire(
                EVENT_UI_UPDATED, {"key": "selected_wine_id", "value": found_id}
            )
            notify_updated(self.hass, store)
        elif self._key == "selected_wine_id":
            store["selected_wine_id"] = value.strip()
            notify_updated(self.hass, store)
