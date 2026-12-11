# Cave à Vin IA — v0.8.21

Intégration HACS (`custom_components/cave_ia`) : gestion d'une cave à vin dans Home Assistant avec
**panel latéral** (thème clair/sombre), **plan de casier compartimenté**, base **SQLite** locale et
assistant **sommelier IA** (recherche de fiche, scan d'étiquette, accord mets-vins, audit de cave,
opportunité d'achat) via une entité `ai_task`.

## Aperçu

**Thème sombre**

![Cave à Vin IA — thème sombre](docs/screenshots/apercu_theme_sombre.png)

**Thème clair**

![Cave à Vin IA — thème clair](docs/screenshots/apercu_theme_clair.png)

## Prérequis

- Home Assistant **≥ 2025.8** (entités `ai_task`).
- Pour les fonctions IA : une entité *Tâche IA* (ex. intégration Google Generative AI, OpenAI, Anthropic…). L'agent se choisit dans *Configuration → Agent IA*.
  Sans elle, tout le reste fonctionne ; les services IA renvoient un message d'erreur explicite.
- Une seule instance de la cave par installation.

## Installation

1. HACS → dépôt personnalisé, ou copier `custom_components/cave_ia` dans `<config>/custom_components/`.
2. Redémarrer Home Assistant.
3. *Paramètres → Appareils et services → Ajouter une intégration → Cave à Vin IA*.
   Renseigner lignes/colonnes et clayettes (`3,6` = séparation après la 3ᵉ et la 6ᵉ ligne/colonne).

La base est `<config>/cave_ia.db` (à inclure dans vos sauvegardes).

## Ce qui change par rapport à la v0.7.35

Voir `CHANGELOG.md`. Points structurants :

- Le panel JS est servi depuis l'intégration (`/cave_ia_static/`) ; **plus aucun fichier écrit dans `/config/www`**.
- Le plan du casier est transmis par **websocket authentifié** et affiché dans un `iframe` *sandboxé* :
  l'inventaire n'est plus accessible sans authentification.
- Les services sont enregistrés une seule fois (`async_setup`) ; les services destructifs
  (`clear_cellar`, `delete_wine`, `import_csv`, `migrate_existing_cellar`) sont **réservés aux administrateurs**.
- `import_csv` : chemin vérifié par `allowlist_external_dirs`, séparateur `,` `;` ou tabulation détecté,
  import **idempotent** (le stock est fixé à la valeur du fichier).
- Réduire la grille **ne supprime plus** les bouteilles placées hors grille (elles sont conservées et signalées).

## Services

| Service | Rôle | Admin |
|---|---|---|
| `lookup_wine`, `scan_wine_label`, `pair_food_wine`, `audit_cellar`, `evaluate_purchase`, `advise_sommelier` | Fonctions IA | |
| `add_wine` | Ajoute un vin ; `use_lookup: true` réutilise la fiche de la dernière recherche IA | |
| `filter_catalog`, `load_wine_card`, `adjust_stock` | Catalogue | |
| `place_bottle`, `clear_slot`, `auto_fill_cellar`, `merge_duplicates`, `render_layout_html` | Plan de cave | |
| `set_ai_agent` | Choix de l'entité `ai_task` utilisée pour toutes les interrogations IA (carte *Agent IA* de l'onglet Configuration ; vide = automatique) | ✅ |
| `set_cellar_layout`, `release_out_of_grid_slots` | Dimensions (lignes, colonnes, clayettes) et cases hors grille — carte *Dimensions de la cave* de l'onglet Configuration | ✅ |
| `delete_wine`, `clear_cellar`, `import_csv`, `migrate_existing_cellar` | Opérations sensibles | ✅ |

`pair_food_wine` renvoie une réponse de service (`return_response`).

## Points d'attention

- **Fiabilité des données IA** : notes, prix, apogées et « confiance » sont **générés par un modèle**
  et peuvent être inexacts, surtout sans accès web. La « valeur estimée » de la cave en dépend : à prendre
  comme un ordre de grandeur.
- **Photo d'étiquette** : le fichier temporaire est transmis à `ai_task.generate_data` via
  `attachments: [{"path": …}]`. Le format exact des pièces jointes dépend de la version de Home Assistant :
  si le scan échoue avec une erreur de schéma, ouvrir une issue avec le message du journal.
- Le catalogue exposé au panel est limité à 200 références par défaut (`filter_catalog` → `limit`).

## Tests

```bash
pip install -r requirements_test.txt
pytest                      # 144 tests (dont intégration sur un vrai Home Assistant)
npm i jsdom && node tests/panel_smoke.js   # test du panel (XSS, websocket, listeners)
```

`tests/test_cave_ia.py` fonctionne sans Home Assistant ; `tests/test_ha_integration.py` est ignoré
automatiquement si `pytest-homeassistant-custom-component` n'est pas installé.
