"""Utilitaires partagés (évite les imports circulaires entre plateformes)."""
from __future__ import annotations

from typing import Any

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import CANONICAL_ENTITY_IDS, DOMAIN, EVENT_UPDATED

_LOGGER = logging.getLogger(__name__)


def notify_updated(hass: HomeAssistant, store: dict[str, Any] | None) -> None:
    """Invalide le cache partagé des capteurs puis notifie les entités."""
    if store is not None:
        store["rev"] = int(store.get("rev", 0)) + 1
    hass.bus.async_fire(EVENT_UPDATED)


def field_value(fiche: Any, key: str, default: str = "") -> str:
    """Valeur d'un champ de fiche, que ce soit {"valeur": ..} ou une simple chaîne."""
    if not isinstance(fiche, dict):
        return default
    raw = fiche.get(key)
    if isinstance(raw, dict):
        raw = raw.get("valeur")
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip()


def async_normalize_entity_ids(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remet les entités de la cave sur leurs identifiants canoniques.

    Après réinstallation / suppression de l'entrée, d'anciennes entités « orphelines » gardent
    sensor.cave_ia_stock_status & co : les nouvelles se retrouvent en `_2` et le panel affiche des zéros.
    On supprime les orphelines puis on renomme les entités actuelles si leur identifiant a dérivé.
    """
    registry = er.async_get(hass)
    live_entry_ids = {e.entry_id for e in hass.config_entries.async_entries(DOMAIN)}

    for reg in list(registry.entities.values()):
        if reg.platform == DOMAIN and reg.config_entry_id not in live_entry_ids:
            _LOGGER.info("Entité orpheline supprimée du registre : %s", reg.entity_id)
            registry.async_remove(reg.entity_id)

    prefix = f"{entry.entry_id}_"
    for reg in er.async_entries_for_config_entry(registry, entry.entry_id):
        if not reg.unique_id.startswith(prefix):
            continue
        desired = CANONICAL_ENTITY_IDS.get(reg.unique_id[len(prefix):])
        if not desired or reg.entity_id == desired:
            continue
        holder = registry.async_get(desired)
        if holder is not None:
            if holder.platform == DOMAIN and holder.config_entry_id == entry.entry_id:
                continue  # l'autre entité de cette entrée sera traitée à son tour
            registry.async_remove(desired)
        _LOGGER.info("Entité renommée : %s → %s", reg.entity_id, desired)
        registry.async_update_entity(reg.entity_id, new_entity_id=desired)


def parse_shelves(raw: Any, dimension: int) -> list[int]:
    """Positions de clayettes (« 3,6 » ou liste) : entiers uniques, 1 ≤ n < dimension. Lève ValueError sinon."""
    if raw is None:
        return []
    items = raw if isinstance(raw, (list, tuple)) else str(raw).replace(";", ",").split(",")
    values: set[int] = set()
    for item in items:
        text = str(item).strip()
        if not text:
            continue
        if not text.isdigit():
            raise ValueError(f"« {text} » n'est pas un nombre entier.")
        n = int(text)
        if not 1 <= n < dimension:
            raise ValueError(
                f"Clayette {n} invalide : elle doit être comprise entre 1 et {dimension - 1} "
                f"(séparation après la ligne/colonne n°, pour {dimension} au total)."
            )
        values.add(n)
    return sorted(values)
