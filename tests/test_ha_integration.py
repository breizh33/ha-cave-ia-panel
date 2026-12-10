"""Tests d'intégration avec un vrai Home Assistant (pytest-homeassistant-custom-component).

    pip install pytest-homeassistant-custom-component
    pytest tests/test_ha_integration.py -v

Ignorés automatiquement si Home Assistant n'est pas installé.
"""
from __future__ import annotations

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.config_entries import ConfigEntryState  # noqa: E402
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

DOMAIN = "cave_ia"
CFG = {"nb_lignes": 4, "nb_colonnes": 5, "positions_clayettes": "2", "positions_clayettes_verticales": "3"}


@pytest.fixture(autouse=True)
async def _enable(enable_custom_integrations, tmp_path, hass):
    hass.config.config_dir = str(tmp_path)  # base SQLite isolée par test
    yield


async def _setup(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=CFG, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_setup_registers_services_entities_and_panel(hass):
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    for svc in ("add_wine", "place_bottle", "lookup_wine", "pair_food_wine", "import_csv", "clear_cellar"):
        assert hass.services.has_service(DOMAIN, svc), svc
    assert hass.states.get("sensor.cave_ia_cellar_overview") is not None
    assert hass.states.get("switch.cave_ia_dark_mode") is not None
    assert hass.states.get("text.cave_ia_target_slot") is not None
    assert hass.states.get("number.cave_ia_bottle_quantity") is not None


async def test_add_place_and_sensor_update(hass):
    await _setup(hass)
    await hass.services.async_call(DOMAIN, "add_wine", {"nom": "Margaux", "annee": "2015", "couleur": "Rouge",
                                                         "nombre_bouteilles": 2}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.cave_ia_total_bottles").state == "2"
    wid = hass.data[DOMAIN][next(iter(hass.data[DOMAIN]))]["selected_wine_id"]
    assert wid
    await hass.services.async_call(DOMAIN, "place_bottle", {"slot": "R1C1,R1C2,R1C3", "wine_id": wid}, blocking=True)
    await hass.async_block_till_done()
    st = hass.states.get("sensor.cave_ia_cellar_overview")
    assert st.attributes["total_plan"] == 2  # jamais plus de cases que de bouteilles
    assert st.attributes["non_rangees"] == 0


async def test_invalid_calls_raise_clean_errors(hass):
    await _setup(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "add_wine", {}, blocking=True)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "place_bottle", {"slot": "ZZZ", "wine_id": "x"}, blocking=True)


async def test_ai_unavailable_gives_readable_error_and_resets_flag(hass):
    await _setup(hass)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "lookup_wine", {"nom": "Margaux"}, blocking=True)
    assert "ai_task" in str(err.value)
    await hass.async_block_till_done()
    st = hass.states.get("sensor.cave_ia_wine_lookup")
    assert st.attributes["en_cours"] is False and "ai_task" in st.attributes["erreur"]
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "pair_food_wine", {"plat": "boeuf"}, blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.cave_ia_ai_sommelier").attributes["en_cours"] is False


async def test_ai_lookup_result_is_used_when_adding(hass, monkeypatch):
    """Régression : la fiche IA enrichie ne doit pas être jetée à l'ajout."""
    from custom_components.cave_ia import gemini
    import custom_components.cave_ia as pkg

    async def fake(*a, **k):
        return {"nom": {"valeur": "Pomerol X"}, "annee": {"valeur": "2010"}, "couleur": {"valeur": "Rouge"},
                "apogee": {"valeur": "2020-2030"}, "prix_moyen": {"valeur": "50"}}

    monkeypatch.setattr(pkg, "fetch_wine_from_gemini", fake)
    await _setup(hass)
    await hass.services.async_call(DOMAIN, "lookup_wine", {"nom": "Pomerol"}, blocking=True)
    await hass.services.async_call(DOMAIN, "add_wine", {"nombre_bouteilles": 3, "use_lookup": True, "nom": "pomerol"},
                                   blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.cave_ia_cellar_value").state == "150.0"  # 3 x 50 € : prix IA conservé
    assert gemini  # import ok


async def test_non_admin_cannot_clear_cellar(hass, hass_read_only_user):
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized
    await _setup(hass)
    with pytest.raises(Unauthorized):
        await hass.services.async_call(DOMAIN, "clear_cellar", {}, blocking=True,
                                       context=Context(user_id=hass_read_only_user.id))


async def test_import_csv_rejects_disallowed_path(hass):
    await _setup(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "import_csv", {"file_path": "/etc/passwd"}, blocking=True)


async def test_services_survive_unload_and_reload(hass):
    entry = await _setup(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.services.has_service(DOMAIN, "add_wine")
    with pytest.raises(ServiceValidationError):  # message clair, pas de KeyError
        await hass.services.async_call(DOMAIN, "add_wine", {"nom": "x"}, blocking=True)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def test_websocket_layout_is_authenticated_and_returns_html(hass, hass_ws_client):
    await _setup(hass)
    await hass.services.async_call(DOMAIN, "add_wine", {"nom": "<b>Zz</b>", "annee": "2020"}, blocking=True)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "cave_ia/layout"})
    res = await client.receive_json()
    assert res["success"] and "<b>Zz</b>" not in res["result"]["html"]  # échappé


