from __future__ import annotations

import csv
import functools
import hashlib
import json
import logging
import re
import sqlite3
import threading
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)

_SLOT_RE = re.compile(r"^R(\d{1,3})C(\d{1,3})$")
_NAME_STOPWORDS = {"chateau", "domaine", "cuvee", "clos", "du", "de", "la", "le", "les", "des", "d", "l"}
_EMPTY_VALUES = (None, "", "-", "N/A")


def _normalize(text: Any) -> str:
    nfkd = unicodedata.normalize("NFKD", str(text or ""))
    without_accents = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return " ".join(without_accents.lower().split())


def _name_key(text: Any) -> str:
    """Clé de comparaison d'un nom de vin (sans accents, ponctuation ni mots génériques)."""
    words = re.findall(r"[a-z0-9]+", _normalize(text))
    return " ".join(w for w in words if w not in _NAME_STOPWORDS)


def color_family(couleur: Any) -> str:
    """Famille de couleur normalisée (FR/EN) : rouge, blanc, rose, bulles, liquoreux, fortifie."""
    c = unicodedata.normalize("NFKD", str(couleur or "")).lower()
    c = "".join(ch for ch in c if not unicodedata.combining(ch))
    if re.search(r"efferv|champ|cremant|sparkling|prosecco|\bcava\b|\bbrut\b|petillant|bulles", c):
        return "bulles"
    if re.search(r"dessert|liquoreux|moelleux|sweet|\bdoux\b|late harvest", c):
        return "liquoreux"
    if re.search(r"fortified|fortifie|\bporto\b|\bport\b|banyuls|\bmuscat\b|\bvdn\b", c):
        return "fortifie"
    if re.search(r"\bblanc|\bwhite\b", c):
        return "blanc"
    if re.search(r"\bros[e]?\b|\brose\b", c):
        return "rose"
    return "rouge"


def _slot_key(slot: str) -> tuple[int, int, str]:
    """Tri naturel des cases : R1C2 < R1C10 < R2C1."""
    m = _SLOT_RE.match(str(slot))
    if m:
        return (int(m.group(1)), int(m.group(2)), "")
    return (10**6, 10**6, str(slot))


def _clean_id(wine_id: Any) -> str:
    return str(wine_id or "").split("|")[0].strip()


def _load_fiche(raw: Any) -> dict[str, Any]:
    """Décode fiche_json sans jamais lever : un JSON corrompu donne une fiche vide."""
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _load_json_dict(raw: Any) -> dict[str, Any]:
    return _load_fiche(raw)


def _is_meaningful(value: Any) -> bool:
    if isinstance(value, dict):
        value = value.get("valeur")
    return value not in _EMPTY_VALUES and str(value).strip() not in ("", "-")


def _parse_int(value: Any, default: int = 1) -> int:
    text = str(value if value is not None else "").strip()
    if not text:
        return default
    return int(float(text.replace(",", ".")))


_THOUSANDS_RE = re.compile(r"(?<=\d)[\s\u00a0\u202f](?=\d{3}(?!\d))")
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")
_RANGE_RE = re.compile(r"\d\s*(?:-|–|—|à|a|to)\s*\d")


def _parse_price(value: Any) -> float:
    """Prix d'une fiche : '25,5 €', '1 200', '30-40' (moyenne), '~30€'. 0.0 si illisible."""
    if isinstance(value, dict):
        value = value.get("valeur")
    text = str(value if value is not None else "")
    text = _THOUSANDS_RE.sub("", text)
    nums = [float(n.replace(",", ".")) for n in _NUM_RE.findall(text)]
    if not nums:
        return 0.0
    if len(nums) >= 2 and _RANGE_RE.search(text):
        return (nums[0] + nums[1]) / 2
    return nums[0]


def _locked(fn):
    """Sérialise tout accès à l'unique connexion SQLite partagée entre threads."""

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)

    return wrapper


