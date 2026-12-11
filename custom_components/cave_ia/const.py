DOMAIN = "cave_ia"
INTEGRATION_VERSION = "0.8.21"

CONF_ROWS = "nb_lignes"
CONF_COLS = "nb_colonnes"
CONF_SHELVES_H = "positions_clayettes"
CONF_SHELVES_V = "positions_clayettes_verticales"
CONF_AI_ENTITY = "ai_task_entity"  # vide = choix automatique

DEFAULT_ROWS = 8
DEFAULT_COLS = 10
DEFAULT_SHELVES_H = "3,6"
DEFAULT_SHELVES_V = "2,5,8"

DB_FILENAME = "cave_ia.db"
DEFAULT_CSV_FILENAME = "import_vins.csv"
LEGACY_PLAN_RELATIVE_PATH = "www/cave/cave_plan.json"

# Le panel JS est servi depuis le dossier de l'intégration (plus d'écriture dans /config/www).
STATIC_URL_PATH = "/cave_ia_static"
PANEL_JS_URL = f"{STATIC_URL_PATH}/cave-ia-panel.js?v={INTEGRATION_VERSION}"
PANEL_URL_PATH = "cave-ia"
PANEL_TITLE = "Cave à Vin IA"
PANEL_ICON = "mdi:bottle-wine"

EVENT_UPDATED = f"{DOMAIN}_updated"
EVENT_UI_UPDATED = f"{DOMAIN}_ui_updated"

WS_LAYOUT_TYPE = f"{DOMAIN}/layout"

# Identifiants d'entités canoniques (le panel s'appuie dessus), indexés par la fin du unique_id.
CANONICAL_ENTITY_IDS = {
    "sensor_supersensor": "sensor.cave_ia_cellar_overview",
    "sensor_stock_monitor": "sensor.cave_ia_stock_status",
    "sensor_wine_search": "sensor.cave_ia_wine_lookup",
    "sensor_sommelier_advice": "sensor.cave_ia_ai_sommelier",
    "sensor_filtered_catalog": "sensor.cave_ia_filtered_wines",
    "sensor_selected_wine": "sensor.cave_ia_active_wine",
    "sensor_bottle_count": "sensor.cave_ia_total_bottles",
    "sensor_total_value": "sensor.cave_ia_cellar_value",
    "sensor_visual_version": "sensor.cave_ia_layout_revision",
    "number_add_quantity": "number.cave_ia_bottle_quantity",
    "switch_dark_mode": "switch.cave_ia_dark_mode",
    "switch_show_add": "switch.cave_ia_show_add",
    "switch_show_management": "switch.cave_ia_show_management",
    "switch_show_legend": "switch.cave_ia_show_legend",
    "text_target_slot": "text.cave_ia_target_slot",
    "text_selected_wine_id": "text.cave_ia_selected_wine_id",
    "text_catalog_filter": "text.cave_ia_catalog_filter",
    "text_search_name": "text.cave_ia_search_name",
    "text_search_color": "text.cave_ia_search_color",
    "text_search_year": "text.cave_ia_search_year",
}
