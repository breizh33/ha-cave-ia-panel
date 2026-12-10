from __future__ import annotations

import re
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_AI_ENTITY,
    CONF_COLS,
    CONF_ROWS,
    CONF_SHELVES_H,
    CONF_SHELVES_V,
    DEFAULT_COLS,
    DEFAULT_ROWS,
    DEFAULT_SHELVES_H,
    DEFAULT_SHELVES_V,
    DOMAIN,
)

_SHELVES_RE = re.compile(r"^\s*(\d+(\s*[,;]\s*\d+)*)?\s*$")


def _schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_ROWS, default=defaults.get(CONF_ROWS, DEFAULT_ROWS)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=50)
            ),
            vol.Required(CONF_COLS, default=defaults.get(CONF_COLS, DEFAULT_COLS)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=50)
            ),
            vol.Optional(CONF_SHELVES_H, default=defaults.get(CONF_SHELVES_H, DEFAULT_SHELVES_H)): str,
            vol.Optional(CONF_SHELVES_V, default=defaults.get(CONF_SHELVES_V, DEFAULT_SHELVES_V)): str,
        }
    )


def _validate(user_input: dict[str, Any]) -> dict[str, str]:
    """Valide les positions de clayettes (« 3,6 »). Retourne les erreurs par champ."""
    errors: dict[str, str] = {}
    for key in (CONF_SHELVES_H, CONF_SHELVES_V):
        if not _SHELVES_RE.match(str(user_input.get(key, ""))):
            errors[key] = "invalid_shelves"
    return errors


class CaveIAConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configuration initiale de la cave (une seule instance : base SQLite et services uniques)."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate(user_input)
            if not errors:
                return self.async_create_entry(title="Cave à Vin IA", data=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema(user_input or {}), errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        return CaveIAOptionsFlow(config_entry)


class CaveIAOptionsFlow(config_entries.OptionsFlow):
    """Modification des dimensions de la cave. Les bouteilles hors de la nouvelle grille sont
    conservées en base (jamais supprimées) et signalées dans les journaux."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        current = {**self._entry.data, **self._entry.options}
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate(user_input)
            if not errors:
                # On fusionne : les clés internes (ex. dark_mode) ne sont pas perdues.
                data = {**self._entry.options, **user_input}
                data[CONF_AI_ENTITY] = user_input.get(CONF_AI_ENTITY) or ""  # champ vidé = automatique
                return self.async_create_entry(title="", data=data)
            current = {**current, **user_input}
        schema = _schema(current).extend({
            vol.Optional(CONF_AI_ENTITY, description={"suggested_value": current.get(CONF_AI_ENTITY) or None}):
                selector.EntitySelector(selector.EntitySelectorConfig(domain="ai_task")),
        })
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
