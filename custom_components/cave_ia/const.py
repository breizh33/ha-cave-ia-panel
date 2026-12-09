DOMAIN = "cave_ia"
INTEGRATION_VERSION = "0.8.15"

CONF_ROWS = "nb_lignes"
CONF_COLS = "nb_colonnes"
CONF_SHELVES_H = "positions_clayettes"
CONF_SHELVES_V = "positions_clayettes_verticales"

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
