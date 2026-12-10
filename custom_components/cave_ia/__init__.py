from __future__ import annotations

import asyncio
import copy
import logging
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv

from .const import (
    CONF_AI_ENTITY,
    CONF_COLS,
    CONF_ROWS,
    CONF_SHELVES_H,
    CONF_SHELVES_V,
    DB_FILENAME,
    DEFAULT_COLS,
    DEFAULT_CSV_FILENAME,
    DEFAULT_ROWS,
    DEFAULT_SHELVES_H,
    DEFAULT_SHELVES_V,
    DOMAIN,
    EVENT_UI_UPDATED,
    LEGACY_PLAN_RELATIVE_PATH,
    PANEL_ICON,
    PANEL_JS_URL,
    PANEL_TITLE,
    PANEL_URL_PATH,
    STATIC_URL_PATH,
    WS_LAYOUT_TYPE,
)
from .database import CaveDatabase
from .gemini import (
    fetch_cellar_advice_from_gemini,
    fetch_cellar_audit_from_gemini,
    fetch_food_pairing_from_gemini,
    fetch_purchase_evaluation_from_gemini,
    fetch_wine_from_gemini,
    scan_label_with_gemini,
)
from .gemini import resolve_ai_entity
from .helpers import async_normalize_entity_ids, field_value, notify_updated, parse_shelves
from .renderer import build_cellar_html

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS: list[str] = ["sensor", "text", "number", "switch"]

KEY_STATIC = f"{DOMAIN}_static_registered"
KEY_PANEL = f"{DOMAIN}_panel_registered"
FRONTEND_DIR = Path(__file__).parent / "frontend"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _stores(hass: HomeAssistant) -> list[dict[str, Any]]:
    return [v for v in hass.data.get(DOMAIN, {}).values() if isinstance(v, dict) and "db" in v]


def _get_store(hass: HomeAssistant) -> dict[str, Any]:
    stores = _stores(hass)
    if not stores:
        raise ServiceValidationError("Cave à Vin IA n'est pas chargée (aucune entrée configurée).")
    return stores[0]


async def _require_admin(hass: HomeAssistant, call: ServiceCall) -> None:
    """Les services destructifs / lisant le disque sont réservés aux administrateurs."""
    user_id = call.context.user_id
    if user_id is None:  # appel interne (automatisation, script, YAML)
        return
    user = await hass.auth.async_get_user(user_id)
    if user is None or not user.is_admin:
        raise Unauthorized(context=call.context)


def _resolve_plan_path(hass: HomeAssistant, configured: str) -> Path:
    candidate = Path(configured)
    if candidate.exists():
        return candidate
    for rel in ("cave_plan.json", "cave_plan(1).json", LEGACY_PLAN_RELATIVE_PATH):
        path = Path(hass.config.path(rel))
        if path.exists():
            return path
    return candidate


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    store = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    cfg = {**entry.data, **entry.options}
    if store:
        new_ai = str(cfg.get(CONF_AI_ENTITY) or "")
        if new_ai != store.get("ai_entity", ""):  # changement d'agent IA : appliqué à chaud, sans rechargement
            store["ai_entity"] = new_ai
            notify_updated(hass, store)
        same = (
            store.get("rows") == int(cfg.get(CONF_ROWS, DEFAULT_ROWS))
            and store.get("cols") == int(cfg.get(CONF_COLS, DEFAULT_COLS))
            and store.get("shelves_h") == str(cfg.get(CONF_SHELVES_H, DEFAULT_SHELVES_H))
            and store.get("shelves_v") == str(cfg.get(CONF_SHELVES_V, DEFAULT_SHELVES_V))
        )
        if same:
            return
    await hass.config_entries.async_reload(entry.entry_id)