async def test_config_flow_validation_and_single_instance(hass):
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert r["type"] == "form"
    bad = await hass.config_entries.flow.async_configure(r["flow_id"], {**CFG, "positions_clayettes": "a,b"})
    assert bad["errors"] == {"positions_clayettes": "invalid_shelves"}
    ok = await hass.config_entries.flow.async_configure(r["flow_id"], CFG)
    assert ok["type"] == "create_entry"
    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert again["type"] == "abort"


async def test_options_flow_keeps_dark_mode(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=CFG, options={"dark_mode": True}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {**CFG, "nb_lignes": 6})
    assert r["type"] == "create_entry"
    assert entry.options.get("dark_mode") is True and entry.options["nb_lignes"] == 6


async def test_orphan_entities_are_removed_and_ids_are_canonical(hass):
    """Régression « tout à zéro » : d'anciennes entités orphelines gardaient les identifiants canoniques,
    les nouvelles passaient en `_2` et le panel affichait 0/0."""
    from homeassistant.helpers import entity_registry as er
    reg = er.async_get(hass)
    for suffix, eid in (("sensor_stock_monitor", "stock_status"), ("sensor_total_value", "cellar_value")):
        reg.async_get_or_create("sensor", DOMAIN, f"oldentry_{suffix}", suggested_object_id=f"cave_ia_{eid}")
    assert reg.async_get("sensor.cave_ia_stock_status") is not None
    await _setup(hass)
    st = hass.states.get("sensor.cave_ia_stock_status")
    assert st is not None and st.state != "unavailable" and "total_inv" in st.attributes
    assert hass.states.get("sensor.cave_ia_stock_status_2") is None
    assert reg.async_get("sensor.cave_ia_cellar_value").unique_id.endswith("_sensor_total_value")
    assert not [e for e in reg.entities.values() if e.unique_id.startswith("oldentry_")]


async def test_drifted_entity_ids_are_renamed_on_setup(hass):
    from homeassistant.helpers import entity_registry as er
    reg = er.async_get(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=CFG, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    reg.async_get_or_create("sensor", DOMAIN, f"{entry.entry_id}_sensor_supersensor",
                            suggested_object_id="cave_ia_cellar_overview_2", config_entry=entry)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.cave_ia_cellar_overview") is not None
    assert hass.states.get("sensor.cave_ia_cellar_overview_2") is None


# --------------------------------------------------------------------------- #
# Dimensions de la cave modifiables à chaud (onglet Configuration)
# --------------------------------------------------------------------------- #
async def _layout(hass, **data):
    return await hass.services.async_call(DOMAIN, "set_cellar_layout", data, blocking=True, return_response=True)


async def test_set_cellar_layout_applies_live_without_reload(hass, hass_ws_client):
    entry = await _setup(hass)
    store = hass.data[DOMAIN][entry.entry_id]
    db_before = store["db"]
    res = await _layout(hass, nb_lignes=6, nb_colonnes=4, positions_clayettes="2,4", positions_clayettes_verticales=[2])
    await hass.async_block_till_done()
    assert res == {"nb_lignes": 6, "nb_colonnes": 4, "positions_clayettes": "2,4",
                   "positions_clayettes_verticales": "2", "hors_grille": []}
    assert hass.data[DOMAIN][entry.entry_id]["db"] is db_before  # pas de rechargement
    assert entry.state is ConfigEntryState.LOADED
    assert (entry.options["nb_lignes"], entry.options["nb_colonnes"]) == (6, 4)
    ov = hass.states.get("sensor.cave_ia_cellar_overview")
    assert (ov.attributes["nb_lignes"], ov.attributes["nb_colonnes"]) == (6, 4)
    assert (ov.attributes["shelves_h"], ov.attributes["shelves_v"]) == ("2,4", "2")
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "cave_ia/layout"})
    html = (await client.receive_json())["result"]["html"]
    assert html.count("data-slot=") >= 24


