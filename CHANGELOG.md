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

## 0.8.18 — dimensions de la cave modifiables depuis l'onglet Configuration

- Nouvelle carte **📐 Dimensions de la cave** (onglet *Configuration* du panel) : nombre de lignes, nombre de colonnes,
  clayettes horizontales et verticales. Validation en direct (valeurs entre 1 et dimension − 1), résumé
  « N emplacements • M compartiments », champs pré-remplis depuis la cave, bouton *Annuler les modifications*.
- Application **à chaud** : le plan se redessine immédiatement, sans rechargement ni redémarrage ; les valeurs sont
  enregistrées dans les options de l'intégration (elles restent aussi modifiables via *Paramètres → Appareils et services*).
- Réduire la grille demande confirmation ; les bouteilles hors de la nouvelle grille sont **conservées** et signalées,
  avec un bouton pour les remettre « à ranger ».
- Nouveaux services (administrateurs uniquement, réponse de service) : `set_cellar_layout`, `release_out_of_grid_slots`.

## 0.8.19 — agent IA configurable

- Nouvelle carte **🤖 Agent IA** dans l'onglet *Configuration* : liste déroulante de toutes les entités
  `ai_task` de Home Assistant (nom convivial + identifiant, agents indisponibles signalés) plus un mode
  **Automatique** (Google en priorité, sinon le premier disponible).
- Le choix s'applique **à chaud** à toutes les interrogations : recherche de vin, scan d'étiquette, accord mets-vins,
  audit, opportunité d'achat, conseil sommelier. Il est mémorisé (options de l'intégration) et survit aux redémarrages.
- **Jamais de bascule silencieuse** : si l'agent choisi a disparu ou est indisponible, l'interrogation s'arrête avec un
  message explicite (et la carte l'affiche) au lieu de partir vers un autre modèle (coût, qualité, confidentialité).
- Statut en direct : « Agent actuellement utilisé : … », ou le problème détecté ; message dédié si aucun agent n'existe.
- Nouveau service `set_ai_agent` (administrateurs ; vide = automatique) ; le champ est aussi disponible dans
  *Paramètres → Appareils et services → Cave à Vin IA → Configurer*.
- Capteur `sensor.cave_ia_cellar_overview` : attributs `ai_agent`, `ai_agent_effective`, `ai_agent_problem`.

## 0.8.20 — refonte visuelle (palette et bandeau supérieur alignés sur la maquette « Homelab »)

- **Bandeau « nuit étoilée »** : dégradé bleu nuit, étoiles, lune, nuages, scène illustrée en SVG (casier, bouteille,
  verre, cave réfrigérée 12,5 °C, fût, pousse de vigne reliés par des pointillés cyan). En thème clair : ciel de jour et soleil.
- **En-tête** : pastille ronde blanche avec verre à vin, titre « Cave à Vin IA », sous-titre dynamique
  (« N bouteilles · N références · N à ranger »), **pastille d'alerte blanche** (« À boire en priorité : N », point rouge ;
  « Rien d'urgent », point vert), boutons ronds **thème** et **actualiser** (↻).
- **Barre d'onglets** pleine largeur en pilules : onglet actif en vert d'eau teinté, comme sur la maquette.
- **Palette** : accent vert d'eau unique (`--accent`) à la place du bleu, rouge corail et ambre pour les états,
  fonds gris-bleu sombres (#13161b / #25282e / #2e3137), cartes à angles très arrondis (22 px), pastilles de statut
  en contour. Thèmes clair et sombre complets, tous deux testés.
- Le bouton ↻ force le redessin du plan et des listes.
- README : captures d'écran des thèmes sombre et clair (`docs/screenshots/`).

## 0.8.21 — bandeau plus compact

- Titre « Cave à Vin IA » ramené à **21 px** (26 px auparavant) ; tous les éléments du bandeau suivent le **même ratio
  (21/26 ≈ 0,81)** : icône, sous-titre, pastille d'alerte, boutons ronds, scène illustrée, lune/soleil, nuages, marges
  verticales. Une seule variable CSS (`--hs`) pilote l'échelle du bandeau.
- Hauteur du bandeau : ≈ 128 px → ≈ 118 px. Onglets et contenu inchangés. Captures du README mises à jour.