# --------------------------------------------------------------------------- #
# Websocket : le HTML du casier est servi authentifié (plus de fichier public sous /local)
# --------------------------------------------------------------------------- #
@websocket_api.websocket_command({vol.Required("type"): WS_LAYOUT_TYPE})
@websocket_api.async_response
async def _ws_layout(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    stores = _stores(hass)
    if not stores:
        connection.send_error(msg["id"], "not_loaded", "Cave à Vin IA n'est pas chargée.")
        return
    store = stores[0]
    data = await hass.async_add_executor_job(store["db"].get_render_data)
    html = build_cellar_html(
        data, store["rows"], store["cols"], store["shelves_h"], store["shelves_v"],
        bool(store["ui"].get("dark_mode", False)),
    )
    connection.send_result(msg["id"], {"html": html})


# --------------------------------------------------------------------------- #
# Setup global (services enregistrés UNE fois, valides même après rechargement)
# --------------------------------------------------------------------------- #
async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    websocket_api.async_register_command(hass, _ws_layout)
    _register_services(hass)
    return True


def _register_services(hass: HomeAssistant) -> None:
    def _select_wine_id(store: dict[str, Any], wine_id: str) -> None:
        store["selected_wine_id"] = wine_id
        store["ui"]["selected_wine_id"] = wine_id
        hass.bus.async_fire(EVENT_UI_UPDATED, {"key": "selected_wine_id", "value": wine_id})

    async def _ai_guard(store: dict[str, Any], kind: str):
        lock: asyncio.Lock = store["locks"][kind]
        if lock.locked():
            raise ServiceValidationError("Une analyse est déjà en cours, patientez.")
        return lock

    async def _run_search(store: dict[str, Any], nom: str, couleur: str, annee: str) -> dict[str, Any]:
        db: CaveDatabase = store["db"]
        fiche = await fetch_wine_from_gemini(nom, couleur, annee, hass=hass)
        await hass.async_add_executor_job(db.set_search_state, False, "", fiche)
        existing_id = await hass.async_add_executor_job(
            db.find_matching_wine_id,
            field_value(fiche, "nom", nom), field_value(fiche, "annee", annee), field_value(fiche, "couleur", couleur),
        )
        if existing_id:
            _select_wine_id(store, existing_id)
        return fiche

    # ------------------------------------------------------------- recherche
    async def handle_lookup_wine(call: ServiceCall) -> dict[str, Any]:
        store = _get_store(hass)
        db = store["db"]
        nom = str(call.data.get("nom") or store["ui"].get("search_name", "")).strip()
        couleur = str(call.data.get("couleur") or store["ui"].get("search_color", "")).strip()
        annee = str(call.data.get("annee") or store["ui"].get("search_year", "")).strip()
        if not nom:
            await hass.async_add_executor_job(db.set_search_state, False, "Veuillez saisir un nom de vin.")
            notify_updated(hass, store)
            raise ServiceValidationError("Veuillez saisir un nom de vin.")
        lock = await _ai_guard(store, "search")
        async with lock:
            try:
                await hass.async_add_executor_job(db.set_search_state, True, "")
                notify_updated(hass, store)
                fiche = await _run_search(store, nom, couleur, annee)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Recherche IA échouée : %s", err)
                await hass.async_add_executor_job(db.set_search_state, False, str(err))
                notify_updated(hass, store)
                raise HomeAssistantError(str(err)) from err
            notify_updated(hass, store)
            deja = await hass.async_add_executor_job(
                db.wine_exists,
                field_value(fiche, "nom", nom),
                field_value(fiche, "annee", annee),
                field_value(fiche, "couleur", couleur),
            )
            return {"status": "ok", "fiche": {**fiche, "deja_en_cave": deja}}

    async def handle_scan_wine_label(call: ServiceCall) -> dict[str, Any]:
        store = _get_store(hass)
        db = store["db"]
        image_data = str(call.data.get("image_data") or "").strip()
        mime_type = str(call.data.get("mime_type") or "image/jpeg").strip()
        auto_search = bool(call.data.get("auto_search", True))
        if not image_data:
            await hass.async_add_executor_job(db.set_search_state, False, "Aucune photo d'étiquette reçue.")
            notify_updated(hass, store)
            raise ServiceValidationError("Aucune photo d'étiquette reçue.")
        lock = await _ai_guard(store, "search")
        async with lock:
            try:
                await hass.async_add_executor_job(db.set_search_state, True, "")
                notify_updated(hass, store)
                scanned = await scan_label_with_gemini(hass, image_data, mime_type)
                nom_val, couleur_val, annee_val = scanned["nom"], scanned["couleur"], scanned["annee"]
                hass.bus.async_fire(
                    EVENT_UI_UPDATED,
                    {"key": "label_scanned", "nom": nom_val, "couleur": couleur_val, "annee": annee_val,
                     "appellation": scanned.get("appellation", ""), "confiance": scanned.get("confiance", "90%")},
                )
                if not nom_val:
                    raise HomeAssistantError("Aucun nom de vin lisible sur l'étiquette.")
                fiche: dict[str, Any] = {}
                if auto_search:
                    fiche = await _run_search(store, nom_val, couleur_val, annee_val)
                else:
                    await hass.async_add_executor_job(db.set_search_state, False, "")
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Scan d'étiquette échoué : %s", err)
                await hass.async_add_executor_job(db.set_search_state, False, str(err))
                notify_updated(hass, store)
                if isinstance(err, HomeAssistantError):
                    raise
                raise HomeAssistantError(str(err)) from err
            notify_updated(hass, store)
            deja = bool(fiche) and await hass.async_add_executor_job(
                db.wine_exists,
                field_value(fiche, "nom", nom_val),
                field_value(fiche, "annee", annee_val),
                field_value(fiche, "couleur", couleur_val),
            )
            return {
                "status": "ok",
                "scanned": scanned,
                "fiche": ({**fiche, "deja_en_cave": deja} if fiche else {}),
            }

    # ------------------------------------------------------------------- IA
    async def _run_advice(store: dict[str, Any], key: str, build) -> dict[str, Any]:
        """Exécute une analyse IA : l'état « en cours » est TOUJOURS remis à zéro (try/except global)."""
        db = store["db"]
        lock = await _ai_guard(store, "advice")
        async with lock:
            conseil: dict[str, Any] = {}
            try:
                await hass.async_add_executor_job(db.set_advice_state, True, "")
                notify_updated(hass, store)
                inventory = await hass.async_add_executor_job(db.get_cellar_inventory_for_ai)
                prev = await hass.async_add_executor_job(db.get_advice_state)
                conseil = dict(prev.get("conseil") or {})
                result = await build(inventory)
                conseil[key] = result
                await hass.async_add_executor_job(db.set_advice_state, False, "", conseil)
                notify_updated(hass, store)
                return result
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Analyse IA (%s) échouée : %s", key, err)
                try:
                    await hass.async_add_executor_job(db.set_advice_state, False, str(err), conseil or None)
                finally:
                    notify_updated(hass, store)
                raise HomeAssistantError(str(err)) from err

    async def handle_pair_food_wine(call: ServiceCall) -> dict[str, Any]:
        store = _get_store(hass)
        plat = str(call.data.get("plat", "")).strip()
        objectif = str(call.data.get("objectif", "")).strip()

        async def build(inventory):
            accord = await fetch_food_pairing_from_gemini(hass, inventory, plat, objectif)
            return {
                "plat": plat or "Repas",
                "vin_recommande": accord.get("choix", ""),
                "position": accord.get("position", ""),
                "temperature_service": accord.get("service", ""),
                "carafer": accord.get("service", ""),
                "justification": accord.get("raison", ""),
                "reponse_texte": accord.get("reponse_texte", ""),
                "en_cave": True,
            }

        return {"status": "ok", "accord_sommelier": await _run_advice(store, "accord_sommelier", build)}

    async def handle_audit_cellar(call: ServiceCall) -> dict[str, Any]:
        store = _get_store(hass)
        budget_max = float(call.data.get("budget_max", 40.0) or 40.0)
        region = str(call.data.get("region_prioritaire", "Toutes") or "Toutes").strip()
        objectif = str(call.data.get("objectif", "")).strip()

        async def build(inventory):
            audit = await fetch_cellar_audit_from_gemini(
                hass, inventory, budget_max=budget_max, region_prioritaire=region, objectif=objectif
            )
            budget_txt = int(budget_max) if float(budget_max).is_integer() else budget_max
            return {
                "opportunite": f"Budget ≤ {budget_txt}€ • {region}",
                "titre": f"Audit cave — Région : {region}",
                "analyse": audit.get("bilan", ""),
                "achats_texte": audit.get("achats", ""),
                "suggestions_achat": [l.strip() for l in (audit.get("achats") or "").splitlines() if l.strip()],
            }

        return {"status": "ok", "conseil_achat": await _run_advice(store, "conseil_achat", build)}

    async def handle_evaluate_purchase(call: ServiceCall) -> dict[str, Any]:
        store = _get_store(hass)
        vin_convoite = str(call.data.get("vin_convoite", "")).strip()
        objectif = str(call.data.get("objectif", "")).strip()
        if not vin_convoite:
            await hass.async_add_executor_job(store["db"].set_advice_state, False, "Veuillez indiquer le nom du vin convoité.")
            notify_updated(hass, store)
            raise ServiceValidationError("Veuillez indiquer le nom du vin convoité.")

        async def build(inventory):
            opp = await fetch_purchase_evaluation_from_gemini(hass, inventory, vin_convoite, objectif)
            return {"vin_convoite": vin_convoite, **{k: opp.get(k, "") for k in (
                "ressemblance", "pertinence", "prix_conseille", "millesime_vise", "verdict", "analyse_texte")}}

        return {"status": "ok", "opportunite_achat": await _run_advice(store, "opportunite_achat", build)}

    async def handle_advise_sommelier(call: ServiceCall) -> dict[str, Any]:
        store = _get_store(hass)
        db = store["db"]
        plat = str(call.data.get("plat", "")).strip()
        objectif = str(call.data.get("objectif", "")).strip()
        lock = await _ai_guard(store, "advice")
        async with lock:
            try:
                await hass.async_add_executor_job(db.set_advice_state, True, "")
                notify_updated(hass, store)
                inventory = await hass.async_add_executor_job(db.get_cellar_inventory_for_ai)
                conseil = await fetch_cellar_advice_from_gemini(inventory, plat, objectif, hass=hass)
                await hass.async_add_executor_job(db.set_advice_state, False, "", conseil)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Conseil sommelier échoué : %s", err)
                await hass.async_add_executor_job(db.set_advice_state, False, str(err))
                notify_updated(hass, store)
                raise HomeAssistantError(str(err)) from err
            notify_updated(hass, store)
            return {"status": "ok", "conseil": conseil}

    # --------------------------------------------------------------- catalogue
    async def handle_add_wine(call: ServiceCall) -> None:
        store = _get_store(hass)
        db = store["db"]
        qty = call.data.get("nombre_bouteilles") or int(store["ui"].get("add_quantity", 1))
        nom = str(call.data.get("nom") or "").strip()
        use_lookup = bool(call.data.get("use_lookup", False)) or not nom

        fiche: dict[str, Any] | None = None
        if use_lookup:
            state = await hass.async_add_executor_job(db.get_search_state)
            res = state.get("resultat") or {}
            if isinstance(res, dict) and field_value(res, "nom"):
                fiche = copy.deepcopy(res)
        if fiche is None:
            if not nom:
                raise ServiceValidationError("Indiquez un nom de vin ou lancez d'abord une recherche IA.")
            fiche = {
                "nom": {"valeur": nom, "confiance": "100%"},
                "annee": {"valeur": str(call.data.get("annee", "") or ""), "confiance": "100%"},
                "couleur": {"valeur": str(call.data.get("couleur") or "Rouge"), "confiance": "100%"},
            }
        try:
            new_id = await hass.async_add_executor_job(db.upsert_wine, fiche, int(qty))
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        if use_lookup:  # évite d'ajouter deux fois le même résultat de recherche
            await hass.async_add_executor_job(db.set_search_state, False, "", {})
        _select_wine_id(store, new_id)
        notify_updated(hass, store)

    async def handle_filter_catalog(call: ServiceCall) -> None:
        store = _get_store(hass)
        query = str(call.data["query"] if "query" in call.data else store["ui"].get("catalog_filter", "")).strip()
        store["last_query"] = query
        store["last_query_limit"] = int(call.data.get("limit", 200))
        _select_wine_id(store, "")
        notify_updated(hass, store)

    async def handle_load_wine_card(call: ServiceCall) -> None:
        store = _get_store(hass)
        wine_id = str(call.data.get("wine_id") or store["ui"].get("selected_wine_id", "")).strip()
        _select_wine_id(store, wine_id)
        notify_updated(hass, store)

    async def handle_adjust_stock(call: ServiceCall) -> None:
        store = _get_store(hass)
        wid = str(call.data.get("wine_id") or store["ui"].get("selected_wine_id", "")).strip()
        await hass.async_add_executor_job(store["db"].adjust_stock, wid, int(call.data["delta"]))
        notify_updated(hass, store)

    async def handle_delete_wine(call: ServiceCall) -> None:
        await _require_admin(hass, call)
        store = _get_store(hass)
        wid = str(call.data.get("wine_id") or store["ui"].get("selected_wine_id", "")).strip()
        if not wid:
            raise ServiceValidationError("Aucun vin sélectionné.")
        await hass.async_add_executor_job(store["db"].delete_wine, wid)
        cur_sel = str(store.get("selected_wine_id", "") or "").strip()
        if cur_sel and (wid == cur_sel or wid.split("|")[0].strip() == cur_sel):
            _select_wine_id(store, "")
        notify_updated(hass, store)

    async def handle_place_bottle(call: ServiceCall) -> None:
        store = _get_store(hass)
        slot = str(call.data.get("slot") or store["ui"].get("target_slot", "")).strip()
        wid = str(call.data.get("wine_id") or store["ui"].get("selected_wine_id", "")).strip()
        placed = await hass.async_add_executor_job(store["db"].place_bottle, slot, wid)
        notify_updated(hass, store)
        if placed == 0:
            raise ServiceValidationError("Aucune case placée : case invalide, vin inconnu ou stock épuisé.")

    async def handle_clear_slot(call: ServiceCall) -> None:
        store = _get_store(hass)
        slot = str(call.data.get("slot") or store["ui"].get("target_slot", "")).strip()
        await hass.async_add_executor_job(store["db"].clear_slot, slot)
        notify_updated(hass, store)

    async def handle_clear_cellar(call: ServiceCall) -> None:
        await _require_admin(hass, call)
        store = _get_store(hass)
        await hass.async_add_executor_job(store["db"].clear_all_slots)
        notify_updated(hass, store)

    async def handle_auto_fill_cellar(call: ServiceCall) -> None:
        store = _get_store(hass)
        await hass.async_add_executor_job(store["db"].autofill_slots)
        notify_updated(hass, store)

    async def handle_merge_duplicates(call: ServiceCall) -> None:
        store = _get_store(hass)
        await hass.async_add_executor_job(store["db"].merge_duplicate_wines)
        notify_updated(hass, store)

    async def handle_import_csv(call: ServiceCall) -> None:
        await _require_admin(hass, call)
        store = _get_store(hass)
        raw = call.data.get("file_path") or hass.config.path(DEFAULT_CSV_FILENAME)
        if not hass.config.is_allowed_path(str(raw)):
            raise ServiceValidationError(f"Chemin non autorisé : {raw} (voir allowlist_external_dirs).")
        csv_file = Path(raw)
        if not await hass.async_add_executor_job(csv_file.is_file):
            raise ServiceValidationError(f"Fichier CSV introuvable : {raw}")
        try:
            count = await hass.async_add_executor_job(store["db"].import_csv, csv_file)
        except (OSError, UnicodeDecodeError) as err:
            raise HomeAssistantError(f"Lecture du CSV impossible : {err}") from err
        _LOGGER.info("Import CSV : %d vin(s) importé(s) depuis %s", count, raw)
        notify_updated(hass, store)

    async def handle_migrate_existing_cellar(call: ServiceCall) -> None:
        await _require_admin(hass, call)
        store = _get_store(hass)
        source_entity = str(call.data.get("source_entity") or "sensor.cave_a_vin_supersensor")
        plan_cfg = call.data.get("plan_path") or hass.config.path(LEGACY_PLAN_RELATIVE_PATH)
        plan_file = await hass.async_add_executor_job(_resolve_plan_path, hass, str(plan_cfg))
        if not hass.config.is_allowed_path(str(plan_file)):
            raise ServiceValidationError(f"Chemin non autorisé : {plan_file}")
        state_obj = hass.states.get(source_entity)
        vins_attr = state_obj.attributes.get("vins", {}) if state_obj else {}
        await hass.async_add_executor_job(store["db"].import_legacy_data, vins_attr, plan_file)
        notify_updated(hass, store)

    async def handle_set_cellar_layout(call: ServiceCall) -> dict[str, Any]:
        """Modifie lignes / colonnes / clayettes À CHAUD (sans rechargement de l'intégration)."""
        await _require_admin(hass, call)
        store = _get_store(hass)
        entry = hass.config_entries.async_get_entry(store["entry_id"])
        rows = int(call.data.get("nb_lignes", store["rows"]))
        cols = int(call.data.get("nb_colonnes", store["cols"]))
        try:
            shelves_h = parse_shelves(call.data.get("positions_clayettes", store["shelves_h"]), rows)
            shelves_v = parse_shelves(call.data.get("positions_clayettes_verticales", store["shelves_v"]), cols)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        sh, sv = ",".join(map(str, shelves_h)), ",".join(map(str, shelves_v))
        orphans = await hass.async_add_executor_job(store["db"].sync_grid_slots, rows, cols)
        store.update(rows=rows, cols=cols, shelves_h=sh, shelves_v=sv, orphans=orphans)
        if entry is not None:  # le store est déjà à jour : l'écouteur ne déclenche pas de rechargement
            hass.config_entries.async_update_entry(entry, options={
                **entry.options, CONF_ROWS: rows, CONF_COLS: cols, CONF_SHELVES_H: sh, CONF_SHELVES_V: sv})
        notify_updated(hass, store)
        return {"nb_lignes": rows, "nb_colonnes": cols, "positions_clayettes": sh,
                "positions_clayettes_verticales": sv, "hors_grille": orphans}

    async def handle_set_ai_agent(call: ServiceCall) -> dict[str, Any]:
        """Choisit l'entité ai_task utilisée pour toutes les interrogations IA (vide = automatique)."""
        await _require_admin(hass, call)
        store = _get_store(hass)
        entity_id = str(call.data.get("entity_id") or "").strip()
        if entity_id:
            if not entity_id.startswith("ai_task.") or hass.states.get(entity_id) is None:
                raise ServiceValidationError(f"« {entity_id} » n'est pas une entité ai_task connue.")
        store["ai_entity"] = entity_id
        entry = hass.config_entries.async_get_entry(store["entry_id"])
        if entry is not None:
            hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_AI_ENTITY: entity_id})
        notify_updated(hass, store)
        effective, problem = resolve_ai_entity(hass)
        return {"entity_id": entity_id, "effectif": effective or "", "probleme": problem}

    async def handle_release_out_of_grid_slots(call: ServiceCall) -> dict[str, Any]:
        await _require_admin(hass, call)
        store = _get_store(hass)
        released = await hass.async_add_executor_job(store["db"].release_orphan_slots)
        store["orphans"] = []
        notify_updated(hass, store)
        return {"liberees": released}

    async def handle_render_layout_html(call: ServiceCall) -> None:
        notify_updated(hass, _get_store(hass))

    services: dict[str, tuple[Any, vol.Schema]] = {
        "lookup_wine": (handle_lookup_wine, vol.Schema({
            vol.Optional("nom", default=""): str, vol.Optional("couleur", default=""): str,
            vol.Optional("annee", default=""): vol.All(vol.Any(str, int), vol.Coerce(str))})),
        "advise_sommelier": (handle_advise_sommelier, vol.Schema({
            vol.Optional("plat", default=""): str, vol.Optional("objectif", default=""): str})),
        "add_wine": (handle_add_wine, vol.Schema({
            vol.Optional("nombre_bouteilles"): vol.All(vol.Coerce(int), vol.Range(min=1, max=1000)),
            vol.Optional("nom"): str, vol.Optional("couleur"): str,
            vol.Optional("annee"): vol.All(vol.Any(str, int), vol.Coerce(str)),
            vol.Optional("use_lookup", default=False): bool})),
        "filter_catalog": (handle_filter_catalog, vol.Schema({
            vol.Optional("query"): str,
            vol.Optional("limit", default=200): vol.All(vol.Coerce(int), vol.Range(min=1, max=1000))})),
        "load_wine_card": (handle_load_wine_card, vol.Schema({vol.Optional("wine_id", default=""): str})),
        "adjust_stock": (handle_adjust_stock, vol.Schema({
            vol.Optional("wine_id", default=""): str, vol.Required("delta"): vol.Coerce(int)})),
        "delete_wine": (handle_delete_wine, vol.Schema({vol.Optional("wine_id", default=""): str})),
        "place_bottle": (handle_place_bottle, vol.Schema({
            vol.Optional("slot", default=""): str, vol.Optional("wine_id", default=""): str})),
        "clear_slot": (handle_clear_slot, vol.Schema({vol.Optional("slot", default=""): str})),
        "clear_cellar": (handle_clear_cellar, vol.Schema({})),
        "auto_fill_cellar": (handle_auto_fill_cellar, vol.Schema({})),
        "merge_duplicates": (handle_merge_duplicates, vol.Schema({})),
        "import_csv": (handle_import_csv, vol.Schema({vol.Optional("file_path"): str})),
        "migrate_existing_cellar": (handle_migrate_existing_cellar, vol.Schema({
            vol.Optional("source_entity", default="sensor.cave_a_vin_supersensor"): str,
            vol.Optional("plan_path"): str})),
        "set_cellar_layout": (handle_set_cellar_layout, vol.Schema({
            vol.Optional("nb_lignes"): vol.All(vol.Coerce(int), vol.Range(min=1, max=50)),
            vol.Optional("nb_colonnes"): vol.All(vol.Coerce(int), vol.Range(min=1, max=50)),
            vol.Optional("positions_clayettes"): vol.Any(str, [vol.Coerce(int)]),
            vol.Optional("positions_clayettes_verticales"): vol.Any(str, [vol.Coerce(int)])})),
        "set_ai_agent": (handle_set_ai_agent, vol.Schema({vol.Optional("entity_id", default=""): str})),
        "release_out_of_grid_slots": (handle_release_out_of_grid_slots, vol.Schema({})),
        "render_layout_html": (handle_render_layout_html, vol.Schema({})),
        "scan_wine_label": (handle_scan_wine_label, vol.Schema({
            vol.Required("image_data"): str, vol.Optional("mime_type", default="image/jpeg"): str,
            vol.Optional("auto_search", default=True): bool})),
        "pair_food_wine": (handle_pair_food_wine, vol.Schema({
            vol.Optional("plat", default=""): str, vol.Optional("objectif", default=""): str})),
        "audit_cellar": (handle_audit_cellar, vol.Schema({
            vol.Optional("budget_max", default=40): vol.All(vol.Coerce(float), vol.Range(min=1, max=100000)),
            vol.Optional("region_prioritaire", default="Toutes"): str, vol.Optional("objectif", default=""): str})),
        "evaluate_purchase": (handle_evaluate_purchase, vol.Schema({
            vol.Required("vin_convoite"): str, vol.Optional("objectif", default=""): str})),
    }
    ai_response_services = {
        "lookup_wine",
        "scan_wine_label",
        "pair_food_wine",
        "audit_cellar",
        "evaluate_purchase",
        "advise_sommelier",
        "set_cellar_layout",
        "set_ai_agent",
        "release_out_of_grid_slots",
    }
    for name, (handler, schema) in services.items():
        if name in ai_response_services:
            hass.services.async_register(DOMAIN, name, handler, schema=schema,
                                         supports_response=SupportsResponse.OPTIONAL)
        else:
            hass.services.async_register(DOMAIN, name, handler, schema=schema)