async def test_set_cellar_layout_survives_restart_values(hass):
    """Les valeurs persistent dans les options : un rechargement relit les nouvelles dimensions."""
    entry = await _setup(hass)
    await _layout(hass, nb_lignes=3, nb_colonnes=3, positions_clayettes="", positions_clayettes_verticales="")
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    store = hass.data[DOMAIN][entry.entry_id]
    assert (store["rows"], store["cols"]) == (3, 3)


@pytest.mark.parametrize("data", [
    {"nb_lignes": 4, "positions_clayettes": "4"},          # = dimension
    {"nb_colonnes": 5, "positions_clayettes_verticales": "0"},
    {"positions_clayettes": "a,b"},
    {"nb_lignes": 3, "positions_clayettes": "2"},           # ok -> contrôle de non-régression plus bas
])
async def test_set_cellar_layout_validation(hass, data):
    await _setup(hass)
    if data == {"nb_lignes": 3, "positions_clayettes": "2"}:
        res = await _layout(hass, **data)
        assert res["positions_clayettes"] == "2"
        return
    with pytest.raises(ServiceValidationError):
        await _layout(hass, **data)


async def test_set_cellar_layout_rejects_stale_shelves_when_shrinking(hass):
    await _setup(hass)  # CFG : 4 lignes, clayette « 2 », 5 colonnes, clayette verticale « 3 »
    with pytest.raises(ServiceValidationError):
        await _layout(hass, nb_colonnes=3)  # la clayette verticale existante (3) n'est plus valide


