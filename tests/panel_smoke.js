const { JSDOM } = require('jsdom');
const fs = require('fs');
const dom = new JSDOM('<!doctype html><body></body>', { runScripts: 'outside-only', pretendToBeVisual: true, url: 'http://ha.local/' });
const w = dom.window;
const errors = []; w.console.error = (...a) => errors.push(a.join(' '));
w.eval(fs.readFileSync('' + require('path').resolve(__dirname, '..') + '/custom_components/cave_ia/frontend/cave-ia-panel.js', 'utf8'));
w.alert = () => {}; w.__xss = 0;
const XSS = '<img src=x onerror="window.__xss=1">';
const wine = { wine_id: 'abc123', nom: XSS, annee: '2015', couleur: 'Rouge', appellation: '<b>X</b>', nombre_bouteilles: 3,
  nb_non_placees: 3, emplacements: [], label: 'x', prix_moyen: '30', apogee: '2024-2028' };
const st = (state, attributes = {}) => ({ state, attributes, last_updated: String(Math.random()) });
const calls = []; const ws = [];
const hass = {
  states: {
    'sensor.cave_ia_cellar_overview': st('3', { nb_references: 1, total_inv: 3, total_plan: 0, total_valeur: 90, nb_lignes: 3, nb_colonnes: 3, slots_map: {}, shelves_h: '', shelves_v: '', prioritaires: [{ wine_id: 'abc123', nom: XSS, annee: '2015', urgence: XSS, raison: XSS, couleur: 'Rouge', emplacement: 'Non rangée', stock: 3 }] }),
    'sensor.cave_ia_stock_status': st('0/3', { total_inv: 3, total_plan: 0, nb_references: 1 }),
    'sensor.cave_ia_filtered_wines': st('1', { vins: [wine] }),
    'sensor.cave_ia_active_wine': st('abc123', wine),
    'sensor.cave_ia_wine_lookup': st(XSS, { nom: XSS, annee: { valeur: XSS }, en_cours: false, erreur: '' }),
    'sensor.cave_ia_ai_sommelier': st('Prêt', { accord_sommelier: { vin_recommande: XSS, position: XSS, justification: XSS }, conseil_achat: { opportunite: XSS, analyse: XSS, suggestions_achat: [XSS] }, opportunite_achat: { vin_convoite: XSS, verdict: XSS }, erreur: '', en_cours: false }),
    'sensor.cave_ia_layout_revision': st('1'),
    'sensor.cave_ia_cellar_value': st('90'), 'sensor.cave_ia_total_bottles': st('3'),
    'switch.cave_ia_dark_mode': st('off'), 'text.cave_ia_target_slot': st('R1C1'),
  },
  callService: async (d, s, data) => { calls.push([d, s, data]); },
  callWS: async (m) => { ws.push(m); return { html: '<html><body>plan</body></html>' }; },
};
const el = w.document.createElement('cave-ia-panel');
w.document.body.appendChild(el);
el.panel = {}; el.hass = hass;
(async () => {
  await new Promise((r) => setTimeout(r, 400));
  const out = [];
  const ok = (c, m) => out.push((c ? 'PASS ' : 'FAIL ') + m);
  ok(w.__xss === 0, 'aucun script injecté exécuté (XSS)');
  ok(!el.querySelector('img[src="x"]'), "aucun <img> injecté dans le DOM");
  ok(el.innerHTML.includes('&lt;img src=x'), 'payload affiché échappé');
  ok(ws.length === 1 && ws[0].type === 'cave_ia/layout', 'plan demandé via websocket authentifié');
  const iframe = el.querySelector('#cave-iframe');
  ok(iframe && iframe.getAttribute('sandbox') === 'allow-scripts' && /plan/.test(iframe.srcdoc), 'iframe sandboxé + srcdoc');
  ok(!iframe.getAttribute('src'), 'plus de src /local public');
  // pickWine
  el._dropdownOpen = true; el._localSearchQuery = 'x';
  el._pickWine('abc123');
  ok(calls.some((c) => c[1] === 'load_wine_card'), '_pickWine défini et appelle load_wine_card');
  // switches / ids
  el.querySelector('#btn-toggle-theme').click();
  ok(calls.some((c) => c[0] === 'switch' && c[2].entity_id === 'switch.cave_ia_dark_mode'), 'bouton thème cible switch.cave_ia_dark_mode');
  // pas de re-rendu si rien ne change
  const before = JSON.stringify(ws.length); el.hass = { ...hass }; await new Promise((r) => setTimeout(r, 300));
  ok(JSON.stringify(ws.length) === before, 'pas de re-rendu quand les entités cave sont inchangées');
  // listeners nettoyés
  let removed = 0; const orig = w.removeEventListener.bind(w); w.removeEventListener = (...a) => { removed++; return orig(...a); };
  el.remove(); ok(removed >= 1, 'listeners window retirés à la déconnexion');
  // message d'une source étrangère ignoré
  const n = calls.length; el._handleGridMessage({ source: {}, data: { source: 'cave-ia-grid', type: 'occupied-click', wine_id: 'x', slot: 'R1C1' } });
  ok(calls.length === n, 'message postMessage de source étrangère ignoré');
  // erreur de service -> toast, pas de promesse rejetée
  el._hass.callService = async () => { throw new Error('boom'); };
  const r = await el._call('cave_ia', 'x', {}); ok(r === false && /boom/.test(el._toastEl.textContent), 'erreur de service affichée (toast)');
  ok(errors.filter((e) => !/boom|Not implemented/.test(e)).length === 0, 'aucune erreur console inattendue ' + JSON.stringify(errors.slice(0, 3)));
  // un échec du service IA ne doit pas relancer l'appel (double coût / double exécution)
  const callsBefore = calls.length; let wsCalls = 0;
  el._hass.callWS = async (m) => { if (m.type === 'call_service') { wsCalls++; throw new Error('ia down'); } return {}; };
  el._hass.callService = async (...a) => { calls.push(a); };
  let threw = false; try { await el._callAiService('pair_food_wine', { plat: 'x' }); } catch (e) { threw = /ia down/.test(e.message); }
  ok(threw && wsCalls === 1 && calls.length === callsBefore, "échec du service IA : une seule exécution, erreur remontée");
  // --- entités orphelines « unavailable » + vraies entités en `_2` : les KPI doivent rester corrects
  const el2 = w.document.createElement('cave-ia-panel'); w.document.body.appendChild(el2); el2.panel = {};
  const dead = { state: 'unavailable', attributes: {}, last_updated: 'x' };
  const live = (state, attributes) => ({ state, attributes, last_updated: String(Math.random()) });
  el2.hass = { states: {
    'sensor.cave_ia_stock_status': dead, 'sensor.cave_ia_cellar_value': dead, 'sensor.cave_ia_cellar_overview': dead,
    'sensor.cave_ia_stock_status_2': live('2/7', { total_inv: 7, total_plan: 2, nb_references: 5, non_rangees: 5 }),
    'sensor.cave_ia_cellar_value_2': live('123.5', {}),
    'sensor.cave_ia_cellar_overview_2': live('7', { nb_references: 5, total_inv: 7, total_plan: 2, total_valeur: 123.5, slots_map: {}, nb_lignes: 3, nb_colonnes: 3,
      prioritaires: [{ wine_id: 'a', nom: 'Prio Wine', annee: '2010', urgence: 'À boire maintenant', raison: 'r', couleur: 'Rouge', emplacement: 'R1C1', stock: 1 }] }),
    'sensor.cave_ia_filtered_wines_2': live('0', { vins: [] }),
  }, callService: async () => {}, callWS: async () => ({ html: '<html></html>' }) };
  await new Promise((r) => setTimeout(r, 300));
  ok(/7 bouteilles/.test(el2.querySelector('#header-subtitle').textContent), 'KPI corrects malgré des entités orphelines (7 bouteilles)');
  ok(/5 références/.test(el2.querySelector('#header-subtitle').textContent), 'références = 5');
  ok(/123\.5/.test(el2.querySelector('#panel-kpis').textContent), 'valeur estimée affichée (123.5 €)');
  ok(/Prio Wine/.test(el2.textContent), 'vins à boire en priorité affichés');
  // --- Onglet Configuration : dimensions de la cave
  const el3 = w.document.createElement('cave-ia-panel'); w.document.body.appendChild(el3); el3.panel = {};
  const wsLog = []; let confirmMsg = null; w.confirm = (m) => { confirmMsg = m; return true; };
  const hass3 = { user: { is_admin: true }, states: {
    'sensor.cave_ia_cellar_overview': live('3', { nb_references: 1, total_inv: 3, total_plan: 1, total_valeur: 0, slots_map: {}, nb_lignes: 8, nb_colonnes: 10,
      shelves_h: '3,6', shelves_v: '2,5,8', hors_grille: ['R9C1', 'R9C2'], prioritaires: [] }),
    'sensor.cave_ia_stock_status': live('1/3', { total_inv: 3, total_plan: 1, nb_references: 1, non_rangees: 2 }),
  }, callService: async () => {}, callWS: async (m) => { wsLog.push(m);
    return m.type === 'call_service' ? { response: { nb_lignes: 6, nb_colonnes: 10, hors_grille: [] } } : { html: '<html></html>' }; } };
  el3.hass = hass3; await new Promise((r) => setTimeout(r, 250));
  const val = (id) => el3.querySelector(id).value;
  ok(val('#cfg-rows') === '8' && val('#cfg-cols') === '10' && val('#cfg-shelves-h') === '3,6' && val('#cfg-shelves-v') === '2,5,8', 'formulaire dimensions pré-rempli depuis la cave');
  ok(/80 emplacements/.test(el3.querySelector('#cfg-layout-summary').textContent) && /12 compartiments/.test(el3.querySelector('#cfg-layout-summary').textContent), 'résumé : 80 emplacements, 12 compartiments');
  ok(el3.querySelector('#cfg-orphans').style.display === 'block' && /2 case/.test(el3.querySelector('#cfg-orphans-text').textContent), 'alerte bouteilles hors grille affichée');
  const setv = (id, v) => { const i = el3.querySelector(id); i.value = v; i.dispatchEvent(new w.Event('input', { bubbles: true })); };
  setv('#cfg-shelves-h', '3,9');
  ok(/invalide/.test(el3.querySelector('#cfg-layout-error').textContent) && el3.querySelector('#btn-layout-apply').disabled, 'clayette hors plage refusée + bouton désactivé');
  setv('#cfg-rows', '6'); setv('#cfg-shelves-h', '3');
  ok(el3.querySelector('#cfg-layout-error').textContent === '' && !el3.querySelector('#btn-layout-apply').disabled, 'saisie valide acceptée');
  el3.querySelector('#btn-layout-apply').click(); await new Promise((r) => setTimeout(r, 100));
  const sent = wsLog.find((m) => m.type === 'call_service' && m.service === 'set_cellar_layout');
  ok(sent && sent.service_data.nb_lignes === 6 && sent.service_data.positions_clayettes === '3' && sent.service_data.positions_clayettes_verticales === '2,5,8' && sent.return_response === true, 'service set_cellar_layout appelé avec les bonnes valeurs');
  ok(/Réduire la grille/.test(confirmMsg || ''), 'confirmation demandée quand la grille diminue');
  hass3.user.is_admin = false; setv('#cfg-rows', '7');
  ok(el3.querySelector('#btn-layout-apply').disabled && /administrateurs/.test(el3.querySelector('#cfg-layout-error').textContent), 'non-admin : bouton désactivé');
  // --- Onglet Configuration : agent IA
  const el4 = w.document.createElement('cave-ia-panel'); w.document.body.appendChild(el4); el4.panel = {};
  const ws4 = [];
  const hass4 = { user: { is_admin: true }, states: {
    'sensor.cave_ia_cellar_overview': live('3', { nb_references: 1, total_inv: 3, total_plan: 1, total_valeur: 0, slots_map: {}, nb_lignes: 4, nb_colonnes: 4,
      shelves_h: '', shelves_v: '', hors_grille: [], prioritaires: [], ai_agent: 'ai_task.openai_task', ai_agent_effective: 'ai_task.openai_task', ai_agent_problem: '' }),
    'sensor.cave_ia_stock_status': live('1/3', { total_inv: 3, total_plan: 1, nb_references: 1, non_rangees: 2 }),
    'ai_task.google_ai_task': live('unknown', { friendly_name: 'Google AI Task' }),
    'ai_task.openai_task': live('unknown', { friendly_name: '<b>OpenAI</b> Task' }),
    'ai_task.dead_one': live('unavailable', {}),
  }, callService: async () => {}, callWS: async (m) => { ws4.push(m);
    return m.type === 'call_service' ? { response: { entity_id: m.service_data.entity_id, effectif: m.service_data.entity_id, probleme: '' } } : { html: '<html></html>' }; } };
  el4.hass = hass4; await new Promise((r) => setTimeout(r, 250));
  const sel = el4.querySelector('#cfg-ai-agent');
  const optVals = Array.from(sel.options).map((o) => o.value);
  ok(JSON.stringify(optVals) === JSON.stringify(['', 'ai_task.dead_one', 'ai_task.google_ai_task', 'ai_task.openai_task']), "liste des agents : automatique + 3 entités ai_task");
  ok(sel.value === 'ai_task.openai_task', 'agent configuré présélectionné');
  ok(!el4.querySelector('#cfg-ai-card b'), 'noms d\'agents échappés (pas de HTML injecté)');
  ok(/indisponible/.test(Array.from(sel.options).find((o) => o.value === 'ai_task.dead_one').textContent), 'agent indisponible signalé');
  ok(/openai_task/.test(el4.querySelector('#cfg-ai-status').textContent), "statut : agent actuellement utilisé");
  sel.value = 'ai_task.google_ai_task'; sel.dispatchEvent(new w.Event('change', { bubbles: true }));
  el4.querySelector('#btn-ai-apply').click(); await new Promise((r) => setTimeout(r, 100));
  const sentAi = ws4.find((m) => m.type === 'call_service' && m.service === 'set_ai_agent');
  ok(sentAi && sentAi.service_data.entity_id === 'ai_task.google_ai_task' && sentAi.return_response === true, 'service set_ai_agent appelé avec l\'agent choisi');
  // problème signalé par le serveur
  hass4.states['sensor.cave_ia_cellar_overview'] = live('3', { ...hass4.states['sensor.cave_ia_cellar_overview'].attributes, ai_agent_problem: 'agent introuvable', ai_agent_effective: '' });
  el4._aiDirty = false; el4.hass = { ...hass4 }; await new Promise((r) => setTimeout(r, 250));
  ok(/agent introuvable/.test(el4.querySelector('#cfg-ai-status').textContent), 'problème d\'agent affiché');
  // aucun agent
  const el5 = w.document.createElement('cave-ia-panel'); w.document.body.appendChild(el5); el5.panel = {};
  el5.hass = { user: { is_admin: true }, states: { 'sensor.cave_ia_cellar_overview': live('0', { nb_references: 0, total_inv: 0, total_plan: 0, total_valeur: 0, slots_map: {}, nb_lignes: 2, nb_colonnes: 2, prioritaires: [] }),
    'sensor.cave_ia_stock_status': live('0/0', { total_inv: 0, total_plan: 0, nb_references: 0 }) }, callService: async () => {}, callWS: async () => ({ html: '' }) };
  await new Promise((r) => setTimeout(r, 200));
  ok(/Aucun agent IA détecté/.test(el5.querySelector('#cfg-ai-status').textContent), 'message clair quand aucun agent IA n\'existe');
  // --- Bandeau supérieur aligné sur la maquette
  ok(/Cave à Vin IA/.test(el2.querySelector('#header-main-title').textContent), 'titre statique « Cave à Vin IA »');
  ok(el2.querySelector('#header-badge-summary').classList.contains('alert-pill') && /À boire en priorité : 1/.test(el2.querySelector('#header-alert-text').textContent)
     && !el2.querySelector('#header-badge-summary').classList.contains('ok'), 'pastille « À boire en priorité : 1 » (point rouge)');
  ok(!!el2.querySelector('.hero-art svg') && !!el2.querySelector('.hero-moon') && !!el2.querySelector('.tabbar .tabs'), 'bandeau : scène, lune, barre d\'onglets');
  const calm = w.document.createElement('cave-ia-panel'); w.document.body.appendChild(calm); calm.panel = {};
  calm.hass = { states: { 'sensor.cave_ia_cellar_overview': live('2', { nb_references: 1, total_inv: 2, total_plan: 2, total_valeur: 0, slots_map: {}, nb_lignes: 2, nb_colonnes: 2, prioritaires: [] }),
    'sensor.cave_ia_stock_status': live('2/2', { total_inv: 2, total_plan: 2, nb_references: 1 }) }, callService: async () => {}, callWS: async () => ({ html: '' }) };
  await new Promise((r) => setTimeout(r, 200));
  ok(calm.querySelector('#header-badge-summary').classList.contains('ok') && /Rien d'urgent/.test(calm.querySelector('#header-alert-text').textContent), 'pastille verte « Rien d\'urgent »');
  const refreshCalls = []; calm._hass.callService = async (...a) => { refreshCalls.push(a); };
  calm.querySelector('#btn-refresh').click(); await new Promise((r) => setTimeout(r, 80));
  ok(refreshCalls.some((c) => c[1] === 'render_layout_html') && calm.querySelector('#btn-refresh').classList.contains('spin'), 'bouton d\'actualisation : service appelé + animation');
  console.log(out.join('\n'));
  process.exit(out.some((l) => l.startsWith('FAIL')) ? 1 : 0);
})();
