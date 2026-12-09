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