async def test_shrinking_keeps_bottles_and_release_makes_them_unplaced(hass):
    entry = await _setup(hass)
    await hass.services.async_call(DOMAIN, "add_wine", {"nom": "Zz", "annee": "2020", "nombre_bouteilles": 2}, blocking=True)
    wid = hass.data[DOMAIN][entry.entry_id]["selected_wine_id"]
    await hass.services.async_call(DOMAIN, "place_bottle", {"slot": "R4C5,R1C1", "wine_id": wid}, blocking=True)
    res = await _layout(hass, nb_lignes=2, nb_colonnes=2, positions_clayettes="", positions_clayettes_verticales="")
    await hass.async_block_till_done()
    assert res["hors_grille"] == ["R4C5"]
    st = hass.states.get("sensor.cave_ia_stock_status")
    assert st.attributes["total_plan"] == 2 and st.attributes["hors_grille"] == ["R4C5"]  # rien n'est perdu
    out = await hass.services.async_call(DOMAIN, "release_out_of_grid_slots", {}, blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert out == {"liberees": 1}
    st = hass.states.get("sensor.cave_ia_stock_status")
    assert st.attributes["total_plan"] == 1 and st.attributes["non_rangees"] == 1 and st.attributes["hors_grille"] == []


async def test_layout_services_are_admin_only(hass, hass_read_only_user):
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized
    await _setup(hass)
    ctx = Context(user_id=hass_read_only_user.id)
    for svc, data in (("set_cellar_layout", {"nb_lignes": 5}), ("release_out_of_grid_slots", {})):
        with pytest.raises(Unauthorized):
            await hass.services.async_call(DOMAIN, svc, data, blocking=True, context=ctx, return_response=True)


# --------------------------------------------------------------------------- #
# Agent IA configurable
# --------------------------------------------------------------------------- #
@pytest.fixture
def fake_ai(hass):
    """Deux agents ai_task + un service ai_task.generate_data qui enregistre l'agent réellement appelé."""
    from homeassistant.core import SupportsResponse
    calls: list[str] = []

    async def generate(call):
        calls.append(call.data["entity_id"])
        return {"conversation_id": "c", "data": '{"nom": {"valeur": "Pomerol X"}, "annee": {"valeur": "2010"}, '
                                                '"couleur": {"valeur": "Rouge"}}'}

    hass.services.async_register("ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("ai_task.google_ai_task", "unknown", {"friendly_name": "Google AI Task"})
    hass.states.async_set("ai_task.openai_task", "unknown", {"friendly_name": "OpenAI Task"})
    return calls


async def test_ai_requests_use_the_chosen_agent(hass, fake_ai):
    entry = await _setup(hass)
    await hass.services.async_call(DOMAIN, "lookup_wine", {"nom": "Pomerol"}, blocking=True, return_response=True)
    assert fake_ai == ["ai_task.google_ai_task"]  # automatique : Google en priorité
    res = await hass.services.async_call(DOMAIN, "set_ai_agent", {"entity_id": "ai_task.openai_task"},
                                         blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert res == {"entity_id": "ai_task.openai_task", "effectif": "ai_task.openai_task", "probleme": ""}
    await hass.services.async_call(DOMAIN, "lookup_wine", {"nom": "Pomerol"}, blocking=True, return_response=True)
    await hass.services.async_call(DOMAIN, "pair_food_wine", {"plat": "boeuf"}, blocking=True, return_response=True)
    assert fake_ai[1:] == ["ai_task.openai_task", "ai_task.openai_task"]
    assert entry.options["ai_task_entity"] == "ai_task.openai_task"
    ov = hass.states.get("sensor.cave_ia_cellar_overview")
    assert ov.attributes["ai_agent"] == "ai_task.openai_task" and ov.attributes["ai_agent_effective"] == "ai_task.openai_task"
    # retour à l'automatique
    await hass.services.async_call(DOMAIN, "set_ai_agent", {"entity_id": ""}, blocking=True, return_response=True)
    await hass.services.async_call(DOMAIN, "lookup_wine", {"nom": "Pomerol"}, blocking=True, return_response=True)
    assert fake_ai[-1] == "ai_task.google_ai_task"


async def test_chosen_agent_survives_reload_and_is_never_silently_replaced(hass, fake_ai):
    entry = await _setup(hass)
    await hass.services.async_call(DOMAIN, "set_ai_agent", {"entity_id": "ai_task.openai_task"}, blocking=True,
                                   return_response=True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.data[DOMAIN][entry.entry_id]["ai_entity"] == "ai_task.openai_task"
    hass.states.async_remove("ai_task.openai_task")
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "lookup_wine", {"nom": "Pomerol"}, blocking=True, return_response=True)
    assert "ai_task.openai_task" in str(err.value) and "introuvable" in str(err.value)
    assert fake_ai == []  # aucun appel parti vers un autre modèle
    await hass.async_block_till_done()
    assert "introuvable" in hass.states.get("sensor.cave_ia_cellar_overview").attributes["ai_agent_problem"]


async def test_set_ai_agent_validation_and_admin(hass, fake_ai, hass_read_only_user):
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized
    await _setup(hass)
    for bad in ("sensor.cave_ia_stock_status", "ai_task.n_existe_pas"):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, "set_ai_agent", {"entity_id": bad}, blocking=True, return_response=True)
    with pytest.raises(Unauthorized):
        await hass.services.async_call(DOMAIN, "set_ai_agent", {"entity_id": "ai_task.openai_task"}, blocking=True,
                                       return_response=True, context=Context(user_id=hass_read_only_user.id))


async def test_options_flow_can_set_and_clear_ai_agent(hass, fake_ai):
    entry = await _setup(hass)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {**CFG, "ai_task_entity": "ai_task.openai_task"})
    assert r["type"] == "create_entry"
    await hass.async_block_till_done()
    assert hass.data[DOMAIN][entry.entry_id]["ai_entity"] == "ai_task.openai_task"  # appliqué à chaud
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], dict(CFG))  # champ vidé
    await hass.async_block_till_done()
    assert hass.data[DOMAIN][entry.entry_id]["ai_entity"] == "" and entry.options["ai_task_entity"] == ""
