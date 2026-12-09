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

## 0.8.16 — contrôle des versions 0.8.9 → 0.8.15

### Constaté et corrigé
- **Couleurs anglaises** (`Red Wine`, `White Wine`, `Dessert Wine`, `Sparkling`, `Fortified Wine`) : elles étaient dessinées
  en **rouge** dans le plan et traitées comme des rouges pour les priorités. Famille de couleur normalisée (FR/EN)
  côté Python et JS ; capsules *liquoreux* et *fortifié* ajoutées. Les identifiants de vins ne changent pas.
- **Prompt IA tronqué sans avertissement** : seules 100 références (triées par millésime croissant) étaient envoyées,
  les millésimes récents (2022+) disparaissaient. Limite portée à 300 et mention explicite
  « (… N autre(s) référence(s) non listée(s)) » si elle est atteinte.
- **Double exécution d'un service IA** : en cas d'échec de `callWS`, le panel relançait l'appel via `callService`
  (double coût, double analyse). Une seule exécution désormais ; l'erreur est remontée.
- `_findEntity` ne se rabat plus sur « n'importe quelle entité `cave_ia` ayant l'attribut » (risque d'afficher
  la mauvaise entité).
- Photos d'étiquette : purge des fichiers temporaires `cave_ia_tmp/label_*` de plus d'une heure (arrêt brutal de HA).
- Une réponse IA non structurée donne une fiche minimale marquée `incomplet: true` (aucun prix ni apogée inventé).

## 0.8.17 — correctif « tout à zéro » (régression de la 0.8.16)

- **Cause** : d'anciennes entités orphelines (restes d'une réinstallation / d'une ancienne entrée) gardaient les
  identifiants canoniques (`sensor.cave_ia_stock_status`…, état *unavailable*). Les vraies entités passaient en `_2`.
  La 0.8.15 s'en sortait grâce à un repli très large du panel que j'avais retiré en 0.8.16 → 0/0, 0 réf., 0 €,
  plus de vins prioritaires.
- **Correctif à la source** : au démarrage, les entités orphelines sont supprimées du registre et les entités
  de la cave dont l'identifiant a dérivé (`_2`…) sont **renommées** vers leur identifiant canonique.
- **Correctif dans le panel** : `_findEntity` préfère toujours une entité *vivante* (≠ unavailable) du même domaine,
  avec le bon suffixe (`_2` toléré), puis, si un attribut est exigé, toute entité vivante de la cave qui le porte.
- Tests : scénarios HA réels (orphelines + renommage) et jsdom (KPI et priorités avec doublons morts).