class CaveDatabase:
    """Gestion SQLite centralisée des vins, requêtes filtrées, conseils IA et plan de cave."""

    SCHEMA_VERSION = 2

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._rows: int | None = None
        self._cols: int | None = None
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        try:
            self._conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:  # pragma: no cover - FS sans WAL
            pass
        self._init_schema()

    # ------------------------------------------------------------------ schéma
    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS vins (
                    wine_id TEXT PRIMARY KEY,
                    nom TEXT NOT NULL,
                    annee TEXT NOT NULL,
                    couleur TEXT NOT NULL,
                    nombre_bouteilles INTEGER NOT NULL DEFAULT 1,
                    fiche_json TEXT NOT NULL,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS casier (
                    slot TEXT PRIMARY KEY,
                    wine_id TEXT,
                    FOREIGN KEY (wine_id) REFERENCES vins(wine_id) ON DELETE SET NULL
                )
                """
            )
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_casier_wine ON casier(wine_id)")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS etat_recherche (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    en_cours INTEGER NOT NULL DEFAULT 0,
                    erreur TEXT NOT NULL DEFAULT '',
                    resultat_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO etat_recherche (id, en_cours, erreur, resultat_json) VALUES (1, 0, '', '{}')"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conseils_ia (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    en_cours INTEGER NOT NULL DEFAULT 0,
                    erreur TEXT NOT NULL DEFAULT '',
                    conseil_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO conseils_ia (id, en_cours, erreur, conseil_json) VALUES (1, 0, '', '{}')"
            )
            # Un redémarrage pendant une analyse ne doit pas laisser l'interface « en cours » à vie.
            self._conn.execute("UPDATE etat_recherche SET en_cours = 0")
            self._conn.execute("UPDATE conseils_ia SET en_cours = 0")
            self._conn.execute(f"PRAGMA user_version = {self.SCHEMA_VERSION}")

    @staticmethod
    def make_wine_id(nom: str, annee: str, couleur: str) -> str:
        raw = f"{_normalize(nom)}|{str(annee).strip()}|{_normalize(couleur)}"
        return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]

    # ------------------------------------------------------------------- grille
    @_locked
    def sync_grid_slots(self, rows: int, cols: int) -> list[str]:
        """Aligne la table `casier` sur la grille. Ne supprime JAMAIS une case occupée.

        Retourne les cases occupées désormais hors grille (à ré-affecter par l'utilisateur).
        """
        self._rows, self._cols = int(rows), int(cols)
        valid_slots = {f"R{r}C{c}" for r in range(1, rows + 1) for c in range(1, cols + 1)}
        with self._conn:
            existing = {r["slot"]: r["wine_id"] for r in self._conn.execute("SELECT slot, wine_id FROM casier")}
            self._conn.executemany(
                "INSERT INTO casier (slot, wine_id) VALUES (?, NULL)",
                [(s,) for s in valid_slots - existing.keys()],
            )
            self._conn.executemany(
                "DELETE FROM casier WHERE slot = ?",
                [(s,) for s, wid in existing.items() if s not in valid_slots and not wid],
            )
        orphans = sorted((s for s, wid in existing.items() if s not in valid_slots and wid), key=_slot_key)
        if orphans:
            _LOGGER.warning(
                "%d case(s) occupée(s) hors de la grille %dx%d conservée(s) : %s",
                len(orphans), rows, cols, ", ".join(orphans),
            )
        return orphans

    @_locked
    def get_orphan_slots(self) -> list[str]:
        if self._rows is None or self._cols is None:
            return []
        out = []
        for r in self._conn.execute("SELECT slot FROM casier WHERE wine_id IS NOT NULL"):
            m = _SLOT_RE.match(r["slot"])
            if not m or int(m.group(1)) > self._rows or int(m.group(2)) > self._cols:
                out.append(r["slot"])
        return sorted(out, key=_slot_key)

    @_locked
    def release_orphan_slots(self) -> int:
        """Libère les cases occupées situées hors de la grille : les bouteilles redeviennent « à ranger »."""
        orphans = self.get_orphan_slots()
        with self._conn:
            self._conn.executemany("DELETE FROM casier WHERE slot = ?", [(s,) for s in orphans])
        return len(orphans)

    def _slot_is_valid(self, slot: str) -> bool:
        m = _SLOT_RE.match(slot)
        if not m:
            return False
        r, c = int(m.group(1)), int(m.group(2))
        if r < 1 or c < 1:
            return False
        if self._rows is not None and self._cols is not None:
            return r <= self._rows and c <= self._cols
        return self._conn.execute("SELECT 1 FROM casier WHERE slot = ?", (slot,)).fetchone() is not None

    # ------------------------------------------------------------ états (UI/IA)
    @_locked
    def set_search_state(self, en_cours: bool = False, erreur: str = "", resultat: dict[str, Any] | None = None) -> None:
        with self._conn:
            if resultat is not None:
                self._conn.execute(
                    "UPDATE etat_recherche SET en_cours = ?, erreur = ?, resultat_json = ? WHERE id = 1",
                    (1 if en_cours else 0, erreur, json.dumps(resultat, ensure_ascii=False)),
                )
            else:
                self._conn.execute(
                    "UPDATE etat_recherche SET en_cours = ?, erreur = ? WHERE id = 1",
                    (1 if en_cours else 0, erreur),
                )

    @_locked
    def get_search_state(self) -> dict[str, Any]:
        row = self._conn.execute("SELECT * FROM etat_recherche WHERE id = 1").fetchone()
        if not row:
            return {"en_cours": False, "erreur": "", "resultat": {}}
        return {
            "en_cours": bool(row["en_cours"]),
            "erreur": row["erreur"] or "",
            "resultat": _load_json_dict(row["resultat_json"]),
        }

    @_locked
    def set_advice_state(self, en_cours: bool = False, erreur: str = "", conseil: dict[str, Any] | None = None) -> None:
        with self._conn:
            if conseil is not None:
                self._conn.execute(
                    "UPDATE conseils_ia SET en_cours = ?, erreur = ?, conseil_json = ? WHERE id = 1",
                    (1 if en_cours else 0, erreur, json.dumps(conseil, ensure_ascii=False)),
                )
            else:
                self._conn.execute(
                    "UPDATE conseils_ia SET en_cours = ?, erreur = ? WHERE id = 1",
                    (1 if en_cours else 0, erreur),
                )

    @_locked
    def get_advice_state(self) -> dict[str, Any]:
        row = self._conn.execute("SELECT * FROM conseils_ia WHERE id = 1").fetchone()
        if not row:
            return {"en_cours": False, "erreur": "", "conseil": {}}
        return {
            "en_cours": bool(row["en_cours"]),
            "erreur": row["erreur"] or "",
            "conseil": _load_json_dict(row["conseil_json"]),
        }

    # -------------------------------------------------------------------- vins
    @_locked
    def wine_exists(self, nom: str, annee: str, couleur: str) -> bool:
        wid = self.make_wine_id(nom, annee, couleur)
        return self._conn.execute("SELECT 1 FROM vins WHERE wine_id = ?", (wid,)).fetchone() is not None

    @_locked
    def find_matching_wine_id(self, nom: str, annee: str, couleur: str) -> str:
        """Retrouve un vin déjà en base : identifiant exact, sinon même nom (normalisé),
        même millésime et même couleur. Jamais de correspondance partielle de nom."""
        exact_id = self.make_wine_id(nom, annee, couleur)
        if self._conn.execute("SELECT 1 FROM vins WHERE wine_id = ?", (exact_id,)).fetchone():
            return exact_id
        key = _name_key(nom)
        if not key:
            return ""
        annee_s = str(annee or "").strip()
        couleur_k = _normalize(couleur)
        for r in self._conn.execute("SELECT wine_id, nom, annee, couleur FROM vins"):
            if _name_key(r["nom"]) != key:
                continue
            if annee_s and str(r["annee"]).strip() != annee_s:
                continue
            if couleur_k and _normalize(r["couleur"]) != couleur_k:
                continue
            return str(r["wine_id"])
        return ""

    @staticmethod
    def _extract_field(fiche: dict[str, Any], key: str, default: str = "-") -> str:
        raw = fiche.get(key)
        if isinstance(raw, dict):
            val = raw.get("valeur")
            return str(val).strip() if val not in (None, "") else default
        if raw not in (None, ""):
            return str(raw).strip()
        return default

    def _slots_by_wine(self) -> dict[str, list[str]]:
        mapping: dict[str, list[str]] = {}
        for r in self._conn.execute("SELECT slot, wine_id FROM casier WHERE wine_id IS NOT NULL AND wine_id != ''"):
            mapping.setdefault(r["wine_id"], []).append(r["slot"])
        for lst in mapping.values():
            lst.sort(key=_slot_key)
        return mapping

    def _row_to_wine_dict(self, r: sqlite3.Row, slots_map: dict[str, list[str]] | None = None) -> dict[str, Any]:
        wine_id = str(r["wine_id"] or "")
        nom, annee, couleur = str(r["nom"] or ""), str(r["annee"] or ""), str(r["couleur"] or "")
        nb_total = int(r["nombre_bouteilles"] or 0)
        fiche = _load_fiche(r["fiche_json"])
        if slots_map is None:
            slots_map = self._slots_by_wine()
        emplacements = list(slots_map.get(wine_id, []))
        label = f"{nom} ({annee}) — {couleur}" if annee else f"{nom} — {couleur}"
        ex = self._extract_field
        return {
            "wine_id": wine_id,
            "label": label,
            "nom": nom,
            "annee": annee,
            "couleur": couleur,
            "nombre_bouteilles": nb_total,
            "nb_non_placees": max(0, nb_total - len(emplacements)),
            "emplacements": emplacements,
            "appellation": ex(fiche, "appellation"),
            "provenance": ex(fiche, "provenance"),
            "cepages": ex(fiche, "cepages"),
            "note": ex(fiche, "note", "N/A"),
            "prix_moyen": ex(fiche, "prix_moyen"),
            "apogee": ex(fiche, "apogee"),
            "garde_conseillee": ex(fiche, "garde_conseillee"),
            "profil_aromatique": ex(fiche, "profil_aromatique"),
            "accords_mets": ex(fiche, "accords_mets"),
        }

    @_locked
    def search_wines(self, query: str = "", limit: int = 200) -> list[dict[str, Any]]:
        if int(limit) <= 0:
            return []
        tokens = [t for t in _normalize(query).split(" ") if t]
        rows = self._conn.execute(
            "SELECT wine_id, nom, annee, couleur, nombre_bouteilles, fiche_json FROM vins ORDER BY nom, annee"
        ).fetchall()
        slots_map = self._slots_by_wine()
        results: list[dict[str, Any]] = []
        for r in rows:
            haystack = _normalize(f"{r['nom']} {r['annee']} {r['couleur']}")
            if tokens and not all(tok in haystack for tok in tokens):
                continue
            results.append(self._row_to_wine_dict(r, slots_map))
            if len(results) >= int(limit):
                break
        return results

    @_locked
    def get_wine_by_id(self, wine_id: str) -> dict[str, Any] | None:
        clean_id = _clean_id(wine_id)
        if not clean_id:
            return None
        r = self._conn.execute(
            "SELECT wine_id, nom, annee, couleur, nombre_bouteilles, fiche_json FROM vins WHERE wine_id = ?",
            (clean_id,),
        ).fetchone()
        return self._row_to_wine_dict(r) if r else None

    @_locked
    def get_cellar_inventory_for_ai(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT wine_id, nom, annee, couleur, nombre_bouteilles, fiche_json "
            "FROM vins WHERE nombre_bouteilles > 0 ORDER BY annee ASC, nom ASC"
        ).fetchall()
        slots_map = self._slots_by_wine()
        inventory: list[dict[str, Any]] = []
        for r in rows:
            item = self._row_to_wine_dict(r, slots_map)
            inventory.append(
                {
                    "wine_id": item["wine_id"],
                    "nom": item["nom"],
                    "annee": item["annee"],
                    "couleur": item["couleur"],
                    "stock": item["nombre_bouteilles"],
                    "emplacements": item["emplacements"],
                    "appellation": item["appellation"],
                    "apogee": item["apogee"],
                    "garde": item["garde_conseillee"],
                    "prix_moyen": item["prix_moyen"],
                    "accords_mets": item["accords_mets"],
                }
            )
        return inventory

    @staticmethod
    def _identity(fiche: dict[str, Any]) -> tuple[str, str, str]:
        def _get(key: str, default: str = "") -> str:
            raw = fiche.get(key, default)
            if isinstance(raw, dict):
                raw = raw.get("valeur", default)
            return str(raw if raw is not None else default).strip()

        return _get("nom"), _get("annee"), _get("couleur")

    def _upsert_locked(self, fiche: dict[str, Any], qty: int, replace_qty: bool) -> str:
        nom, annee, couleur = self._identity(fiche)
        if not nom:
            raise ValueError("Le nom du vin est obligatoire.")
        wine_id = self.make_wine_id(nom, annee, couleur)
        qty = max(0, int(qty))
        existing = self._conn.execute(
            "SELECT nombre_bouteilles, fiche_json FROM vins WHERE wine_id = ?", (wine_id,)
        ).fetchone()
        if existing:
            merged = _load_fiche(existing["fiche_json"])
            merged.update({k: v for k, v in fiche.items() if _is_meaningful(v)})
            new_qty = qty if replace_qty else max(0, int(existing["nombre_bouteilles"]) + qty)
            self._conn.execute(
                "UPDATE vins SET nombre_bouteilles = ?, fiche_json = ?, updated_at = CURRENT_TIMESTAMP WHERE wine_id = ?",
                (new_qty, json.dumps(merged, ensure_ascii=False), wine_id),
            )
        else:
            self._conn.execute(
                "INSERT INTO vins (wine_id, nom, annee, couleur, nombre_bouteilles, fiche_json) VALUES (?, ?, ?, ?, ?, ?)",
                (wine_id, nom, annee, couleur, qty, json.dumps(fiche, ensure_ascii=False)),
            )
        return wine_id

    @_locked
    def upsert_wine(self, fiche: dict[str, Any], qty: int = 1, replace_qty: bool = False) -> str:
        """Ajoute un vin (ou ajoute `qty` bouteilles). Les détails déjà connus sont conservés.
        `replace_qty=True` fixe le stock à `qty` (imports idempotents)."""
        with self._conn:
            return self._upsert_locked(fiche, qty, replace_qty)

    def _free_excess_slots(self, wine_id: str, stock: int) -> None:
        placed = sorted(
            (r["slot"] for r in self._conn.execute("SELECT slot FROM casier WHERE wine_id = ?", (wine_id,))),
            key=_slot_key,
        )
        for slot in placed[max(0, stock):]:
            self._conn.execute("UPDATE casier SET wine_id = NULL WHERE slot = ?", (slot,))

    @_locked
    def adjust_stock(self, wine_id: str, delta: int) -> None:
        clean_id = _clean_id(wine_id)
        if not clean_id:
            return
        with self._conn:
            row = self._conn.execute("SELECT nombre_bouteilles FROM vins WHERE wine_id = ?", (clean_id,)).fetchone()
            if not row:
                return
            new_qty = max(0, int(row["nombre_bouteilles"]) + int(delta))
            self._conn.execute(
                "UPDATE vins SET nombre_bouteilles = ?, updated_at = CURRENT_TIMESTAMP WHERE wine_id = ?",
                (new_qty, clean_id),
            )
            self._free_excess_slots(clean_id, new_qty)

    @_locked
    def delete_wine(self, wine_id: str) -> None:
        clean_id = _clean_id(wine_id)
        if not clean_id:
            return
        with self._conn:
            self._conn.execute("UPDATE casier SET wine_id = NULL WHERE wine_id = ?", (clean_id,))
            self._conn.execute("DELETE FROM vins WHERE wine_id = ?", (clean_id,))

    # ------------------------------------------------------------------ casier
    @staticmethod
    def _parse_slots(raw_slots: str) -> list[str]:
        parts = [p.strip().upper() for p in str(raw_slots or "").replace(";", ",").split(",")]
        seen: list[str] = []
        for p in parts:
            if p and p not in seen:
                seen.append(p)
        return seen

    @_locked
    def place_bottle(self, slot: str, wine_id: str) -> int:
        """Place des bouteilles. Ignore les cases invalides et ne dépasse jamais le stock.
        Retourne le nombre de cases effectivement affectées."""
        slots = [s for s in self._parse_slots(slot) if self._slot_is_valid(s)]
        clean_id = _clean_id(wine_id)
        if not slots or not clean_id:
            return 0
        with self._conn:
            row = self._conn.execute("SELECT nombre_bouteilles FROM vins WHERE wine_id = ?", (clean_id,)).fetchone()
            if not row:
                return 0
            stock = int(row["nombre_bouteilles"])
            already = {r["slot"] for r in self._conn.execute("SELECT slot FROM casier WHERE wine_id = ?", (clean_id,))}
            elsewhere = len(already - set(slots))
            allowed = max(0, stock - elsewhere)
            placed = 0
            for s in slots[:allowed]:
                self._conn.execute("INSERT OR REPLACE INTO casier (slot, wine_id) VALUES (?, ?)", (s, clean_id))
                placed += 1
        if placed < len(slots):
            _LOGGER.debug("place_bottle: %d/%d case(s) placée(s) (stock=%d)", placed, len(slots), stock)
        return placed

    @_locked
    def clear_slot(self, slot: str) -> None:
        slots = self._parse_slots(slot)
        if not slots:
            return
        with self._conn:
            self._conn.executemany("UPDATE casier SET wine_id = NULL WHERE slot = ?", [(s,) for s in slots])

    @_locked
    def clear_all_slots(self) -> None:
        with self._conn:
            self._conn.execute("UPDATE casier SET wine_id = NULL")

    @_locked
    def autofill_slots(self) -> int:
        placed = 0
        with self._conn:
            empty_slots = sorted(
                (r["slot"] for r in self._conn.execute("SELECT slot FROM casier WHERE wine_id IS NULL")),
                key=_slot_key,
            )
            empty_slots = [s for s in empty_slots if self._slot_is_valid(s)]
            counts = {r["wine_id"]: int(r["cnt"]) for r in self._conn.execute(
                "SELECT wine_id, COUNT(*) AS cnt FROM casier WHERE wine_id IS NOT NULL GROUP BY wine_id")}
            idx = 0
            for w in self._conn.execute("SELECT wine_id, nombre_bouteilles FROM vins ORDER BY nom, annee").fetchall():
                to_place = max(0, int(w["nombre_bouteilles"]) - counts.get(w["wine_id"], 0))
                for _ in range(to_place):
                    if idx >= len(empty_slots):
                        return placed
                    self._conn.execute("UPDATE casier SET wine_id = ? WHERE slot = ?", (w["wine_id"], empty_slots[idx]))
                    idx += 1
                    placed += 1
        return placed

    # --------------------------------------------------------------- fusion
    @_locked
    def merge_duplicate_wines(self) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT wine_id, nom, annee, couleur, nombre_bouteilles, fiche_json, updated_at "
            "FROM vins ORDER BY updated_at DESC, wine_id ASC"
        ).fetchall()
        groups: dict[tuple[str, str, str], list[sqlite3.Row]] = {}
        for r in rows:
            key = (_normalize(r["nom"]), str(r["annee"] or "").strip(), _normalize(r["couleur"]))
            groups.setdefault(key, []).append(r)

        merged_groups = removed_rows = 0
        with self._conn:
            for (_n, annee, _c), group_rows in groups.items():
                if len(group_rows) <= 1:
                    continue
                merged_groups += 1
                keeper = group_rows[0]
                keeper_id = keeper["wine_id"]
                total_qty = sum(max(0, int(item["nombre_bouteilles"] or 0)) for item in group_rows)
                best_fiche: dict[str, Any] = {}
                for item in reversed(group_rows):
                    for k, v in _load_fiche(item["fiche_json"]).items():
                        if _is_meaningful(v):
                            best_fiche[k] = v
                for dup in group_rows[1:]:
                    self._conn.execute("UPDATE casier SET wine_id = ? WHERE wine_id = ?", (keeper_id, dup["wine_id"]))
                    self._conn.execute("DELETE FROM vins WHERE wine_id = ?", (dup["wine_id"],))
                    removed_rows += 1
                self._conn.execute(
                    "UPDATE vins SET nom = ?, annee = ?, couleur = ?, nombre_bouteilles = ?, fiche_json = ?, "
                    "updated_at = CURRENT_TIMESTAMP WHERE wine_id = ?",
                    (keeper["nom"].strip(), annee, keeper["couleur"].strip(), total_qty,
                     json.dumps(best_fiche, ensure_ascii=False), keeper_id),
                )
            # Cohérence : jamais plus de cases occupées que de bouteilles (on libère l'excédent,
            # on ne « fabrique » pas de stock).
            for r in self._conn.execute(
                "SELECT v.wine_id AS wid, v.nombre_bouteilles AS stock, COUNT(c.slot) AS placed "
                "FROM vins v JOIN casier c ON c.wine_id = v.wine_id GROUP BY v.wine_id"
            ).fetchall():
                if int(r["placed"]) > int(r["stock"]):
                    self._free_excess_slots(r["wid"], int(r["stock"]))
        return {"groupes_fusionnes": merged_groups, "doublons_supprimes": removed_rows}

    # --------------------------------------------------------------- imports
    @staticmethod
    def _detect_delimiter(header_line: str) -> str:
        counts = {d: header_line.count(d) for d in (",", ";", "\t")}
        best = max(counts, key=counts.get)
        return best if counts[best] > 0 else ","

    def _csv_row_to_fiche(self, row: dict[str, Any]) -> tuple[dict[str, Any], int] | None:
        row = {str(k).strip().lower(): v for k, v in row.items() if k is not None}

        def g(*keys: str, default: str = "") -> str:
            for k in keys:
                v = row.get(k)
                if v not in (None, ""):
                    return str(v).strip()
            return default

        nom = g("nom", "name")
        if not nom:
            return None
        annee = g("annee", "year")
        qty = _parse_int(g("nombre_bouteilles", "quantite", default="1"), 1)
        fiche = {
            "nom": {"valeur": nom, "confiance": "100%"},
            "annee": {"valeur": annee, "confiance": "100%"},
            "couleur": {"valeur": g("couleur", "color", default="Rouge"), "confiance": "100%"},
            "appellation": {"valeur": g("appellation", default="-"), "confiance": "95%"},
            "provenance": {"valeur": g("provenance", default="-"), "confiance": "95%"},
            "cepages": {"valeur": g("cepages", default="-"), "confiance": "90%"},
            "note": {"valeur": g("note", default="N/A"), "confiance": "90%"},
            "prix_moyen": {"valeur": g("prix_moyen", default="0"), "confiance": "90%"},
            "apogee": {"valeur": g("apogee", default=annee), "confiance": "85%"},
            "garde_conseillee": {"valeur": g("garde_conseillee", default="-"), "confiance": "85%"},
            "profil_aromatique": {"valeur": g("profil_aromatique", default="-"), "confiance": "85%"},
            "accords_mets": {"valeur": g("accords_mets", default="-"), "confiance": "85%"},
        }
        return fiche, qty

    @_locked
    def import_csv(self, csv_path: Path) -> int:
        """Importe un CSV (séparateur , ; ou tabulation détecté). Idempotent : le stock est
        fixé à la quantité du fichier. Les lignes invalides sont ignorées (et journalisées)."""
        parsed: list[tuple[dict[str, Any], int]] = []
        with Path(csv_path).open("r", encoding="utf-8-sig", newline="") as f:
            header = f.readline()
            f.seek(0)
            reader = csv.DictReader(f, delimiter=self._detect_delimiter(header))
            for line_no, row in enumerate(reader, start=2):
                try:
                    item = self._csv_row_to_fiche(row)
                except (ValueError, OverflowError) as err:
                    _LOGGER.warning("Import CSV : ligne %d ignorée (%s)", line_no, err)
                    continue
                if item:
                    parsed.append(item)
        with self._conn:
            for fiche, qty in parsed:
                self._upsert_locked(fiche, qty, replace_qty=True)
        return len(parsed)

    @_locked
    def import_legacy_data(
        self,
        supersensor_vins: dict[str, Any] | None = None,
        plan_json_path: Path | None = None,
    ) -> dict[str, int]:
        imported_wines = imported_slots = 0
        legacy_to_new_id: dict[str, str] = {}

        if isinstance(supersensor_vins, dict):
            for old_id, info in supersensor_vins.items():
                if not isinstance(info, dict):
                    continue
                try:
                    qty = _parse_int(info.get("nombre_bouteilles", 1), 1)
                    fiche = {k: v for k, v in info.items() if k != "nombre_bouteilles"}
                    new_id = self.upsert_wine(fiche, qty=qty, replace_qty=True)
                except (ValueError, OverflowError) as err:
                    _LOGGER.warning("Migration : vin %s ignoré (%s)", old_id, err)
                    continue
                legacy_to_new_id[str(old_id)] = new_id
                imported_wines += 1

        if plan_json_path and Path(plan_json_path).exists():
            try:
                raw_plan = json.loads(Path(plan_json_path).read_text(encoding="utf-8"))
            except (OSError, ValueError) as err:
                _LOGGER.error("Migration : plan illisible (%s) : %s", plan_json_path, err)
                raw_plan = {}
            slots_map = raw_plan.get("slots", raw_plan) if isinstance(raw_plan, dict) else {}
            if isinstance(slots_map, dict):
                for slot, val in slots_map.items():
                    if not str(slot).upper().startswith("R") or not val:
                        continue
                    raw_wid = (val.get("wine_id") or val.get("id")) if isinstance(val, dict) else str(val)
                    if not raw_wid:
                        continue
                    target = legacy_to_new_id.get(str(raw_wid), str(raw_wid))
                    imported_slots += self.place_bottle(str(slot), target)

        self.merge_duplicate_wines()
        return {"vins": imported_wines, "cases": imported_slots}

    # ------------------------------------------------------------ priorités
    @_locked
    def get_priority_wines(self, current_year: int | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if current_year is None:
            current_year = datetime.now().year
        rows = self._conn.execute(
            "SELECT wine_id, nom, annee, couleur, nombre_bouteilles, fiche_json "
            "FROM vins WHERE nombre_bouteilles > 0 ORDER BY annee ASC, nom ASC"
        ).fetchall()
        slots_map = self._slots_by_wine()
        scored: list[tuple[int, int, dict[str, Any]]] = []
        year_re = re.compile(r"\b(19\d\d|20\d\d)\b")

        for r in rows:
            item = self._row_to_wine_dict(r, slots_map)
            apogee_raw = str(item.get("apogee") or "").strip()
            garde_raw = str(item.get("garde_conseillee") or "").strip()
            couleur_low = str(item.get("couleur") or "").lower()
            annee_str = str(item.get("annee") or "").strip()
            vintage_yr = (
                int(annee_str)
                if re.fullmatch(r"[0-9]{4}", annee_str) and 1900 <= int(annee_str) <= 2100
                else None
            )

            years = [int(y) for y in year_re.findall(apogee_raw)] or [int(y) for y in year_re.findall(garde_raw)]
            lo = hi = None
            source_note = ""
            if years:
                lo, hi = min(years), max(years)
                source_note = f"Apogée/Garde : {apogee_raw if year_re.search(apogee_raw) else garde_raw}"
            else:
                blob = f"{garde_raw} {apogee_raw}".lower()
                rel: list[int] = []
                m_rel = re.search(r"(\d{1,2})\s*(?:à|a|-|–)\s*(\d{1,2})\s*ans?", blob)
                if m_rel:
                    rel = [int(m_rel.group(1)), int(m_rel.group(2))]
                else:
                    m_single = re.search(r"(\d{1,2})\s*ans?", blob)
                    if m_single:
                        rel = [int(m_single.group(1))]
                if rel and vintage_yr is not None:
                    lo = hi = vintage_yr + max(rel)
                    source_note = f"Garde ({garde_raw or apogee_raw}) sur millésime {vintage_yr}"

            garde_low = f"{garde_raw} {apogee_raw}".lower()
            if lo is not None and hi is not None:
                if current_year > hi + 1:
                    delta = hi - current_year
                    urgency, score = "Apogée dépassée", 10 + delta
                    raison = f"Fenêtre atteinte en {hi} (depuis {abs(delta)} an(s)) — à boire en priorité."
                elif lo - 1 <= current_year <= hi + 1:
                    urgency = "À boire maintenant"
                    score = 20 + max(0, lo - current_year) + max(0, current_year - hi)
                    raison = f"En pleine apogée ({lo if lo == hi else f'{lo}-{hi}'}) — fenêtre de dégustation optimale."
                elif lo - 4 <= current_year <= lo - 2:
                    urgency, score = "Apogée proche", 40 + (lo - current_year)
                    raison = f"Apogée autour de {lo} ({source_note}) — à surveiller."
                else:
                    continue
            elif any(k in garde_low for k in ("boire", "apogée", "apogee", "matur", "prêt", "pret", "maintenant", "rapide", "jeune")):
                urgency, score = "Fenêtre idéale", 35
                raison = f"Indication : {garde_raw or apogee_raw}."
            elif vintage_yr is not None:
                age = current_year - vintage_yr
                is_light = color_family(couleur_low) in ("rose", "blanc", "bulles", "liquoreux")
                threshold = 4 if is_light else 7
                if age < threshold:
                    continue
                urgency = "Millésime ancien" if age >= threshold + 3 else "À surveiller"
                score = 50 - min(25, age)
                raison = f"Millésime {vintage_yr} ({age} ans, apogée non renseignée) — à déguster prochainement."
            else:
                continue

            slots = item.get("emplacements") or []
            scored.append((score, vintage_yr if vintage_yr is not None else 9999, {
                "wine_id": item["wine_id"], "nom": item["nom"], "annee": item["annee"],
                "couleur": item["couleur"], "stock": item["nombre_bouteilles"],
                "emplacement": ", ".join(slots) if slots else "Non rangée",
                "apogee": item.get("apogee", "-"), "garde_conseillee": item.get("garde_conseillee", "-"),
                "urgence": urgency, "raison": raison,
            }))

        scored.sort(key=lambda t: (t[0], t[1]))
        return [entry for _, _, entry in scored[:limit]]

    # -------------------------------------------------------------- stats
    @_locked
    def get_summary_stats(self) -> dict[str, Any]:
        try:
            nb_refs = int(self._conn.execute("SELECT COUNT(*) FROM vins").fetchone()[0])
            total_inv = int(self._conn.execute("SELECT COALESCE(SUM(nombre_bouteilles), 0) FROM vins").fetchone()[0])
            total_plan = int(self._conn.execute(
                "SELECT COUNT(*) FROM casier WHERE wine_id IS NOT NULL AND wine_id != ''").fetchone()[0])
            total_val = 0.0
            for r in self._conn.execute("SELECT nombre_bouteilles, fiche_json FROM vins"):
                fiche = _load_fiche(r["fiche_json"])
                total_val += _parse_price(fiche.get("prix_moyen")) * int(r["nombre_bouteilles"] or 0)
        except sqlite3.OperationalError:
            return {"nb_references": 0, "total_inv": 0, "total_plan": 0, "total_valeur": 0.0, "hors_grille": []}
        return {
            "nb_references": nb_refs,
            "total_inv": total_inv,
            "total_plan": total_plan,
            "total_valeur": round(total_val, 2),
            "hors_grille": self.get_orphan_slots(),
        }

    @_locked
    def get_render_data(self) -> dict[str, Any]:
        vins_dict: dict[str, Any] = {}
        for r in self._conn.execute("SELECT wine_id, nombre_bouteilles, fiche_json FROM vins"):
            wid = str(r["wine_id"] or "")
            fiche = dict(_load_fiche(r["fiche_json"]))
            fiche["nombre_bouteilles"] = int(r["nombre_bouteilles"] or 0)
            if wid:
                vins_dict[wid] = fiche
        slots = {str(r["slot"]): r["wine_id"] for r in self._conn.execute("SELECT slot, wine_id FROM casier") if r["slot"]}
        return {"vins": vins_dict, "slots": slots}

    @_locked
    def close(self) -> None:
        self._conn.close()
