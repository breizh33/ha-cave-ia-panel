from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, EVENT_UPDATED
from .gemini import resolve_ai_entity
from .helpers import field_value

_LOGGER = logging.getLogger(__name__)
MAX_STATE_LEN = 255


def device_info(entry: ConfigEntry) -> DeviceInfo:
    return DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name="Cave à Vin IA", manufacturer="Cave IA")


async def _shared_snapshot(hass: HomeAssistant, store: dict[str, Any]) -> dict[str, Any]:
    """Stats / plan / priorités calculés UNE fois par révision (au lieu d'une fois par capteur)."""
    cache = store.setdefault("_snapshot", {"rev": -1})
    lock: asyncio.Lock = store.setdefault("_snapshot_lock", asyncio.Lock())
    async with lock:
        rev = int(store.get("rev", 0))
        if cache.get("rev") != rev:
            db = store["db"]
            stats = await hass.async_add_executor_job(db.get_summary_stats)
            render = await hass.async_add_executor_job(db.get_render_data)
            prio = await hass.async_add_executor_job(db.get_priority_wines, datetime.now().year, 50)
            cache.update(rev=rev, stats=stats, slots=render.get("slots", {}), prio=prio)
        return cache


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    store = hass.data[DOMAIN][entry.entry_id]
    db = store["db"]
    async_add_entities(
        [
            CaveSupersensor(hass, entry, db, store),
            CaveStockMonitorSensor(hass, entry, db, store),
            CaveWineSearchSensor(hass, entry, db),
            CaveSommelierAdviceSensor(hass, entry, db, store),
            CaveFilteredCatalogSensor(hass, entry, db),
            CaveSelectedWineSensor(hass, entry, db),
            CaveBottleCountSensor(hass, entry, db, store),
            CaveTotalValueSensor(hass, entry, db, store),
            CaveVisualVersionSensor(hass, entry, store),
        ],
        update_before_add=True,
    )


class _BaseCaveSensor(SensorEntity):
    _attr_should_poll = False
    # Les attributs volumineux (liste des vins, plan…) dépassent 16 Ko : ne pas les enregistrer.
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, db: Any) -> None:
        self.hass = hass
        self._entry = entry
        self._db = db
        self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.hass.bus.async_listen(EVENT_UPDATED, self._handle_update))

    async def _handle_update(self, _event: Any = None) -> None:
        try:
            await self.async_update()
        except Exception:  # noqa: BLE001 - un capteur en échec ne doit pas gêner les autres
            _LOGGER.exception("Mise à jour de %s impossible", self.entity_id)
            return
        self.async_write_ha_state()


class CaveSupersensor(_BaseCaveSensor):
    _attr_name = "Cave IA Cellar Overview"

    def __init__(self, hass, entry, db, store) -> None:
        super().__init__(hass, entry, db)
        self._store = store
        self.entity_id = "sensor.cave_ia_cellar_overview"
        self._attr_unique_id = f"{entry.entry_id}_sensor_supersensor"
        self._attrs: dict[str, Any] = {}

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._attrs

    async def async_update(self) -> None:
        snap = await _shared_snapshot(self.hass, self._store)
        stats = snap["stats"]
        total_inv = int(stats.get("total_inv", 0) or 0)
        total_plan = int(stats.get("total_plan", 0) or 0)
        self._attr_native_value = total_inv
        self._attrs = {
            **stats,
            "non_rangees": max(0, total_inv - total_plan),
            "nb_lignes": self._store.get("rows", 8),
            "nb_colonnes": self._store.get("cols", 10),
            "shelves_h": self._store.get("shelves_h", ""),
            "shelves_v": self._store.get("shelves_v", ""),
            "slots_map": snap["slots"],
            "prioritaires": snap["prio"],
            **self._ai_attrs(),
        }

    def _ai_attrs(self) -> dict[str, Any]:
        effective, problem = resolve_ai_entity(self.hass)
        return {
            "ai_agent": self._store.get("ai_entity", ""),  # vide = automatique
            "ai_agent_effective": effective or "",
            "ai_agent_problem": problem,
        }


class CaveStockMonitorSensor(_BaseCaveSensor):
    _attr_name = "Cave IA Stock Status"

    def __init__(self, hass, entry, db, store) -> None:
        super().__init__(hass, entry, db)
        self._store = store
        self.entity_id = "sensor.cave_ia_stock_status"
        self._attr_unique_id = f"{entry.entry_id}_sensor_stock_monitor"
        self._attrs: dict[str, Any] = {}

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._attrs

    async def async_update(self) -> None:
        stats = (await _shared_snapshot(self.hass, self._store))["stats"]
        total_inv = int(stats.get("total_inv", 0) or 0)
        total_plan = int(stats.get("total_plan", 0) or 0)
        self._attr_native_value = f"{total_plan}/{total_inv}"
        self._attrs = {
            "total_plan": total_plan,
            "total_inv": total_inv,
            "nb_references": int(stats.get("nb_references", 0) or 0),
            "non_rangees": max(0, total_inv - total_plan),
            "hors_grille": stats.get("hors_grille", []),
            "nb_lignes": self._store.get("rows", 8),
            "nb_colonnes": self._store.get("cols", 10),
            "shelves_h": self._store.get("shelves_h", ""),
            "shelves_v": self._store.get("shelves_v", ""),
        }


