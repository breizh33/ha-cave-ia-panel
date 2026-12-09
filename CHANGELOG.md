# Changelog

## 0.8.0 — correctifs issus de l'audit de test de la v0.7.35

### Bloquants corrigés
- La recherche IA d'un vin échouait toujours (`KeyError` dans le gabarit de prompt) : gabarits réécrits,
  rendu en une passe sans interprétation des accolades.
- `NameError: task_name` et `AttributeError` quand `ai_task` est absent ou répond `None` :
  erreurs explicites (`AiTaskError`), état « en cours » toujours remis à zéro.
- Panel : `pickWine` non défini (clic sur l'autocomplétion) ; identifiants d'entités JS/Python alignés
  (thème sombre, interrupteurs d'affichage, case cible) ; « Ajouter à la cave » utilise désormais la fiche IA.

### Données
- Accès SQLite sérialisé (verrou réentrant) : fin des `IntegrityError` / lectures corrompues en multi-thread.
- Réduction de grille sans perte ; `place_bottle` valide la case, le vin et ne dépasse jamais le stock.
- Imports CSV / migration idempotents, séparateur détecté, lignes invalides ignorées (transaction unique).
- `upsert_wine` conserve les détails existants ; nom obligatoire ; correspondance floue stricte (nom, année, couleur).
- JSON corrompu toléré ; prix `30-40`, `1 200`, `~30€` pris en compte ; tri naturel des cases (R1C2 < R1C10).
- Fenêtre d'apogée évaluée correctement (`min ≤ année ≤ max`) ; année courante dynamique.
- Clés étrangères activées, index, `user_version`, mode WAL ; `en_cours` remis à 0 au démarrage.

### Sécurité
- XSS stocké supprimé dans le panel (échappement systématique) ; `iframe` sandboxé.
- Plus de fichier HTML public sous `/local` ; plan servi par websocket authentifié.
- Services sensibles réservés aux administrateurs ; chemins de fichiers contrôlés.
- `postMessage` vérifié (source = iframe du panel).

### Cycle de vie Home Assistant
- Services au niveau domaine, panel retiré au déchargement, base ouverte hors boucle d'événements.
- Instance unique, validation des clayettes, options conservant `dark_mode`, appareil HA, traductions FR/EN.
- Capteurs : calcul partagé par révision, attributs volumineux non enregistrés par le recorder.
- Panel : rendu uniquement si une entité de la cave change, listeners nettoyés, erreurs de service affichées.
