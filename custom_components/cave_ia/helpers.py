"""Utilitaires partagés (évite les imports circulaires entre plateformes)."""
from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .const import EVENT_UPDATED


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
