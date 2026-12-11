"""
Tests de non-régression de cave_ia (écrits à partir des bugs relevés sur la v0.7.35).

Chaque test décrit le comportement ATTENDU. Suite entièrement verte sur la v0.8.0.

Utilisation (à la racine du dépôt, à côté de custom_components/) :
    pip install pytest
    pytest tests/test_cave_ia.py -v

Aucune installation de Home Assistant n'est nécessaire (stub minimal ci-dessous).
Les tests « JS » nécessitent Node uniquement pour test_panel_js_syntax (ignoré sinon).
"""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import re
import shutil
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "cave_ia"


# --------------------------------------------------------------------------- #
# Chargement des modules sans Home Assistant
# --------------------------------------------------------------------------- #
def _stub_homeassistant() -> None:
    """Stub minimal UNIQUEMENT si Home Assistant n'est pas installé."""
    try:
        import homeassistant.core  # noqa: F401
        return
    except ImportError:
        pass
    if "homeassistant.core" in sys.modules:
        return
    ha = types.ModuleType("homeassistant")
    core = types.ModuleType("homeassistant.core")
    core.HomeAssistant = object
    sys.modules["homeassistant"] = ha
    sys.modules["homeassistant.core"] = core


def _load(name: str):
    _stub_homeassistant()
    spec = importlib.util.spec_from_file_location(f"cave_ia_{name}", PKG / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


gemini = _load("gemini")
database = _load("database")
renderer = _load("renderer")
CaveDatabase = database.CaveDatabase


def fiche(nom, annee="2015", couleur="Rouge", **extra):
    base = {
        "nom": {"valeur": nom},
        "annee": {"valeur": annee},
        "couleur": {"valeur": couleur},
    }
    base.update({k: {"valeur": v} for k, v in extra.items()})
    return base


@pytest.fixture
def db(tmp_path):
    d = CaveDatabase(tmp_path / "cave.db")
    d.sync_grid_slots(8, 10)
    yield d
    try:
        d.close()
    except Exception:
        pass


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# gemini.py
# --------------------------------------------------------------------------- #
class TestGeminiPrompts:
    def test_wine_search_prompt_is_formattable(self):
        """BUG #1 : accolades JSON non doublées -> KeyError dans .format()."""
        out = gemini._render_prompt(gemini.WINE_SEARCH_INSTRUCTIONS, nom="Margaux", couleur="Rouge", annee="2015")
        assert "Margaux" in out
        assert "{nom}" not in out and "{annee}" not in out

    @pytest.mark.parametrize(
        "tpl,kwargs",
        [
            ("ACCORD_METS_INSTRUCTIONS", dict(cave_resume="x", plat="p", objectif="o")),
            ("AUDIT_CAVE_INSTRUCTIONS", dict(annee_courante=2026, cave_resume="x", budget_max=40,
                                             region_prioritaire="Toutes", objectif="o")),
            ("OPPORTUNITE_ACHAT_INSTRUCTIONS", dict(vin_convoite="v", objectif="o", cave_resume="x")),
        ],
    )
    def test_other_prompts_are_formattable(self, tpl, kwargs):
        out = gemini._render_prompt(getattr(gemini, tpl), **kwargs)
        assert not re.search(r"\{(" + "|".join(kwargs) + r")\}", out), "placeholder non remplacé"

    def test_user_braces_are_not_doubled_in_prompt(self, monkeypatch):
        """Les accolades saisies par l'utilisateur doivent arriver intactes dans le prompt."""
        seen = {}

        async def fake(hass, task_name, instructions, **kw):
            seen["p"] = instructions
            return {"choix": "x"}

        monkeypatch.setattr(gemini, "_call_ha_ai_task", fake)
        run(gemini.fetch_food_pairing_from_gemini(object(), [], "plat {sauce}", ""))
        assert "{{sauce}}" not in seen["p"]
        assert "{sauce}" in seen["p"]


class TestGeminiErrorHandling:
    """Quand ai_task échoue ou est absent, l'erreur doit être explicite (pas NameError/AttributeError)."""

    @pytest.mark.parametrize(
        "fn,args",
        [
            ("fetch_food_pairing_from_gemini", ([], "plat")),
            ("fetch_cellar_audit_from_gemini", ([],)),
            ("fetch_purchase_evaluation_from_gemini", ([], "vin")),
        ],
    )
    def test_ai_task_raises_is_not_nameerror(self, monkeypatch, fn, args):
        """BUG #2 : `task_name` indéfini dans les except -> NameError."""
        async def boom(*a, **k):
            raise RuntimeError("service indisponible")

        monkeypatch.setattr(gemini, "_call_ha_ai_task", boom)
        with pytest.raises(Exception) as ei:
            run(getattr(gemini, fn)(object(), *args))
        assert not isinstance(ei.value, (NameError, AttributeError)), repr(ei.value)

    @pytest.mark.parametrize(
        "fn,args",
        [
            ("fetch_food_pairing_from_gemini", ([], "plat")),
            ("fetch_cellar_audit_from_gemini", ([],)),
            ("fetch_purchase_evaluation_from_gemini", ([], "vin")),
        ],
    )
    def test_ai_task_returns_none_is_not_attributeerror(self, monkeypatch, fn, args):
        """BUG #3 : parsed=None -> parsed.get() -> AttributeError."""
        async def none(*a, **k):
            return None

        monkeypatch.setattr(gemini, "_call_ha_ai_task", none)
        try:
            run(getattr(gemini, fn)(object(), *args))
        except AttributeError as e:  # noqa: PERF203
            pytest.fail(f"AttributeError non géré : {e}")
        except Exception:
            pass  # une exception métier explicite est acceptable

    def test_scan_label_without_ai_is_not_attributeerror(self):
        with pytest.raises(Exception) as ei:
            run(gemini.scan_label_with_gemini(None, "QUJD"))
        assert not isinstance(ei.value, AttributeError)

    def test_raw_text_lookup_is_flagged_incomplete(self, monkeypatch):
        """Contrat 0.8.9+ : une réponse non structurée donne une fiche minimale MARQUÉE « incomplet »
        (jamais de données inventées : ni prix ni apogée)."""
        monkeypatch.setattr(gemini, "WINE_SEARCH_INSTRUCTIONS", "{nom}{couleur}{annee}")

        async def raw(*a, **k):
            return {"raw_text": "Désolé, je ne sais pas."}

        monkeypatch.setattr(gemini, "_call_ha_ai_task", raw)
        res = run(gemini.fetch_wine_from_gemini("X", hass=object()))
        assert res.get("incomplet") is True
        assert "prix_moyen" not in res and "apogee" not in res

    def test_invalid_base64_gives_clean_error(self):
        with pytest.raises(ValueError):  # binascii.Error hérite de ValueError
            gemini._decode_image_data("%%%pas-du-base64%%%")


class TestGeminiMisc:
    def test_no_hardcoded_current_year(self):
        """BUG : current_year=2026 figé par défaut."""
        for fn in (gemini.fetch_cellar_audit_from_gemini,):
            d = inspect.signature(fn).parameters["current_year"].default
            assert d is None or d == "now", f"année figée : {d!r}"

    def test_advice_passes_current_year(self):
        src = inspect.getsource(gemini.fetch_cellar_advice_from_gemini)
        assert "current_year" in src

    def test_extract_json_block_variants(self):
        f = gemini._extract_json_block
        assert f('```json\n{"a": 1,}\n```') == {"a": 1}
        assert f('Voici: {"nom": "x"}')["nom"] == "x"
        assert f({"data": '{"k": "v"}'}) == {"k": "v"}
        assert f("pas de json") == {"raw_text": "pas de json"}

    def test_cave_lines_truncation_ignores_zero_stock(self):
        inv = [{"nom": f"Z{i}", "stock": 0} for i in range(150)] + [{"nom": "Bon", "stock": 3}]
        assert "Bon" in gemini._format_cave_lines(inv)

    def test_cave_lines_tolerates_bad_stock(self):
        gemini._format_cave_lines([{"nom": "a", "stock": "abc"}])  # ne doit pas lever


# --------------------------------------------------------------------------- #
# database.py
# --------------------------------------------------------------------------- #
class TestDatabaseConcurrency:
    def test_parallel_access_is_safe(self, tmp_path):
        """BUG : connexion unique partagée, verrou partiel -> IntegrityError / IndexError / UTF-8."""
        d = CaveDatabase(tmp_path / "c.db")
        errors: list[str] = []

        def worker(i: int):
            try:
                for k in range(120):
                    d.upsert_wine(fiche(f"W{i}_{k}", "2020"), qty=1)
                    d.get_summary_stats()
                    d.search_wines("w", 10)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{type(e).__name__}: {str(e)[:70]}")

        ts = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert not errors, set(errors)


class TestDatabaseSlots:
    def test_shrinking_grid_must_not_silently_lose_bottles(self, db):
        """BUG : sync_grid_slots supprime les cases hors grille (perte de plan)."""
        wid = db.upsert_wine(fiche("A"), qty=3)
        db.place_bottle("R5C5,R6C6,R1C1", wid)
        db.sync_grid_slots(2, 2)
        assert db.get_summary_stats()["total_plan"] == 3

    @pytest.mark.parametrize("bad", ["ZZZ", "R99C99", "R0C1", "R1C0"])
    def test_place_bottle_rejects_invalid_slots(self, db, bad):
        wid = db.upsert_wine(fiche("A"), qty=1)
        db.place_bottle(bad, wid)
        phantom = db._conn.execute("SELECT 1 FROM casier WHERE slot=?", (bad,)).fetchone()
        assert phantom is None

    def test_place_bottle_cannot_exceed_stock(self, db):
        wid = db.upsert_wine(fiche("A"), qty=2)
        db.place_bottle("R1C1,R1C2,R1C3,R1C4", wid)
        assert len(db.get_wine_by_id(wid)["emplacements"]) <= 2

    def test_place_bottle_unknown_wine_is_ignored(self, db):
        db.place_bottle("R1C1", "inexistant")
        assert db.get_summary_stats()["total_plan"] == 0

    def test_autofill_uses_natural_slot_order(self, db):
        """BUG : tri lexicographique -> R1C1, R1C10, R1C2..."""
        wid = db.upsert_wine(fiche("A"), qty=4)
        db.autofill_slots()
        assert db.get_wine_by_id(wid)["emplacements"] == ["R1C1", "R1C2", "R1C3", "R1C4"]

    def test_emplacements_sorted_naturally(self, db):
        wid = db.upsert_wine(fiche("A"), qty=3)
        db.place_bottle("R1C10,R1C2,R1C1", wid)
        assert db.get_wine_by_id(wid)["emplacements"] == ["R1C1", "R1C2", "R1C10"]

    def test_foreign_keys_enforced(self, db):
        assert db._conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


class TestDatabaseWines:
    def test_upsert_keeps_existing_details(self, db):
        """BUG : un second upsert minimal écrase apogée/prix."""
        db.upsert_wine(fiche("B", "2018", apogee="2025-2030", prix_moyen="30"), qty=1)
        wid = db.upsert_wine(fiche("B", "2018"), qty=1)
        assert db.get_wine_by_id(wid)["apogee"] == "2025-2030"

    def test_upsert_rejects_empty_name(self, db):
        with pytest.raises(ValueError):
            db.upsert_wine({"nom": "", "annee": "2020", "couleur": "Rouge"}, qty=1)

    def test_find_matching_respects_color(self, db):
        """BUG : la recherche floue ignore la couleur."""
        db.upsert_wine(fiche("Margaux", "2015", "Rouge"), qty=1)
        assert db.find_matching_wine_id("Margaux", "2015", "Blanc") == ""

    def test_find_matching_does_not_match_longer_name(self, db):
        db.upsert_wine(fiche("Pavillon Rouge du Chateau Margaux", "2015"), qty=1)
        assert db.find_matching_wine_id("Margaux", "2015", "Rouge") == ""

    @pytest.mark.parametrize("limit", [0, -5])
    def test_search_limit_non_positive(self, db, limit):
        db.upsert_wine(fiche("A"), qty=1)
        assert len(db.search_wines("", limit=limit)) == 0

    def test_adjust_stock_never_negative_and_frees_slots(self, db):
        wid = db.upsert_wine(fiche("A"), qty=2)
        db.place_bottle("R1C1,R1C2", wid)
        db.adjust_stock(wid, -5)
        w = db.get_wine_by_id(wid)
        assert w["nombre_bouteilles"] == 0 and w["emplacements"] == []

    def test_merge_does_not_inflate_stock(self, db):
        wid = db.upsert_wine(fiche("A"), qty=1)
        db.place_bottle("R1C1,R1C2,R1C3", wid)  # sur-placement
        db.merge_duplicate_wines()
        assert db.get_wine_by_id(wid)["nombre_bouteilles"] == 1


class TestDatabaseImport:
    def test_csv_is_idempotent(self, db, tmp_path):
        """BUG : ré-import = quantités doublées."""
        p = tmp_path / "i.csv"
        p.write_text("nom,annee,couleur,nombre_bouteilles\nMargaux,2015,Rouge,3\n", encoding="utf-8")
        db.import_csv(p)
        db.import_csv(p)
        wid = db.make_wine_id("Margaux", "2015", "Rouge")
        assert db.get_wine_by_id(wid)["nombre_bouteilles"] == 3

    def test_csv_semicolon_delimiter(self, db, tmp_path):
        """BUG : export Excel FR (;) -> 0 ligne importée, sans erreur."""
        p = tmp_path / "i.csv"
        p.write_text("nom;annee;couleur;nombre_bouteilles\nMargaux;2015;Rouge;3\n", encoding="utf-8")
        assert db.import_csv(p) == 1

    def test_csv_bad_row_is_atomic(self, db, tmp_path):
        """BUG : quantité invalide -> ValueError au milieu, import partiel."""
        p = tmp_path / "i.csv"
        p.write_text("nom,annee,couleur,nombre_bouteilles\nOK,2015,Rouge,2\nKO,2016,Rouge,abc\n", encoding="utf-8")
        try:
            db.import_csv(p)
        except Exception:
            pass
        assert db.get_summary_stats()["nb_references"] in (0, 1)  # tout ou rien, ou ligne KO ignorée

    def test_legacy_import_is_idempotent(self, db):
        legacy = {"old1": {**fiche("L", "2010"), "nombre_bouteilles": 2}}
        db.import_legacy_data(legacy, None)
        db.import_legacy_data(legacy, None)
        wid = db.make_wine_id("L", "2010", "Rouge")
        assert db.get_wine_by_id(wid)["nombre_bouteilles"] == 2


class TestDatabaseStats:
    def test_stats_survive_corrupt_json(self, db):
        """BUG : un fiche_json invalide fait planter toutes les stats."""
        db.upsert_wine(fiche("A"), qty=1)
        db._conn.execute("UPDATE vins SET fiche_json='{bad'")
        db._conn.commit()
        assert db.get_summary_stats()["nb_references"] == 1

    @pytest.mark.parametrize(
        "prix,attendu",
        [("30", 30.0), ("25,5 €", 25.5), ("30-40", 35.0), ("1 200", 1200.0), ("~30€", 30.0), ("1\u202f200 €", 1200.0)],
    )
    def test_price_parsing(self, tmp_path, prix, attendu):
        d = CaveDatabase(tmp_path / "p.db")
        d.upsert_wine(fiche("P", "2020", prix_moyen=prix), qty=1)
        assert d.get_summary_stats()["total_valeur"] == pytest.approx(attendu)

    def test_render_data_survives_corrupt_json(self, db):
        db.upsert_wine(fiche("A"), qty=1)
        db._conn.execute("UPDATE vins SET fiche_json='[1,2]'")
        db._conn.commit()
        db.get_render_data()  # ne doit pas lever


class TestDatabaseState:
    def test_in_progress_flags_reset_on_restart(self, tmp_path):
        """BUG : en_cours=1 persisté -> spinner infini après redémarrage."""
        p = tmp_path / "s.db"
        d = CaveDatabase(p)
        d.set_search_state(True, "")
        d.set_advice_state(True, "")
        d.close()
        d2 = CaveDatabase(p)
        assert d2.get_search_state()["en_cours"] is False
        assert d2.get_advice_state()["en_cours"] is False


class TestPriorityWines:
    def test_no_hardcoded_default_year(self):
        d = inspect.signature(CaveDatabase.get_priority_wines).parameters["current_year"].default
        assert d is None or d == "now" or d != 2026

    def test_wine_inside_apogee_window_is_drink_now(self, db):
        """BUG : fenêtre 2024-2028 en 2026 classée « Apogée proche » (max() au lieu de min<=y<=max)."""
        db.upsert_wine(fiche("C", "2012", apogee="2024-2028"), qty=1)
        res = {w["nom"]: w["urgence"] for w in db.get_priority_wines(2026)}
        assert res.get("C") == "À boire maintenant"

    def test_window_in_the_past_is_overdue(self, db):
        db.upsert_wine(fiche("D", "2000", apogee="2010-2015"), qty=1)
        res = {w["nom"]: w["urgence"] for w in db.get_priority_wines(2026)}
        assert res.get("D") == "Apogée dépassée"

    def test_far_future_is_not_listed(self, db):
        db.upsert_wine(fiche("E", "2020", apogee="2040"), qty=1)
        assert "E" not in {w["nom"] for w in db.get_priority_wines(2026)}


# --------------------------------------------------------------------------- #
# renderer.py
# --------------------------------------------------------------------------- #
class TestRenderer:
    def test_html_is_escaped(self, tmp_path):
        out = tmp_path / "c.html"
        data = {
            "vins": {"w1": {"nom": {"valeur": '<img src=x onerror=alert(1)>'}, "annee": {"valeur": "2015"},
                            "couleur": {"valeur": "Rouge"}}},
            "slots": {"R1C1": "w1"},
        }
        renderer.render_cellar_html(out, data, 2, 2, "", "", False)
        assert "<img src=x onerror" not in out.read_text(encoding="utf-8")

    @pytest.mark.parametrize("raw", ["a,b", "3;;6", "-1,0,99", None, ""])
    def test_parse_splits_robust(self, raw):
        assert all(1 <= s < 10 for s in renderer._parse_splits(raw, 10))

    def test_render_with_non_dict_fiche_values(self, tmp_path):
        data = {"vins": {"w1": {"nom": "Texte", "annee": 2015, "couleur": None}}, "slots": {"R1C1": "w1"}}
        renderer.render_cellar_html(tmp_path / "c.html", data, 2, 2, "1", "1", True)


# --------------------------------------------------------------------------- #
# Contrôles statiques : __init__.py, const.py, panel JS, cohérence Python/JS
# --------------------------------------------------------------------------- #
INIT_SRC = (PKG / "__init__.py").read_text(encoding="utf-8")


PANEL_JS = (PKG / "frontend" / "cave-ia-panel.js").read_text(encoding="utf-8")


def _created_entity_ids() -> set[str]:
    ids: set[str] = set()
    sw = (PKG / "switch.py").read_text(encoding="utf-8")
    ids |= {f"switch.cave_ia_{k}" for k in re.findall(r'CaveSwitchEntity\(\s*hass,\s*entry,\s*ui,\s*"(\w+)"', sw)}
    tx = (PKG / "text.py").read_text(encoding="utf-8")
    ids |= {f"text.cave_ia_{k}" for k in re.findall(r'CaveTextEntity\(hass, entry, ui, "(\w+)"', tx)}
    for f in ("sensor.py", "number.py"):
        ids |= set(re.findall(r'self\.entity_id = "([\w.]+)"', (PKG / f).read_text(encoding="utf-8")))
    return ids


class TestPanelJs:
    @pytest.mark.skipif(shutil.which("node") is None, reason="node absent")
    def test_panel_js_syntax(self, tmp_path):
        p = tmp_path / "panel.js"
        p.write_text(PANEL_JS, encoding="utf-8")
        r = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr

    def test_pick_wine_is_defined(self):
        """pickWine() était appelé sans jamais être défini (ReferenceError au clic)."""
        assert re.search(r"^\s*_pickWine\(\w+\)\s*\{", PANEL_JS, re.M)
        assert not re.search(r"(?<![_\w.])pickWine\(", PANEL_JS)

    def test_direct_entity_ids_exist_in_python(self):
        """BUG #5 : le JS cible des entity_id que Python ne crée pas."""
        direct = set(re.findall(r"['\"]((?:switch|text|number|sensor)\.cave_ia_\w+)['\"]", PANEL_JS))
        created = _created_entity_ids()
        missing = sorted(direct - created)
        assert not missing, f"entity_id utilisés par le JS mais non créés : {missing}"

    def test_html_is_escaped_in_panel(self):
        """XSS stocké : aucune fonction d'échappement dans le panel."""
        assert re.search(r"(function\s+esc\w*|const\s+esc\w*\s*=|_esc\w*\s*\(|escapeHtml)", PANEL_JS)

    def test_listeners_are_cleaned_up(self):
        assert "disconnectedCallback" in PANEL_JS

    def test_postmessage_checks_source(self):
        assert re.search(r"ev\.source\s*[!=]==|ev\.origin", PANEL_JS)

    def test_service_calls_are_caught(self):
        """Les callService non attendus doivent être rattrapés (.catch / try-await)."""
        unguarded = re.findall(r"(?<!await )this\._hass\.callService\(", PANEL_JS)
        assert not unguarded, f"{len(unguarded)} callService non attendus / non rattrapés"

    def test_gem_add_does_not_drop_ai_result(self):
        """BUG #6 : 'Vin IA' par défaut force toujours le chemin 'fiche manuelle minimale'."""
        assert "|| 'Vin IA'" not in PANEL_JS


class TestIntegrationSetup:
    def test_services_registered_at_domain_level(self):
        """Services enregistrés dans async_setup (valides après rechargement/suppression de l'entrée)."""
        assert "async def async_setup(" in INIT_SRC and "_register_services(hass)" in INIT_SRC

    def test_services_yaml_matches_registered_services(self):
        import yaml
        registered = set(re.findall(r'^        "(\w+)": \(handle_', INIT_SRC, re.M))
        documented = set(yaml.safe_load((PKG / "services.yaml").read_text(encoding="utf-8")))
        assert registered == documented, registered ^ documented

    def test_panel_is_removed_on_unload(self):
        assert "async_remove_panel" in INIT_SRC

    def test_database_created_in_executor(self):
        assert not re.search(r"^\s*db = CaveDatabase\(", INIT_SRC, re.M) or "async_add_executor_job(CaveDatabase" in INIT_SRC

    def test_no_debug_warning_logs(self):
        n = sum("[CAVE_IA DEBUG]" in l and "warning" in l for l in
                (INIT_SRC + (PKG / "gemini.py").read_text(encoding="utf-8")).splitlines())
        assert n == 0, f"{n} logs de debug au niveau WARNING"

    def test_html_not_published_under_public_www(self):
        const = (PKG / "const.py").read_text(encoding="utf-8")
        assert "HTML_OUTPUT_PATH" not in const
        assert "/local/" not in PANEL_JS and "/local/" not in INIT_SRC
        assert 'srcdoc' in PANEL_JS and "sandbox" in PANEL_JS

    def test_paths_use_hass_config_path(self):
        const = (PKG / "const.py").read_text(encoding="utf-8")
        assert '"/config/' not in const

    def test_import_csv_checks_allowed_path(self):
        assert "is_allowed_path" in INIT_SRC

    def test_single_instance_enforced(self):
        cf = (PKG / "config_flow.py").read_text(encoding="utf-8")
        manifest = json.loads((PKG / "manifest.json").read_text(encoding="utf-8"))
        assert "_abort_if_unique_id_configured" in cf or "single_instance_allowed" in cf \
            or manifest.get("single_config_entry")

    def test_ha_min_version_declared(self):
        hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
        assert "homeassistant" in hacs

    def test_iot_class_is_accurate(self):
        manifest = json.loads((PKG / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["iot_class"] != "cloud_polling"

    def test_ai_calls_outside_try_reset_flag(self):
        """set_advice_state(True) hors try -> flag bloqué si exception avant le try."""
        m = re.search(r"async def _run_advice.*?(?=\n    async def )", INIT_SRC, re.S).group(0)
        assert m.index("set_advice_state, True") > m.index("try:")
        assert "except Exception" in m

    def test_manifest_version_matches_const(self):
        manifest = json.loads((PKG / "manifest.json").read_text(encoding="utf-8"))
        const = (PKG / "const.py").read_text(encoding="utf-8")
        assert f'INTEGRATION_VERSION = "{manifest["version"]}"' in const


# --------------------------------------------------------------------------- #
# Régressions v0.8.16 : couleurs anglaises, troncature du prompt, nettoyage média
# --------------------------------------------------------------------------- #
class TestColorFamilies:
    @pytest.mark.parametrize(
        "couleur,famille",
        [
            ("Red Wine", "rouge"), ("Rouge", "rouge"), ("White Wine", "blanc"), ("Blanc", "blanc"),
            ("Rosé", "rose"), ("Rose", "rose"), ("Sparkling", "bulles"), ("Champagne", "bulles"),
            ("Crémant", "bulles"), ("Dessert Wine", "liquoreux"), ("Liquoreux", "liquoreux"),
            ("Fortified Wine", "fortifie"), ("", "rouge"), (None, "rouge"),
        ],
    )
    def test_python_families(self, couleur, famille):
        assert database.color_family(couleur) == famille
        assert renderer.color_family(couleur) == famille

    def test_capsules_follow_family(self):
        assert renderer._wine_capsule_style("White Wine")[0] == renderer._wine_capsule_style("Blanc")[0]
        assert renderer._wine_capsule_style("Sparkling")[0] == renderer._wine_capsule_style("Crémant")[0]
        assert renderer._wine_capsule_style("White Wine")[0] != renderer._wine_capsule_style("Red Wine")[0]

    def test_js_and_python_agree(self):
        node = shutil.which("node")
        if node is None:
            pytest.skip("node absent")
        m = re.search(r"const colorFamily = .*?\n};", PANEL_JS, re.S).group(0)
        cases = ["Red Wine", "White Wine", "Rosé", "Sparkling", "Dessert Wine", "Fortified Wine", "Crémant", "Blanc", "Rouge", ""]
        out = subprocess.run([node, "-e", m + f"console.log(JSON.stringify({cases!r}.map(colorFamily)))"],
                             capture_output=True, text=True, check=True).stdout
        assert json.loads(out) == [database.color_family(c) for c in cases]

    def test_english_light_wine_uses_light_threshold(self, db):
        """Un « White Wine » de 5 ans (sans apogée) doit être signalé comme un blanc, pas un rouge."""
        db.upsert_wine(fiche("W", "2021", "White Wine"), qty=1)
        db.upsert_wine(fiche("R", "2021", "Red Wine"), qty=1)
        names = {w["nom"] for w in db.get_priority_wines(2026)}
        assert "W" in names and "R" not in names


class TestPromptTruncation:
    def test_all_references_listed_up_to_cap(self):
        inv = [{"nom": f"V{i}", "annee": "2020", "stock": 1} for i in range(250)]
        txt = gemini._format_cave_lines(inv)
        assert "V249" in txt and "non listée" not in txt

    def test_truncation_is_announced(self):
        inv = [{"nom": f"V{i}", "annee": "2020", "stock": 1} for i in range(gemini.MAX_CAVE_LINES + 7)]
        txt = gemini._format_cave_lines(inv)
        assert "7 autre(s) référence(s) non listée(s)" in txt


class TestMediaTmpCleanup:
    def test_stale_label_files_are_purged(self, tmp_path):
        class Cfg:
            media_dirs = {"local": str(tmp_path)}

            @staticmethod
            def path(*a):
                return str(tmp_path.joinpath(*a))

        class H:
            config = Cfg()

        d = tmp_path / "cave_ia_tmp"
        d.mkdir()
        old = d / "label_old.jpg"
        old.write_bytes(b"x")
        import os, time
        os.utime(old, (time.time() - 7200, time.time() - 7200))
        path, media_id = gemini._write_media_image(H(), b"img", ".jpg")
        assert not old.exists() and path.exists()
        assert media_id.startswith("media-source://media_source/local/cave_ia_tmp/label_")
        gemini._remove_tmp(path)
        assert not path.exists()


class TestPanelAiCalls:
    def test_ai_service_is_never_retried_after_failure(self):
        assert "fallback to callService" not in PANEL_JS

    def test_find_entity_prefers_live_entities_of_same_domain(self):
        body = re.search(r"  _findEntity\(.*?\n  }\n", PANEL_JS, re.S).group(0)
        assert "isLive" in body and "startsWith(`${domain}.`)" in body


class TestLayoutHelpers:
    def test_release_orphan_slots(self, db):
        wid = db.upsert_wine(fiche("A"), qty=2)
        db.place_bottle("R1C1,R8C10", wid)
        db.sync_grid_slots(2, 2)
        assert db.get_orphan_slots() == ["R8C10"]
        assert db.release_orphan_slots() == 1
        assert db.get_orphan_slots() == [] and db.get_summary_stats()["total_plan"] == 1

    def test_panel_has_layout_form(self):
        for ident in ("cfg-rows", "cfg-cols", "cfg-shelves-h", "cfg-shelves-v", "btn-layout-apply", "btn-release-orphans"):
            assert f'id="{ident}"' in PANEL_JS
        assert "set_cellar_layout" in PANEL_JS


# --------------------------------------------------------------------------- #
# Agent IA configurable
# --------------------------------------------------------------------------- #
class _FakeStates:
    def __init__(self, mapping):
        self._m = mapping  # entity_id -> state

    def async_entity_ids(self, domain):
        return [k for k in self._m if k.startswith(domain + ".")]

    def get(self, eid):
        return types.SimpleNamespace(state=self._m[eid]) if eid in self._m else None


def _hass(states, configured=""):
    data = {"cave_ia": {"entry1": {"db": object(), "ai_entity": configured}}} if configured is not None else {}
    return types.SimpleNamespace(states=_FakeStates(states), data=data)


class TestAiAgentResolution:
    def test_auto_prefers_google_then_first(self):
        assert gemini.resolve_ai_entity(_hass({"ai_task.openai": "unknown", "ai_task.google_ai_task": "unknown"})) == (
            "ai_task.google_ai_task", "")
        assert gemini.resolve_ai_entity(_hass({"ai_task.b": "unknown", "ai_task.a": "unknown"}))[0] == "ai_task.b"

    def test_configured_agent_is_always_respected(self):
        h = _hass({"ai_task.google_ai_task": "unknown", "ai_task.openai": "unknown"}, configured="ai_task.openai")
        assert gemini.resolve_ai_entity(h) == ("ai_task.openai", "")

    def test_configured_missing_or_unavailable_is_an_error_not_a_silent_fallback(self):
        eid, msg = gemini.resolve_ai_entity(_hass({"ai_task.google_ai_task": "unknown"}, configured="ai_task.gone"))
        assert eid is None and "ai_task.gone" in msg and "introuvable" in msg
        eid, msg = gemini.resolve_ai_entity(_hass({"ai_task.x": "unavailable", "ai_task.y": "unknown"}, configured="ai_task.x"))
        assert eid is None and "indisponible" in msg

    def test_no_agent_available(self):
        eid, msg = gemini.resolve_ai_entity(_hass({}))
        assert eid is None and "ai_task" in msg

    def test_call_uses_configured_agent_and_reports_problem(self):
        class H(types.SimpleNamespace):
            pass

        h = _hass({"ai_task.a": "unknown"}, configured="ai_task.zzz")
        with pytest.raises(gemini.AiTaskError, match="ai_task.zzz"):
            run(gemini._call_ha_ai_task(h, "t", "i"))

    def test_panel_and_services_expose_agent_choice(self):
        for ident in ("cfg-ai-agent", "btn-ai-apply", "btn-ai-reset", "cfg-ai-status"):
            assert f'id="{ident}"' in PANEL_JS
        assert "set_ai_agent" in PANEL_JS and "ai_task." in PANEL_JS


class TestDesign:
    def test_single_accent_colour_for_ui_chrome(self):
        """Plus de bleu codé en dur dans le CSS : l'interface utilise --accent (thèmes clair et sombre)."""
        css = PANEL_JS[PANEL_JS.index("<style>"):PANEL_JS.index("</style>")]
        assert "#0284c7" not in css and "--accent:" in css and "--accent-soft:" in css

    def test_both_themes_define_all_tokens(self):
        css = PANEL_JS[PANEL_JS.index("<style>"):PANEL_JS.index("</style>")]
        light = css[css.index("--bg-page"):css.index("cave-ia-panel.dark-theme")]
        dark = css[css.index("cave-ia-panel.dark-theme"):css.index(".panel-root {\n          background")]
        for token in ("--bg-page", "--hero-bg", "--hero-text", "--bg-tabbar", "--bg-card", "--bg-subcard", "--accent",
                      "--accent-soft", "--accent-ink", "--danger", "--warn", "--night-opacity", "--day-opacity"):
            assert token + ":" in light and token + ":" in dark, token

    def test_header_matches_reference_layout(self):
        for ident in ("header-main-title", "header-subtitle", "header-badge-summary", "header-alert-text",
                      "btn-toggle-theme", "btn-refresh"):
            assert f'id="{ident}"' in PANEL_JS
        assert 'class="tabbar"' in PANEL_JS and "hero-art" in PANEL_JS and "hero-moon" in PANEL_JS


class TestReadme:
    def test_readme_images_exist(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        images = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", readme)
        assert len(images) >= 2
        for rel in images:
            assert (ROOT / rel).is_file(), f"image du README introuvable : {rel}"


class TestHeaderScale:
    def test_title_is_21px_and_header_uses_same_ratio(self):
        css = PANEL_JS[PANEL_JS.index("<style>"):PANEL_JS.index("</style>")]
        title = re.search(r"\.title \{(.*?)\}", css, re.S).group(1)
        assert re.search(r"font-size:\s*21px", title)
        ratio = float(re.search(r"--hs:\s*([0-9.]+)", css).group(1))
        assert abs(ratio - 21 / 26) < 1e-3
        hero = css[css.index(".hero-strip {"):css.index("/* Barre d'onglets")]
        # aucune dimension du bandeau n'est restée en px « brut » (sauf le titre et les marges latérales alignées sur la page)
        raw_px = re.findall(r"(?<![\w(*-])(?:width|height|font-size|min-height):\s*\d+px", hero)
        assert raw_px == ["font-size: 21px"], raw_px