class CaveWineSearchSensor(_BaseCaveSensor):
    _attr_name = "Cave IA Wine Lookup"

    def __init__(self, hass, entry, db) -> None:
        super().__init__(hass, entry, db)
        self.entity_id = "sensor.cave_ia_wine_lookup"
        self._attr_unique_id = f"{entry.entry_id}_sensor_wine_search"
        self._attrs: dict[str, Any] = {}

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._attrs

    async def async_update(self) -> None:
        st = await self.hass.async_add_executor_job(self._db.get_search_state)
        res = st.get("resultat") if isinstance(st.get("resultat"), dict) else {}
        nom = field_value(res, "nom", "En attente")
        exists = False
        if nom != "En attente":
            exists = await self.hass.async_add_executor_job(
                self._db.wine_exists, nom, field_value(res, "annee"), field_value(res, "couleur")
            )
        self._attr_native_value = nom[:MAX_STATE_LEN]
        self._attrs = {
            **res,
            "en_cours": st.get("en_cours", False),
            "erreur": st.get("erreur", ""),
            "deja_en_cave": exists,
        }


class CaveSommelierAdviceSensor(_BaseCaveSensor):
    _attr_name = "Cave IA AI Sommelier"

    def __init__(self, hass, entry, db, store) -> None:
        super().__init__(hass, entry, db)
        self._store = store
        self.entity_id = "sensor.cave_ia_ai_sommelier"
        self._attr_unique_id = f"{entry.entry_id}_sensor_sommelier_advice"
        self._attrs: dict[str, Any] = {}

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._attrs

    async def async_update(self) -> None:
        st = await self.hass.async_add_executor_job(self._db.get_advice_state)
        conseil = dict(st.get("conseil") or {})
        conseil["prioritaires"] = (await _shared_snapshot(self.hass, self._store))["prio"]
        achat = conseil.get("conseil_achat")
        opp = field_value(achat, "opportunite", "Prêt") if isinstance(achat, dict) else "Prêt"
        self._attr_native_value = opp[:MAX_STATE_LEN]
        self._attrs = {**conseil, "en_cours": st.get("en_cours", False), "erreur": st.get("erreur", "")}


class CaveFilteredCatalogSensor(_BaseCaveSensor):
    _attr_name = "Cave IA Filtered Wines"

    def __init__(self, hass, entry, db) -> None:
        super().__init__(hass, entry, db)
        self.entity_id = "sensor.cave_ia_filtered_wines"
        self._attr_unique_id = f"{entry.entry_id}_sensor_filtered_catalog"
        self._attrs: dict[str, Any] = {"requete": "", "vins": []}

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._attrs

    async def async_update(self) -> None:
        store = self.hass.data[DOMAIN][self._entry.entry_id]
        query = store.get("last_query", "")
        vins = await self.hass.async_add_executor_job(self._db.search_wines, query, store.get("last_query_limit", 200))
        self._attr_native_value = len(vins)
        self._attrs = {"requete": query, "vins": vins}


class CaveSelectedWineSensor(_BaseCaveSensor):
    _attr_name = "Cave IA Active Wine"

    def __init__(self, hass, entry, db) -> None:
        super().__init__(hass, entry, db)
        self.entity_id = "sensor.cave_ia_active_wine"
        self._attr_unique_id = f"{entry.entry_id}_sensor_selected_wine"
        self._attrs: dict[str, Any] = {}

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._attrs

    async def async_update(self) -> None:
        store = self.hass.data[DOMAIN][self._entry.entry_id]
        selected_id = store.get("selected_wine_id", "")
        if not selected_id:
            self._attr_native_value, self._attrs = "Aucun", {}
            return
        fiche = await self.hass.async_add_executor_job(self._db.get_wine_by_id, selected_id)
        if fiche:
            self._attr_native_value, self._attrs = fiche["wine_id"], fiche
        else:
            self._attr_native_value, self._attrs = "Introuvable", {}


class CaveBottleCountSensor(_BaseCaveSensor):
    _attr_name = "Cave IA Total Bottles"
    _attr_native_unit_of_measurement = "bouteilles"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, hass, entry, db, store) -> None:
        super().__init__(hass, entry, db)
        self._store = store
        self.entity_id = "sensor.cave_ia_total_bottles"
        self._attr_unique_id = f"{entry.entry_id}_sensor_bottle_count"

    async def async_update(self) -> None:
        self._attr_native_value = (await _shared_snapshot(self.hass, self._store))["stats"]["total_inv"]


class CaveTotalValueSensor(_BaseCaveSensor):
    _attr_name = "Cave IA Cellar Value"
    _attr_native_unit_of_measurement = "€"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, hass, entry, db, store) -> None:
        super().__init__(hass, entry, db)
        self._store = store
        self.entity_id = "sensor.cave_ia_cellar_value"
        self._attr_unique_id = f"{entry.entry_id}_sensor_total_value"

    async def async_update(self) -> None:
        self._attr_native_value = (await _shared_snapshot(self.hass, self._store))["stats"]["total_valeur"]


class CaveVisualVersionSensor(SensorEntity):
    _attr_should_poll = False
    _attr_name = "Cave IA Layout Revision"
    _attr_icon = "mdi:counter"

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, store: dict[str, Any]) -> None:
        self.hass = hass
        self._entry = entry
        self._store = store
        self.entity_id = "sensor.cave_ia_layout_revision"
        self._attr_unique_id = f"{entry.entry_id}_sensor_visual_version"
        self._attr_device_info = device_info(entry)
        self._attr_native_value = int(time.time() * 1000)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.hass.bus.async_listen(EVENT_UPDATED, self._handle_update))

    async def _handle_update(self, _event: Any = None) -> None:
        self._attr_native_value = int(time.time() * 1000)
        self.async_write_ha_state()