# --------------------------------------------------------------------------- #
# Entrée de configuration
# --------------------------------------------------------------------------- #
async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    cfg = {**entry.data, **entry.options}
    rows = int(cfg.get(CONF_ROWS, DEFAULT_ROWS))
    cols = int(cfg.get(CONF_COLS, DEFAULT_COLS))
    shelves_h = str(cfg.get(CONF_SHELVES_H, DEFAULT_SHELVES_H))
    shelves_v = str(cfg.get(CONF_SHELVES_V, DEFAULT_SHELVES_V))

    db: CaveDatabase = await hass.async_add_executor_job(CaveDatabase, Path(hass.config.path(DB_FILENAME)))
    orphans = await hass.async_add_executor_job(db.sync_grid_slots, rows, cols)

    if not hass.data.get(KEY_STATIC):
        await hass.http.async_register_static_paths([StaticPathConfig(STATIC_URL_PATH, str(FRONTEND_DIR), False)])
        hass.data[KEY_STATIC] = True

    if not hass.data.get(KEY_PANEL):
        await panel_custom.async_register_panel(
            hass=hass,
            webcomponent_name="cave-ia-panel",
            frontend_url_path=PANEL_URL_PATH,
            module_url=PANEL_JS_URL,
            sidebar_title=PANEL_TITLE,
            sidebar_icon=PANEL_ICON,
            require_admin=False,
        )
        hass.data[KEY_PANEL] = True

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "db": db,
        "rows": rows,
        "cols": cols,
        "shelves_h": shelves_h,
        "shelves_v": shelves_v,
        "rev": 0,
        "orphans": orphans,
        "entry_id": entry.entry_id,
        "ai_entity": str(cfg.get(CONF_AI_ENTITY) or ""),
        "locks": {"search": asyncio.Lock(), "advice": asyncio.Lock()},
        "ui": {
            "dark_mode": bool(entry.options.get("dark_mode", False)),
            "search_name": "", "search_color": "", "search_year": "", "catalog_filter": "",
            "target_slot": "R1C1", "selected_wine_id": "", "add_quantity": 1,
            "show_add": False, "show_management": True, "show_legend": False,
        },
        "last_query": "",
        "last_query_limit": 200,
        "selected_wine_id": "",
    }
    store = hass.data[DOMAIN][entry.entry_id]

    async def _refresh_all() -> None:
        notify_updated(hass, store)

    store["refresh"] = _refresh_all

    async_normalize_entity_ids(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    notify_updated(hass, store)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unloaded:
        return False
    data = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    if data and "db" in data:
        await hass.async_add_executor_job(data["db"].close)
    if not _stores(hass) and hass.data.pop(KEY_PANEL, None):
        frontend.async_remove_panel(hass, PANEL_URL_PATH)
    return True
