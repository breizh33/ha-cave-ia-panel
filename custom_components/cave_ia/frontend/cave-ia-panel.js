/* Cave à Vin IA — panel (v0.8.21)
 * Toutes les valeurs dynamiques injectées dans le DOM passent par html`...` (échappement automatique).
 */
class RawHtml {
  constructor(v) { this.v = String(v); }
  toString() { return this.v; }
}
const escHtml = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
));
const raw = (v) => new RawHtml(v);
function html(strings, ...vals) {
  const part = (v) => {
    if (v instanceof RawHtml) return v.v;
    if (Array.isArray(v)) return v.map(part).join('');
    return escHtml(v);
  };
  let out = '';
  strings.forEach((str, i) => { out += str + (i < vals.length ? part(vals[i]) : ''); });
  return new RawHtml(out);
}
const colorFamily = (c) => {
  const t = String(c || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  if (/efferv|champ|cremant|sparkling|prosecco|\bcava\b|\bbrut\b|petillant|bulles/.test(t)) return 'bulles';
  if (/dessert|liquoreux|moelleux|sweet|\bdoux\b|late harvest/.test(t)) return 'liquoreux';
  if (/fortified|fortifie|\bporto\b|\bport\b|banyuls|\bmuscat\b|\bvdn\b/.test(t)) return 'fortifie';
  if (/\bblanc|\bwhite\b/.test(t)) return 'blanc';
  if (/\bros[e]?\b|\brose\b/.test(t)) return 'rose';
  return 'rouge';
};
const CAVE_ENTITY_IDS = [
  'sensor.cave_ia_cellar_overview', 'sensor.cave_ia_stock_status', 'sensor.cave_ia_wine_lookup',
  'sensor.cave_ia_ai_sommelier', 'sensor.cave_ia_filtered_wines', 'sensor.cave_ia_active_wine',
  'sensor.cave_ia_total_bottles', 'sensor.cave_ia_cellar_value', 'sensor.cave_ia_layout_revision',
  'switch.cave_ia_dark_mode', 'switch.cave_ia_show_add', 'switch.cave_ia_show_management',
  'switch.cave_ia_show_legend', 'text.cave_ia_target_slot', 'text.cave_ia_selected_wine_id',
  'text.cave_ia_catalog_filter', 'number.cave_ia_bottle_quantity',
];

class CaveIaPanel extends HTMLElement {
  constructor() {
    super();
    let savedTab = 'cave';
    try {
      savedTab = sessionStorage.getItem('cave_ia_active_tab') || 'cave';
    } catch (_e) {}
    this._activeTab = savedTab;
    this._dropdownOpen = false;
    this._built = false;
    this._selectedSlotsForPlace = [];
    this._activeOccupiedSlot = '';
    this._modalSlotSelection = new Set();
    this._darkMode = false;
    this._darkOverrideValue = false;
    this._darkOverrideUntil = 0;
    this._htmlCache = {};
    this._signature = '';
    this._layoutVer = null;
    this._layoutPending = false;
    this._onMessage = (ev) => this._handleGridMessage(ev);
    this._onDocClick = (e) => {
      if (!this.contains(e.target)) {
        this._dropdownOpen = false;
        const dd = this.querySelector('#cat-dropdown');
        if (dd) dd.style.display = 'none';
      }
    };
  }

  connectedCallback() {
    if (this._built && !this._listening) this._addGlobalListeners();
  }

  disconnectedCallback() {
    this._stopLiveCamera();
    this._removeGlobalListeners();
    clearTimeout(this._searchTimer);
    clearTimeout(this._layoutTimer);
    clearTimeout(this._toastTimer);
  }

  _stopLiveCamera() {
    if (this._cameraStream) {
      try {
        this._cameraStream.getTracks().forEach((t) => t.stop());
      } catch (_e) {}
      this._cameraStream = null;
    }
    const wrap = this.querySelector('#gem-live-camera-wrap');
    const video = this.querySelector('#gem-live-video');
    if (video) {
      try { video.pause(); } catch (_e) {}
      video.srcObject = null;
    }
    if (wrap) wrap.style.display = 'none';
  }

  _addGlobalListeners() {
    window.addEventListener('message', this._onMessage);
    document.addEventListener('click', this._onDocClick);
    this._listening = true;
  }

  _removeGlobalListeners() {
    window.removeEventListener('message', this._onMessage);
    document.removeEventListener('click', this._onDocClick);
    this._listening = false;
  }

  set panel(panel) {
    this._panel = panel;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._built) {
      this._build();
      this._built = true;
    }
    // HA réassigne `hass` à chaque changement d'état de N'IMPORTE QUELLE entité :
    // on inclut état, horodatage et attributs clés pour ne rien rater.
    const states = (hass && hass.states) || {};
    const ids = this._getTrackedEntityIds(states);
    const sig = ids.map((id) => {
      const e = states[id];
      if (!e) return `${id}:-`;
      const a = e.attributes || {};
      const attrSig = [
        a.total_inv ?? '',
        a.total_plan ?? '',
        a.nb_references ?? '',
        a.total_valeur ?? '',
        Array.isArray(a.vins) ? a.vins.length : '',
        Array.isArray(a.prioritaires) ? a.prioritaires.length : '',
        a.en_cours ?? '',
        a.erreur ?? '',
        typeof a.nom === 'object' && a.nom ? (a.nom.valeur ?? '') : (a.nom ?? ''),
        a.accord_sommelier ? JSON.stringify(a.accord_sommelier) : '',
        a.conseil_achat ? JSON.stringify(a.conseil_achat) : '',
        a.opportunite_achat ? JSON.stringify(a.opportunite_achat) : '',
      ].join(',');
      return `${id}:${e.last_updated}|${e.state}|${attrSig}`;
    }).join(';');
    if (sig === this._signature) return;
    this._signature = sig;
    this._syncStates();
  }

  _getTrackedEntityIds(states) {
    const dynamicIds = Object.keys(states || {}).filter((k) => k.includes('cave_ia') || k.startsWith('ai_task.'));
    return Array.from(new Set([...CAVE_ENTITY_IDS, ...dynamicIds]));
  }

  _setHtml(key, el, content) {
    if (!el) return;
    const str = String(content);
    if (this._htmlCache[key] === str) return;
    this._htmlCache[key] = str;
    el.innerHTML = str;
  }

  _toast(msg, isError = false) {
    if (!this._toastEl) {
      this._toastEl = document.createElement('div');
      this._toastEl.style.cssText = 'position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:9999;'
        + 'padding:10px 16px;border-radius:10px;font-size:13px;color:#fff;max-width:80vw;box-shadow:0 4px 16px rgba(0,0,0,.3);display:none;';
      this.appendChild(this._toastEl);
    }
    this._toastEl.textContent = msg;
    this._toastEl.style.background = isError ? '#dc2626' : '#16a34a';
    this._toastEl.style.display = 'block';
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => { this._toastEl.style.display = 'none'; }, isError ? 6000 : 2500);
  }

  async _call(domain, service, data, okMsg = null) {
    try {
      const res = await this._hass.callService(domain, service, data);
      if (okMsg) this._toast(okMsg);
      return res === undefined ? true : res;
    } catch (err) {
      console.error('cave-ia', domain, service, err);
      this._toast(`❌ ${(err && err.message) || err}`, true);
      return false;
    }
  }

  async _callAiService(service, data) {
    // Une seule exécution : un échec du service (erreur IA…) ne doit JAMAIS relancer l'appel.
    let res = null;
    if (this._hass && typeof this._hass.callWS === 'function') {
      res = await this._hass.callWS({
        type: 'call_service',
        domain: 'cave_ia',
        service,
        service_data: data,
        return_response: true,
      });
    } else {
      res = await this._hass.callService('cave_ia', service, data, undefined, true, true);
    }
    if (res && typeof res === 'object') {
      if (res.response && typeof res.response === 'object') return res.response;
      if (res.result && typeof res.result === 'object') {
        if (res.result.response && typeof res.result.response === 'object') return res.result.response;
        return res.result;
      }
      return res;
    }
    return {};
  }

  _selectWineLocally(wid) {
    if (!wid) return;
    this._pendingActiveWineId = String(wid);
    this._populateStorageSelect(
      (this._localSearchQuery && this._localSearchQuery.trim())
        ? this._getFilteredWines(this._localSearchQuery.trim())
        : this._getAllKnownWines(),
      this._pendingActiveWineId
    );
    const activeAttrs = this._resolveActiveWineAttrs(this._pendingActiveWineId);
    const ficheHtml = this._renderFicheHtml(this._pendingActiveWineId, activeAttrs);
    this._setHtml('fiche-cave', this.querySelector('#fiche-detail-cave'), ficheHtml);
    this._setHtml('fiche-gestion', this.querySelector('#fiche-detail-gestion'), ficheHtml);
    this._call('cave_ia', 'load_wine_card', { wine_id: wid });
  }

  _pickWine(wid) {
    if (!wid) return;
    this._dropdownOpen = false;
    const dd = this.querySelector('#cat-dropdown');
    if (dd) dd.style.display = 'none';
    const w = this._getAllKnownWines().find((x) => x.wine_id === wid);
    const input = this.querySelector('#cat-search-input');
    if (input && w) {
      input.value = `${w.nom || ''} ${w.annee || ''}`.trim();
      this._localSearchQuery = input.value;
    }
    this._selectWineLocally(wid);
  }

  _handleGridMessage(ev) {
    const iframe = this.querySelector('#cave-iframe');
    if (!iframe || ev.source !== iframe.contentWindow) return;
    const msg = ev.data;
    if (!msg || msg.source !== 'cave-ia-grid') return;
    if (msg.type === 'occupied-click') {
      this._activeOccupiedSlot = msg.slot;
      this._call('cave_ia', 'load_wine_card', { wine_id: msg.wine_id });
      this._showOccupiedBanner(msg.slot, msg.wine_id);
    } else if (msg.type === 'empty-click') {
      this._hideOccupiedBanner();
      this._selectedSlotsForPlace = msg.slots || [msg.slot];
      this._openPlaceUnplacedModal();
    }
  }

  _findEntity(entityId, requiredAttr = null) {
    // Priorité aux entités VIVANTES (≠ unavailable) : d'anciennes entités orphelines peuvent garder
    // l'identifiant canonique et masquer la vraie (renommée en `_2`).
    const states = this._hass && this._hass.states ? this._hass.states : null;
    if (!states) return null;
    const isLive = (e) => !!e && e.state !== 'unavailable';
    const hasAttr = (e) => !requiredAttr || !!(e && e.attributes && e.attributes[requiredAttr] !== undefined);
    const ok = (e) => isLive(e) && hasAttr(e);

    const exact = states[entityId];
    if (ok(exact)) return exact;

    const domain = entityId.split('.')[0];
    const suffix = entityId.replace(/^[^.]+\.cave_ia_/, '');
    const family = Object.entries(states).filter(([k]) => k.startsWith(`${domain}.`) && k.includes('cave_ia'));
    const re = new RegExp(`(^|_)${suffix}(_\\d+)?$`);
    const named = family.find(([k, e]) => re.test(k.slice(domain.length + 1)) && ok(e));
    if (named) return named[1];
    if (requiredAttr) {
      const byAttr = family.find(([, e]) => ok(e));
      if (byAttr) return byAttr[1];
    }
    if (exact) return exact;
    const any = family.find(([k]) => re.test(k.slice(domain.length + 1)));
    return any ? any[1] : null;
  }

  _parseSplits(raw, maxVal) {
    if (!raw) return [];
    const items = Array.isArray(raw) ? raw : String(raw).replace(/;/g, ',').split(',');
    const splits = new Set();
    for (const it of items) {
      const val = parseInt(String(it).trim(), 10);
      if (!Number.isNaN(val) && val >= 1 && val < maxVal) splits.add(val);
    }
    return Array.from(splits).sort((a, b) => a - b);
  }

  _buildRanges(total, splits) {
    const ranges = [];
    let start = 1;
    for (const s of splits) {
      if (start <= s && s <= total) {
        ranges.push([start, s]);
        start = s + 1;
      }
    }
    if (start <= total) ranges.push([start, total]);
    return ranges;
  }

  _wineDotColor(couleur) {
    return {
      blanc: '#eab308', liquoreux: '#d97706', rose: '#ec4899',
      bulles: '#0284c7', fortifie: '#7c2d12', rouge: '#991b1b',
    }[colorFamily(couleur)];
  }

  _build() {
    this.innerHTML = `
      <style>
        cave-ia-panel,
        cave-ia-panel .panel-root,
        :host,
        .panel-root {
          /* Thème clair (journée) */
          --bg-page: #eef2f6;
          --hero-bg: linear-gradient(180deg, #b9d8f3 0%, #d9eaf8 62%, #e8f1fa 100%);
          --hero-text: #10213d;
          --hero-muted: #4a5d7c;
          --night-opacity: 0;
          --day-opacity: 1;
          --cloud: rgba(255, 255, 255, 0.9);
          --bg-tabbar: #ffffff;
          --tab-hover: rgba(15, 23, 42, 0.05);
          --bg-card: #ffffff;
          --bg-subcard: #f3f6f9;
          --bg-input: #f8fafc;
          --border-color: #dce3ea;
          --border-strong: #c7d0db;
          --text-main: #121a2b;
          --text-muted: #647084;
          --text-label: #46506a;
          --shadow-card: 0 2px 8px rgba(15, 23, 42, 0.05);
          --pill-bg: #eaeff4;
          --pill-text: #46506a;
          --banner-bg: #fdecee;
          --banner-border: #f3c4c9;
          --accent: #0e9f84;
          --accent-strong: #0b7d68;
          --accent-soft: rgba(14, 159, 132, 0.13);
          --accent-ink: #ffffff;
          --danger: #d64550;
          --warn: #c98512;

          display: block;
          min-height: 100vh;
          background: var(--bg-page);
          color: var(--text-main);
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
          transition: background 0.2s ease, color 0.2s ease;
        }
        cave-ia-panel.dark-theme,
        cave-ia-panel[data-theme="dark"],
        cave-ia-panel .panel-root.dark,
        :host(.dark-theme),
        :host([data-theme="dark"]),
        .panel-root.dark {
          /* Thème sombre (nuit) : palette de la maquette */
          --bg-page: #13161b;
          --hero-bg: linear-gradient(180deg, #22345a 0%, #16233f 58%, #101a30 100%);
          --hero-text: #ffffff;
          --hero-muted: #b6c1d6;
          --night-opacity: 1;
          --day-opacity: 0;
          --cloud: rgba(118, 138, 184, 0.34);
          --bg-tabbar: #2a2d33;
          --tab-hover: rgba(255, 255, 255, 0.06);
          --bg-card: #25282e;
          --bg-subcard: #2e3137;
          --bg-input: #22252a;
          --border-color: #363a41;
          --border-strong: #474c55;
          --text-main: #eef1f5;
          --text-muted: #a6adb8;
          --text-label: #c8cdd6;
          --shadow-card: 0 6px 18px rgba(0, 0, 0, 0.35);
          --pill-bg: #353940;
          --pill-text: #c8cdd6;
          --banner-bg: #4a3034;
          --banner-border: #5d3b40;
          --accent: #5fd6b5;
          --accent-strong: #46c0a0;
          --accent-soft: rgba(95, 214, 181, 0.16);
          --accent-ink: #0c241d;
          --danger: #f0777f;
          --warn: #f2b45c;
        }

        .panel-root {
          background: var(--bg-page);
          color: var(--text-main);
          min-height: 100vh;
        }

        /* ===== Bandeau supérieur « nuit étoilée » (aligné sur la maquette) ===== */
        .hero-strip {
          /* Échelle du bandeau : titre 21 px sur 26 px d'origine → ratio 21/26 appliqué à tous ses éléments */
          --hs: 0.8077;
          position: relative;
          background: var(--hero-bg);
          overflow: hidden;
        }
        .hero-sky { position: absolute; inset: 0; pointer-events: none; }
        .hero-stars {
          position: absolute;
          inset: 0;
          opacity: var(--night-opacity);
          background-image:
            radial-gradient(1.6px 1.6px at 5% 28%, #fff 50%, transparent 52%),
            radial-gradient(1.2px 1.2px at 14% 70%, #fff 50%, transparent 52%),
            radial-gradient(1.8px 1.8px at 23% 18%, #fff 50%, transparent 52%),
            radial-gradient(1.2px 1.2px at 31% 58%, #fff 50%, transparent 52%),
            radial-gradient(1.6px 1.6px at 41% 24%, #fff 50%, transparent 52%),
            radial-gradient(1.2px 1.2px at 49% 76%, #fff 50%, transparent 52%),
            radial-gradient(1.8px 1.8px at 58% 14%, #fff 50%, transparent 52%),
            radial-gradient(1.2px 1.2px at 66% 62%, #fff 50%, transparent 52%),
            radial-gradient(1.6px 1.6px at 74% 30%, #fff 50%, transparent 52%),
            radial-gradient(1.2px 1.2px at 83% 80%, #fff 50%, transparent 52%),
            radial-gradient(1.8px 1.8px at 91% 20%, #fff 50%, transparent 52%),
            radial-gradient(1.2px 1.2px at 97% 56%, #fff 50%, transparent 52%);
        }
        .hero-cloud {
          position: absolute;
          width: calc(130px * var(--hs));
          height: calc(26px * var(--hs));
          border-radius: 50%;
          background: var(--cloud);
          filter: blur(calc(5px * var(--hs)));
        }
        .hero-moon, .hero-sun { position: absolute; left: 36%; top: calc(14px * var(--hs)); width: calc(42px * var(--hs)); height: calc(42px * var(--hs)); }
        .hero-moon { opacity: var(--night-opacity); }
        .hero-sun { opacity: var(--day-opacity); }
        .hero-inner {
          position: relative;
          max-width: 1420px;
          margin: 0 auto;
          padding: calc(22px * var(--hs)) 22px calc(16px * var(--hs)) 22px;
          box-sizing: border-box;
        }
        .top-header {
          display: flex;
          flex-wrap: wrap;
          justify-content: space-between;
          align-items: center;
          gap: calc(16px * var(--hs));
          min-height: calc(84px * var(--hs));
        }
        .header-left {
          display: flex;
          flex-wrap: wrap;
          align-items: center;
          gap: calc(16px * var(--hs));
          z-index: 2;
        }
        .header-badge-icon {
          width: calc(58px * var(--hs));
          height: calc(58px * var(--hs));
          border-radius: 50%;
          background: #ffffff;
          color: #17233f;
          display: flex;
          align-items: center;
          justify-content: center;
          flex-shrink: 0;
          box-shadow: 0 2px 10px rgba(0, 0, 0, 0.3);
        }
        .header-badge-icon svg { width: calc(30px * var(--hs)); height: calc(30px * var(--hs)); }
        .title {
          font-size: 21px;
          font-weight: 800;
          letter-spacing: -0.01em;
          color: var(--hero-text);
          margin: 0;
          line-height: 1.1;
        }
        .sub-meta {
          font-size: calc(14px * var(--hs));
          color: var(--hero-muted);
          margin-top: calc(4px * var(--hs));
        }
        .alert-pill {
          display: inline-flex;
          align-items: center;
          gap: calc(8px * var(--hs));
          padding: calc(7px * var(--hs)) calc(16px * var(--hs));
          border-radius: 999px;
          background: #ffffff;
          color: #1d2330;
          font-size: calc(14px * var(--hs));
          font-weight: 700;
          box-shadow: 0 2px 8px rgba(0, 0, 0, 0.25);
        }
        .alert-dot { width: calc(11px * var(--hs)); height: calc(11px * var(--hs)); border-radius: 50%; background: #e5484d; }
        .alert-pill.ok .alert-dot { background: #2fbf8f; }
        .header-right {
          display: flex;
          align-items: center;
          gap: calc(14px * var(--hs));
          margin-left: auto;
          z-index: 2;
        }
        .hero-art { align-self: flex-end; margin-bottom: calc(-4px * var(--hs)); }
        .hero-art svg { display: block; width: calc(540px * var(--hs)); max-width: 40vw; height: auto; }
        @media (max-width: 1100px) { .hero-art { display: none; } }
        .round-btn {
          width: calc(50px * var(--hs));
          height: calc(50px * var(--hs));
          border-radius: 50%;
          border: none;
          background: #ffffff;
          color: #17233f;
          font-size: calc(20px * var(--hs));
          cursor: pointer;
          display: flex;
          align-items: center;
          justify-content: center;
          box-shadow: 0 2px 10px rgba(0, 0, 0, 0.3);
          transition: transform 0.25s ease;
        }
        .round-btn svg { width: calc(22px * var(--hs)); height: calc(22px * var(--hs)); }
        .round-btn:hover { transform: scale(1.06); }
        .round-btn.spin svg { animation: cave-spin 0.7s linear; }
        @keyframes cave-spin { to { transform: rotate(360deg); } }

        /* Barre d'onglets en pilules */
        .tabbar {
          background: var(--bg-tabbar);
          border-bottom: 1px solid var(--border-color);
        }
        .tabs {
          display: flex;
          flex-wrap: wrap;
          gap: 8px;
          max-width: 1420px;
          margin: 0 auto;
          padding: 12px 22px;
          box-sizing: border-box;
        }
        .tab-btn {
          padding: 10px 20px;
          border: none;
          border-radius: 999px;
          background: transparent;
          color: var(--text-muted);
          font-size: 15px;
          font-weight: 600;
          cursor: pointer;
          display: inline-flex;
          align-items: center;
          gap: 8px;
          transition: background 0.15s ease, color 0.15s ease;
        }
        .tab-btn:hover { color: var(--text-main); background: var(--tab-hover); }
        .tab-btn.active { color: var(--accent); background: var(--accent-soft); }
        .tab-pill {
          background: var(--pill-bg);
          color: var(--pill-text);
          font-size: 11px;
          font-weight: 700;
          padding: 1px 8px;
          border-radius: 999px;
        }

        /* Zone principale */
        .wrap {
          max-width: 1420px;
          margin: 0 auto;
          padding: 18px 22px 32px 22px;
          box-sizing: border-box;
        }

        /* Summary KPI row */
        .kpi-grid {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
          gap: 12px;
          background: var(--bg-card);
          border: 1px solid var(--border-color);
          border-radius: 22px;
          padding: 14px;
          margin-bottom: 18px;
          box-shadow: var(--shadow-card);
        }
        .kpi-tile {
          background: var(--bg-subcard);
          border: 1px solid var(--border-color);
          border-radius: 16px;
          padding: 12px 14px;
          display: flex;
          align-items: center;
          gap: 12px;
        }
        .kpi-icon {
          width: 34px;
          height: 34px;
          border-radius: 50%;
          display: flex;
          align-items: center;
          justify-content: center;
          font-size: 15px;
          font-weight: 700;
          flex-shrink: 0;
        }
        .kpi-icon.red { background: rgba(240, 119, 127, 0.16); color: var(--danger); }
        .kpi-icon.amber { background: rgba(242, 180, 92, 0.16); color: var(--warn); }
        .kpi-icon.blue { background: var(--accent-soft); color: var(--accent); }
        .kpi-icon.green { background: var(--accent-soft); color: var(--accent); }
        .kpi-val {
          font-size: 18px;
          font-weight: 700;
          color: var(--text-main);
          line-height: 1.1;
        }
        .kpi-lbl {
          font-size: 12px;
          color: var(--text-muted);
          margin-top: 2px;
        }

        /* Pastel Alert Banners */
        .banner-alert {
          display: flex;
          flex-wrap: wrap;
          justify-content: space-between;
          align-items: center;
          gap: 12px;
          padding: 12px 16px;
          border-radius: 12px;
          background: var(--banner-bg);
          border: 1px solid var(--banner-border);
          margin-bottom: 14px;
        }
        .banner-left {
          display: flex;
          align-items: center;
          gap: 12px;
        }
        .banner-title {
          font-size: 14px;
          font-weight: 700;
          color: var(--text-main);
        }
        .banner-sub {
          font-size: 12px;
          color: var(--text-muted);
        }

        /* Layout & Cards avec contraste marqué */
        .grid-2 {
          display: grid;
          grid-template-columns: 1.45fr 1fr;
          gap: 16px;
          align-items: start;
        }
        .grid-2-equal {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(380px, 1fr));
          gap: 16px;
          align-items: start;
        }
        .grid-3 {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(310px, 1fr));
          gap: 16px;
          align-items: start;
        }
        @media (max-width: 980px) {
          .grid-2 { grid-template-columns: 1fr; }
        }
        .card {
          background: var(--bg-card);
          border: 1px solid var(--border-color);
          border-radius: 22px;
          padding: 16px 18px;
          box-shadow: var(--shadow-card);
          box-sizing: border-box;
        }
        .card h3 {
          margin: 0 0 12px 0;
          font-size: 15px;
          font-weight: 700;
          color: var(--text-main);
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
        }
        .field {
          margin-bottom: 11px;
        }
        .field label {
          display: block;
          font-size: 12px;
          font-weight: 600;
          color: var(--text-label);
          margin-bottom: 4px;
        }
        input, select {
          width: 100%;
          box-sizing: border-box;
          padding: 9px 12px;
          border-radius: 12px;
          border: 1px solid var(--border-strong);
          background: var(--bg-input);
          color: var(--text-main);
          font-size: 13px;
          outline: none;
        }
        input:focus, select:focus {
          border-color: var(--accent);
        }
        .btn-row {
          display: flex;
          flex-wrap: wrap;
          gap: 8px;
          margin-top: 10px;
        }
        button.action {
          padding: 8px 14px;
          border-radius: 999px;
          border: 1px solid var(--border-strong);
          background: var(--bg-subcard);
          color: var(--text-main);
          font-size: 12px;
          font-weight: 600;
          cursor: pointer;
          box-shadow: 0 1px 2px rgba(0, 0, 0, 0.05);
        }
        button.action:hover {
          border-color: var(--accent);
        }
        button.action.primary {
          background: var(--accent);
          border-color: var(--accent);
          color: var(--accent-ink);
        }
        button.action.primary:hover {
          background: var(--accent-strong);
        }
        button.action.danger {
          background: rgba(240, 119, 127, 0.12);
          border-color: var(--danger);
          color: var(--danger);
        }
        .dropdown-list {
          display: none;
          max-height: 230px;
          overflow-y: auto;
          margin-top: 6px;
          border-radius: 12px;
          border: 1px solid var(--accent);
          background: var(--bg-card);
          box-shadow: 0 10px 25px rgba(0, 0, 0, 0.22);
        }
        .dropdown-item {
          padding: 9px 12px;
          border-bottom: 1px solid var(--border-color);
          cursor: pointer;
          display: flex;
          justify-content: space-between;
          align-items: center;
          gap: 8px;
        }
        .dropdown-item:hover {
          background: var(--bg-subcard);
        }
        .fiche-grid {
          display: grid;
          grid-template-columns: 1fr 1fr;
          gap: 8px 12px;
          font-size: 13px;
          background: var(--bg-subcard);
          border: 1px solid var(--border-color);
          border-radius: 12px;
          padding: 12px;
          color: var(--text-main);
        }
        .iframe-cave {
          width: 100%;
          min-height: 520px;
          height: 60vh;
          border: 1px solid var(--border-color);
          border-radius: 14px;
          background: var(--bg-subcard);
        }
        .pill {
          display: inline-block;
          padding: 2px 10px;
          border-radius: 999px;
          font-size: 11px;
          font-weight: 700;
          background: transparent;
          border: 1px solid var(--accent);
          color: var(--accent);
        }
        .pill.amber { border-color: var(--warn); color: var(--warn); }
        .pill.green { border-color: var(--accent); color: var(--accent); }
        .pill.red { border-color: var(--danger); color: var(--danger); }
        .prio-item {
          padding: 11px 13px;
          border-radius: 14px;
          border: 1px solid var(--border-color);
          margin-bottom: 9px;
          background: var(--bg-subcard);
          color: var(--text-main);
        }

        /* Légende couleurs pastilles */
        .legend-row {
          display: flex;
          flex-wrap: wrap;
          gap: 12px;
          margin-top: 10px;
          font-size: 12px;
          color: var(--text-muted);
        }
        .legend-item {
          display: inline-flex;
          align-items: center;
          gap: 6px;
        }
        .legend-dot {
          width: 12px;
          height: 12px;
          border-radius: 50%;
          display: inline-block;
        }

        /* Modals (Popup) */
        .modal-backdrop {
          display: none;
          position: fixed;
          inset: 0;
          background: rgba(0, 0, 0, 0.55);
          backdrop-filter: blur(2px);
          z-index: 999;
          align-items: center;
          justify-content: center;
          padding: 16px;
        }
        .modal-backdrop.open {
          display: flex;
        }
        .modal-box {
          background: var(--bg-card);
          border: 1px solid var(--border-color);
          border-radius: 18px;
          max-width: 680px;
          width: 100%;
          max-height: 88vh;
          overflow-y: auto;
          padding: 20px;
          color: var(--text-main);
          box-shadow: 0 20px 40px rgba(0, 0, 0, 0.35);
        }
        .modal-header {
          display: flex;
          justify-content: space-between;
          align-items: center;
          margin-bottom: 12px;
        }
        .modal-header h3 {
          margin: 0;
          font-size: 17px;
          color: var(--text-main);
        }
        .mini-grid {
          display: grid;
          gap: 6px;
          margin-top: 10px;
        }
        .mini-slot {
          padding: 0;
          border-radius: 50%;
          width: 26px;
          height: 26px;
          display: flex;
          align-items: center;
          justify-content: center;
          font-size: 8px;
          letter-spacing: -0.03em;
          border: 1px solid var(--border-strong);
          background: var(--bg-subcard);
          color: var(--text-main);
          cursor: pointer;
          font-weight: 600;
          margin: 0 auto;
          box-sizing: border-box;
          transition: transform 0.1s ease;
        }
        .mini-slot:hover {
          transform: scale(1.14);
        }
        .mini-slot.occupied {
          background: rgba(240, 119, 127, 0.2);
          border-color: var(--danger);
          color: var(--danger);
        }
        .mini-slot.picked {
          background: var(--accent) !important;
          border-color: var(--accent-strong) !important;
          color: #ffffff !important;
        }
      </style>

      <div class="panel-root" id="panel-root">
        <!-- BANDEAU SUPÉRIEUR (nuit étoilée) -->
        <div class="hero-strip">
          <div class="hero-sky" aria-hidden="true">
            <div class="hero-stars"></div>
            <div class="hero-cloud" style="left:31%; top:calc(34px * var(--hs));"></div>
            <div class="hero-cloud" style="left:63%; top:calc(62px * var(--hs)); width:calc(96px * var(--hs));"></div>
            <svg class="hero-moon" viewBox="0 0 40 40"><path d="M27 4a16 16 0 1 0 9 26A13 13 0 0 1 27 4z" fill="#f4d56b"/></svg>
            <svg class="hero-sun" viewBox="0 0 40 40"><circle cx="20" cy="20" r="9" fill="#ffd166"/><g stroke="#ffd166" stroke-width="2.4" stroke-linecap="round"><path d="M20 3v5M20 32v5M3 20h5M32 20h5M8 8l3.5 3.5M28.5 28.5L32 32M32 8l-3.5 3.5M11.5 28.5L8 32"/></g></svg>
          </div>
          <div class="hero-inner">
            <div class="top-header">
              <div class="header-left">
                <div class="header-badge-icon" aria-hidden="true">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M8 2h8l.6 6.2A4.6 4.6 0 0 1 12 13a4.6 4.6 0 0 1-4.6-4.8L8 2z"/><path d="M12 13v7M8.5 22h7"/><path d="M7.6 7h8.8"/></svg>
                </div>
                <div>
                  <h1 class="title" id="header-main-title">Cave à Vin IA</h1>
                  <div class="sub-meta" id="header-subtitle">Chargement…</div>
                </div>
                <span class="alert-pill ok" id="header-badge-summary"><span class="alert-dot"></span><span id="header-alert-text">…</span></span>
              </div>

              <div class="header-right">
                <div class="hero-art" aria-hidden="true">
                  <svg viewBox="0 0 540 112" fill="none" xmlns="http://www.w3.org/2000/svg">
                    <!-- casier à bouteilles -->
                    <rect x="14" y="16" width="64" height="90" rx="7" fill="#46526d" stroke="#2c3550" stroke-width="2"/>
                    <rect x="22" y="12" width="26" height="12" rx="3" fill="#f0a830"/>
                    <text x="35" y="21.5" text-anchor="middle" font-size="8" font-weight="700" fill="#2b1d05" font-family="sans-serif">VIN</text>
                    <g stroke="#2c3550" stroke-width="1.6"><path d="M14 48h64M14 76h64M46 28v78"/></g>
                    <g><circle cx="30" cy="40" r="6" fill="#b3263a"/><circle cx="62" cy="40" r="6" fill="#e8c15a"/>
                       <circle cx="30" cy="62" r="6" fill="#e57aa6"/><circle cx="62" cy="62" r="6" fill="#b3263a"/>
                       <circle cx="30" cy="90" r="6" fill="#b3263a"/><circle cx="62" cy="90" r="6" fill="#4aa3d8"/></g>
                    <path d="M84 100H116" stroke="#38d6e8" stroke-width="2.4" stroke-dasharray="3 6" stroke-linecap="round"/>
                    <!-- bouteille + verre -->
                    <rect x="126" y="42" width="24" height="62" rx="7" fill="#7a1f2e"/>
                    <rect x="134" y="20" width="8" height="26" rx="2.5" fill="#7a1f2e"/>
                    <rect x="133" y="16" width="10" height="7" rx="2" fill="#d9a441"/>
                    <rect x="128.5" y="64" width="19" height="20" rx="2" fill="#f3e6c4"/>
                    <path d="M170 44h22l-2 14c-.8 6-4.6 9.4-9 9.4s-8.2-3.4-9-9.4L170 44z" fill="#fbd5da" stroke="#c24057" stroke-width="1.6"/>
                    <path d="M172.5 54h17" stroke="#b3263a" stroke-width="5" stroke-linecap="round" opacity=".75"/>
                    <path d="M181 67.4V100M171 101h20" stroke="#8d99b3" stroke-width="2" stroke-linecap="round"/>
                    <path d="M200 100H232" stroke="#38d6e8" stroke-width="2.4" stroke-dasharray="3 6" stroke-linecap="round"/>
                    <!-- cave à vin réfrigérée -->
                    <rect x="240" y="20" width="96" height="86" rx="9" fill="#1b2133" stroke="#3a4560" stroke-width="2"/>
                    <rect x="250" y="30" width="76" height="14" rx="4" fill="#0e1424"/>
                    <text x="288" y="41" text-anchor="middle" font-size="11" font-weight="700" fill="#38d6e8" font-family="sans-serif">12.5°C</text>
                    <rect x="250" y="50" width="76" height="48" rx="5" fill="#263049"/>
                    <g stroke="#3a4560" stroke-width="1.6"><path d="M250 66h76M250 82h76"/></g>
                    <g fill="#9b2c3f"><rect x="256" y="55" width="7" height="9" rx="2"/><rect x="268" y="55" width="7" height="9" rx="2"/><rect x="280" y="55" width="7" height="9" rx="2"/>
                       <rect x="262" y="71" width="7" height="9" rx="2"/><rect x="274" y="71" width="7" height="9" rx="2"/>
                       <rect x="256" y="87" width="7" height="9" rx="2" fill="#d9a441"/><rect x="268" y="87" width="7" height="9" rx="2"/></g>
                    <path d="M342 100H374" stroke="#38d6e8" stroke-width="2.4" stroke-dasharray="3 6" stroke-linecap="round"/>
                    <!-- fût -->
                    <ellipse cx="408" cy="104" rx="30" ry="5" fill="#000" opacity=".25"/>
                    <path d="M380 54c0-6 12-9 28-9s28 3 28 9v44c0 6-12 9-28 9s-28-3-28-9V54z" fill="#8a5a33" stroke="#4a2f19" stroke-width="2"/>
                    <path d="M380 66c0 5 12 8 28 8s28-3 28-8M380 90c0 5 12 8 28 8s28-3 28-8" stroke="#3b2a1a" stroke-width="3" fill="none"/>
                    <ellipse cx="408" cy="54" rx="28" ry="8" fill="#a8744a" stroke="#4a2f19" stroke-width="2"/>
                    <circle cx="408" cy="54" r="3" fill="#4a2f19"/>
                    <path d="M446 100H478" stroke="#38d6e8" stroke-width="2.4" stroke-dasharray="3 6" stroke-linecap="round"/>
                    <!-- pot + pousse de vigne -->
                    <path d="M492 84h28l-4 22h-20l-4-22z" fill="#d98a5b"/>
                    <rect x="490" y="80" width="32" height="7" rx="2.5" fill="#e69c6e"/>
                    <path d="M506 80C506 66 504 58 506 48" stroke="#3fa66b" stroke-width="3" stroke-linecap="round"/>
                    <path d="M506 62c-10-2-16-9-16-16 10 0 16 7 16 16zM506 54c9-1 15-8 15-15-9 0-15 6-15 15z" fill="#4cc27f"/>
                    <circle cx="510" cy="70" r="3" fill="#7b4ab0"/><circle cx="515" cy="73" r="3" fill="#7b4ab0"/><circle cx="509" cy="75" r="3" fill="#7b4ab0"/>
                  </svg>
                </div>
                <button id="btn-toggle-theme" class="round-btn" title="Basculer thème Clair / Sombre">🌙</button>
                <button id="btn-refresh" class="round-btn" title="Actualiser" aria-label="Actualiser">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 12a8 8 0 1 1-2.6-5.9"/><path d="M20 4v5h-5"/></svg>
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- NAVIGATION PAR ONGLETS -->
        <div class="tabbar">
          <div class="tabs">
            <button class="tab-btn active" data-tab="cave">Cave & Plan <span class="tab-pill" id="pill-tab-cave">0</span></button>
            <button class="tab-btn" data-tab="gestion">Recherche, Ajout & Rangement <span class="tab-pill" id="pill-tab-refs">0</span></button>
            <button class="tab-btn" data-tab="sommelier">Sommelier & Conseils IA</button>
            <button class="tab-btn" data-tab="config">Configuration</button>
          </div>
        </div>

        <!-- CORPS PRINCIPAL -->
        <div class="wrap">
          <!-- KPI TILES -->
          <div class="kpi-grid" id="panel-kpis"></div>

          <!-- ONGLET 1 : CAVE & PLAN -->
          <section id="tab-cave" class="tab-content">
            <div id="occupied-action-banner" style="display:none;"></div>
            <div class="grid-2">
              <div class="card">
                <h3>
                  <span>🗄️ Casier de cave compartimenté</span>
                  <span style="font-size:11px; font-weight:500; color:var(--text-muted);">Clic bouteille : fiche & vider • Clic / Ctrl+Clic vide : placer</span>
                </h3>
                <iframe id="cave-iframe" class="iframe-cave"></iframe>
                <div class="legend-row">
                  <span class="legend-item"><span class="legend-dot" style="background:#991b1b;"></span> Rouge</span>
                  <span class="legend-item"><span class="legend-dot" style="background:#eab308;"></span> Blanc</span>
                  <span class="legend-item"><span class="legend-dot" style="background:#ec4899;"></span> Rosé</span>
                  <span class="legend-item"><span class="legend-dot" style="background:#0284c7;"></span> Effervescent</span>
                  <span class="legend-item"><span class="legend-dot" style="border:1.5px dashed #94a3b8;"></span> Libre</span>
                </div>
              </div>
              <div style="display:flex; flex-direction:column; gap:16px;">
                <div class="card">
                  <h3>📄 Fiche détaillée du vin</h3>
                  <div id="fiche-detail-cave"></div>
                </div>
                <div class="card">
                  <h3>
                    <span>⏳ À boire en priorité <span id="prio-count-badge" class="pill amber" style="font-size:11px;">0</span></span>
                    <span class="pill green" style="font-size:10px;">Apogée &amp; Garde (sans IA)</span>
                  </h3>
                  <div id="gem-advice-priority-cave" style="max-height:245px; overflow-y:auto; padding-right:4px;"></div>
                </div>
              </div>
            </div>
          </section>

          <!-- ONGLET 2 : AJOUT MANUEL & RANGEMENT -->
          <section id="tab-gestion" class="tab-content" style="display:none;">
            <div class="grid-2-equal">
              <div class="card">
                <h3>➕ Ajouter un vin manuellement</h3>
                <div class="field">
                  <label>Nom du vin</label>
                  <input id="add-nom" type="text" placeholder="Ex. Château Guyenne" />
                </div>
                <div style="display:grid; grid-template-columns:1fr 1fr 1fr; gap:8px;">
                  <div class="field">
                    <label>Couleur</label>
                    <input id="add-couleur" type="text" placeholder="Rouge" />
                  </div>
                  <div class="field">
                    <label>Millésime</label>
                    <input id="add-annee" type="text" placeholder="2018" />
                  </div>
                  <div class="field">
                    <label>Quantité</label>
                    <input id="add-qte" type="number" min="1" max="240" value="1" />
                  </div>
                </div>
                <div class="btn-row">
                  <button id="btn-add-wine" class="action primary">➕ Ajouter au catalogue</button>
                </div>
                <div id="add-wine-feedback" style="font-size:12px; color:var(--text-muted); margin-top:8px;"></div>
              </div>

              <div class="card">
                <h3>📥 Rangement, Stock &amp; Suppression</h3>
                <div class="field">
                  <label>🔎 Rechercher un vin (filtre en direct)</label>
                  <div style="display:flex; gap:8px; position:relative;">
                    <input id="cat-search-input" type="text" autocomplete="off" placeholder="Ex. Guyenne 2018, Margaux, Rouge..." />
                    <button id="cat-clear-btn" class="action" title="Effacer la recherche">✕</button>
                  </div>
                  <div id="cat-dropdown" class="dropdown-list"></div>
                  <div id="cat-status" style="font-size:12px; color:var(--text-muted); margin-top:6px;"></div>
                </div>

                <div class="field">
                  <label>Vin sélectionné (par nom)</label>
                  <select id="storage-wine-select"></select>
                </div>
                <div class="field">
                  <label>Emplacement(s) cible(s) (ex. R1C1 ou R1C1, R1C2)</label>
                  <div style="display:flex; gap:8px;">
                    <input id="storage-slot-input" type="text" placeholder="R1C1" />
                    <button id="btn-open-slot-picker" class="action primary" style="white-space:nowrap;">🗺️ Choisir dans la cave</button>
                  </div>
                </div>
                <div class="btn-row">
                  <button id="btn-place-slot" class="action primary">📍 Ranger dans la/les case(s)</button>
                  <button id="btn-clear-slot" class="action">🗑️ Vider la/les case(s)</button>
                </div>
                <div class="btn-row">
                  <button id="btn-stock-minus" class="action">➖ 1 Bouteille</button>
                  <button id="btn-stock-plus" class="action">➕ 1 Bouteille</button>
                  <button id="btn-delete-wine" class="action danger">❌ Supprimer le vin</button>
                </div>

                <hr style="border:0; border-top:1px solid var(--border-color); margin:16px 0;" />
                <h3>📄 Fiche du vin</h3>
                <div id="fiche-detail-gestion"></div>
              </div>
            </div>
          </section>

          <!-- ONGLET 3 : RECHERCHE & CONSEILS GEMINI -->
          <section id="tab-sommelier" class="tab-content" style="display:none;">
            <div class="grid-3" style="margin-bottom:16px;">
              <div class="card">
                <h3>🍽️ Accord Mets &amp; Vins</h3>
                <div class="field">
                  <label>Plat ou menu (Accord Mets &amp; Vins en cave)</label>
                  <input id="adv-plat" type="text" placeholder="Ex. Côte de bœuf grillée, Saint-Jacques..." />
                </div>
                <div class="btn-row">
                  <button id="btn-gen-accord" class="action primary">🍽️ Trouver un accord IA</button>
                </div>
                <div id="gem-advice-pairing-card" style="margin-top:12px;"></div>
              </div>

              <div class="card">
                <h3>🛒 Audit Cave &amp; Stratégie d'achat</h3>
                <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px;">
                  <div class="field">
                    <label>Budget max / btl (€)</label>
                    <input id="adv-budget" type="number" min="5" max="1000" step="5" value="40" />
                  </div>
                  <div class="field">
                    <label>Région prioritaire</label>
                    <select id="adv-region">
                      <option value="Toutes">Toutes</option>
                      <option value="Bordeaux">Bordeaux</option>
                      <option value="Bourgogne">Bourgogne</option>
                      <option value="Vallée du Rhône">Vallée du Rhône</option>
                      <option value="Loire">Loire</option>
                      <option value="Alsace">Alsace</option>
                      <option value="Languedoc-Roussillon">Languedoc-Roussillon</option>
                      <option value="Provence">Provence</option>
                      <option value="Champagne">Champagne</option>
                      <option value="Étranger">Étranger</option>
                    </select>
                  </div>
                </div>
                <div class="field">
                  <label>Objectif d'achat / style</label>
                  <input id="adv-objectif" type="text" placeholder="Ex. Équilibrer rouges et blancs de garde" />
                </div>
                <div class="btn-row">
                  <button id="btn-gen-audit" class="action primary">📊 Analyser stratégie achat</button>
                </div>
                <div id="gem-advice-audit-card" style="margin-top:12px;"></div>
              </div>

              <div class="card">
                <h3>⚖️ Opportunité d'achat</h3>
                <div class="field">
                  <label>Vin convoité (vérifier opportunité / doublon / millésime)</label>
                  <input id="adv-convoite" type="text" placeholder="Ex. Château Léoville Barton 2018" />
                </div>
                <div class="btn-row">
                  <button id="btn-gen-opp" class="action primary">⚖️ Évaluer l'opportunité</button>
                </div>
                <div id="gem-advice-opp-card" style="margin-top:12px;"></div>
              </div>
            </div>

            <div class="grid-2-equal">
              <div class="card">
                <h3>🍷 Recherche Sommelier IA (Gemini)</h3>
                <div class="field">
                  <label>📷 Scanner une étiquette (caméra intégrée ou fichier photo)</label>
                  <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
                    <button id="btn-gem-live-cam" type="button" class="action primary" style="white-space:nowrap;">🎥 Caméra en direct</button>
                    <input id="gem-label-file" type="file" accept="image/*" style="padding:6px; font-size:12px; max-width:100%;" />
                    <button id="btn-gem-scan-label" type="button" class="action" style="white-space:nowrap;">📸 Analyser</button>
                  </div>
                  <div id="gem-live-camera-wrap" style="display:none; margin-top:10px; padding:10px; border-radius:10px; border:1px solid var(--border-color); background:var(--card-bg, rgba(0,0,0,0.03));">
                    <video id="gem-live-video" autoplay playsinline muted style="width:100%; max-height:280px; border-radius:8px; background:#000; object-fit:cover; display:block;"></video>
                    <div style="display:flex; gap:8px; margin-top:8px; flex-wrap:wrap;">
                      <button id="btn-gem-snap-photo" type="button" class="action primary" style="flex:1; min-width:140px;">📸 Capturer &amp; Analyser</button>
                      <button id="btn-gem-close-cam" type="button" class="action">✕ Fermer caméra</button>
                    </div>
                  </div>
                  <div id="gem-scan-preview" style="margin-top:8px;"></div>
                </div>
                <div class="field">
                  <label>Nom du vin</label>
                  <input id="gem-nom" type="text" placeholder="Ex. Côte-Rôtie" />
                </div>
                <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px;">
                  <div class="field">
                    <label>Couleur</label>
                    <input id="gem-couleur" type="text" placeholder="Rouge" />
                  </div>
                  <div class="field">
                    <label>Millésime</label>
                    <input id="gem-annee" type="text" placeholder="2019" />
                  </div>
                </div>
                <div class="field">
                  <label>Nombre de bouteilles à ajouter</label>
                  <input id="gem-qte" type="number" min="1" max="240" value="1" />
                </div>
                <div class="btn-row">
                  <button id="btn-gem-search" class="action primary">✨ Rechercher (Gemini)</button>
                  <button id="btn-gem-add" class="action">➕ Ajouter à la cave</button>
                </div>
                <div id="gem-search-result" style="margin-top:12px;"></div>
              </div>

              <div class="card">
                <h3>⏳ À boire en priorité <span class="pill green" style="font-size:10px;">Apogée &amp; Garde (sans IA)</span></h3>
                <div id="gem-advice-priority" style="max-height:245px; overflow-y:auto; padding-right:4px;"></div>
              </div>
            </div>
          </section>

          <!-- ONGLET 4 : CONFIGURATION & MAINTENANCE -->
          <section id="tab-config" class="tab-content" style="display:none;">
            <div class="card" id="cfg-layout-card" style="margin-bottom:16px;">
              <h3>📐 Dimensions de la cave</h3>
              <p style="font-size:12px; color:var(--text-muted); margin:0 0 12px 0;">
                Nombre de lignes et de colonnes du casier, et position des clayettes (les séparations qui forment les
                compartiments du plan). La modification s'applique <strong>immédiatement</strong>, sans redémarrage.
              </p>
              <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(190px, 1fr)); gap:12px;">
                <div class="field">
                  <label for="cfg-rows">Nombre de lignes (rangées)</label>
                  <input id="cfg-rows" type="number" min="1" max="50" step="1" inputmode="numeric" />
                </div>
                <div class="field">
                  <label for="cfg-cols">Nombre de colonnes</label>
                  <input id="cfg-cols" type="number" min="1" max="50" step="1" inputmode="numeric" />
                </div>
                <div class="field">
                  <label for="cfg-shelves-h">Clayettes horizontales <span style="font-weight:400;">(ex. 3,6)</span></label>
                  <input id="cfg-shelves-h" type="text" placeholder="3,6" autocomplete="off" />
                </div>
                <div class="field">
                  <label for="cfg-shelves-v">Clayettes verticales <span style="font-weight:400;">(ex. 2,5,8)</span></label>
                  <input id="cfg-shelves-v" type="text" placeholder="2,5,8" autocomplete="off" />
                </div>
              </div>
              <p style="font-size:11px; color:var(--text-muted); margin:0 0 6px 0;">
                « 3,6 » = une séparation après la 3<sup>e</sup> et après la 6<sup>e</sup> ligne (resp. colonne).
                Chaque valeur doit être comprise entre 1 et (dimension − 1).
              </p>
              <div id="cfg-layout-summary" style="font-size:12px; color:var(--text-muted); margin:6px 0;"></div>
              <div id="cfg-layout-error" style="font-size:12px; color:var(--danger); font-weight:600; min-height:16px;"></div>
              <div class="btn-row">
                <button id="btn-layout-apply" class="action primary">✅ Appliquer les dimensions</button>
                <button id="btn-layout-reset" class="action">↩ Annuler les modifications</button>
              </div>
              <div id="cfg-orphans" style="display:none; margin-top:12px; padding:10px 12px; border-radius:10px; background:rgba(245,158,11,.12); border:1px solid #f59e0b; font-size:12px; color:var(--text-main);">
                <div id="cfg-orphans-text" style="margin-bottom:8px;"></div>
                <button id="btn-release-orphans" class="action">📤 Remettre ces bouteilles « à ranger »</button>
              </div>
            </div>
            <div class="card" id="cfg-ai-card" style="margin-bottom:16px;">
              <h3>🤖 Agent IA</h3>
              <p style="font-size:12px; color:var(--text-muted); margin:0 0 12px 0;">
                Entité « Tâche IA » (<code>ai_task</code>) utilisée pour <strong>toutes les interrogations</strong> :
                recherche de vin, scan d'étiquette, accords mets-vins, audit de cave, opportunité d'achat.
                En mode automatique, l'agent Google est utilisé s'il existe, sinon le premier disponible.
                Pour le scan d'étiquette, choisissez un modèle capable de lire des images.
              </p>
              <div class="field">
                <label for="cfg-ai-agent">Agent utilisé pour les interrogations</label>
                <select id="cfg-ai-agent"></select>
              </div>
              <div id="cfg-ai-status" style="font-size:12px; margin:6px 0; min-height:16px;"></div>
              <div class="btn-row">
                <button id="btn-ai-apply" class="action primary">✅ Appliquer l'agent</button>
                <button id="btn-ai-reset" class="action">↩ Annuler</button>
              </div>
            </div>
            <div class="grid-2-equal">
              <div class="card">
                <h3>🛠️ Actions de maintenance & import</h3>
                <div class="btn-row">
                  <button id="btn-autofill" class="action primary">🪄 Remplissage auto</button>
                  <button id="btn-merge" class="action">🔀 Fusionner les doublons</button>
                  <button id="btn-clear-plan" class="action danger">🧹 Vider plan</button>
                </div>
                <div class="field" style="margin-top:14px;">
                  <label>Chemin du fichier CSV</label>
                  <input id="cfg-csv-path" type="text" value="/config/import_vins.csv" />
                </div>
                <div class="btn-row">
                  <button id="btn-import-csv" class="action">📥 Importer CSV</button>
                  <button id="btn-migrate" class="action">🔄 Migrer existant</button>
                  <button id="btn-force-html" class="action primary">🖼️ Forcer visuel</button>
                </div>
                <div id="cfg-action-feedback" style="margin-top:12px; font-size:13px; color:var(--accent); font-weight:600;"></div>
              </div>

              <div class="card">
                <h3>🎛️ Apparence & Options d'affichage</h3>
                <div class="field">
                  <label><input type="checkbox" id="sw-dark-mode" style="width:auto; margin-right:6px;" /> 🌙 Mode sombre (thème noir intégral)</label>
                </div>
                <div class="field">
                  <label><input type="checkbox" id="sw-show-add" style="width:auto; margin-right:6px;" /> Afficher Sommelier IA</label>
                </div>
                <div class="field">
                  <label><input type="checkbox" id="sw-show-mgmt" style="width:auto; margin-right:6px;" /> Afficher Catalogue & Gestion</label>
                </div>
                <div class="field">
                  <label><input type="checkbox" id="sw-show-legend" style="width:auto; margin-right:6px;" /> Afficher Légende</label>
                </div>
                <p style="font-size:12px; color:var(--text-muted); margin-top:12px;">
                  Les compartiments du plan de cave sont définis par les <strong>clayettes horizontales et verticales</strong>
                  réglées dans la carte <em>📐 Dimensions de la cave</em>, en haut de cet onglet.
                </p>
              </div>
            </div>
          </section>
        </div>

        <!-- POPUP 1 : PLACER UN VIN NON RANGÉ DANS LES CASES VIDES CLIQUÉES -->
        <div class="modal-backdrop" id="modal-place-unplaced">
          <div class="modal-box">
            <div class="modal-header">
              <h3>📍 Placer un vin dans <span id="modal-target-slots-label" class="pill"></span></h3>
              <button id="btn-close-place-modal" class="action">✕ Fermer</button>
            </div>
            <p style="font-size:12px; color:var(--text-muted); margin:0 0 10px 0;">
              Astuce : maintenez <strong>Ctrl + Clic</strong> sur plusieurs emplacements vides du plan pour y placer plusieurs bouteilles du même vin en une fois.
            </p>
            <div class="field">
              <label>Rechercher parmi les vins en stock non encore placés dans le plan</label>
              <input id="modal-unplaced-search" type="text" autocomplete="off" placeholder="Tapez le nom du vin, millésime ou couleur..." />
            </div>
            <div id="modal-unplaced-list" style="max-height:320px; overflow-y:auto; border:1px solid var(--border-color); border-radius:12px;"></div>
          </div>
        </div>

        <!-- POPUP 2 : SÉLECTEUR VISUEL DE CASES POUR L'ONGLET RANGEMENT -->
        <div class="modal-backdrop" id="modal-slot-picker">
          <div class="modal-box">
            <div class="modal-header">
              <h3>🗺️ Sélectionner un ou plusieurs emplacements</h3>
              <button id="btn-close-picker-modal" class="action">✕</button>
            </div>
            <p style="font-size:12px; color:var(--text-muted); margin:0 0 8px 0;">
              Cliquez sur une ou plusieurs alvéoles (les ronds rouges contiennent déjà une bouteille).
            </p>
            <div id="picker-selected-summary" style="font-size:13px; font-weight:600; color:var(--accent); margin-bottom:8px;"></div>
            <div id="picker-mini-grid" class="mini-grid"></div>
            <div class="btn-row" style="justify-content:flex-end; margin-top:14px;">
              <button id="btn-picker-clear" class="action">Tout désélectionner</button>
              <button id="btn-picker-validate" class="action primary">✓ Valider ces emplacements</button>
            </div>
          </div>
        </div>
      </div>
    `;

    this._bindEvents();
  }

  // ------------------------------------------------------------------ Dimensions de la cave
  _readLayoutForm() {
    const q = (id) => this.querySelector(id);
    return {
      rows: parseInt(q('#cfg-rows').value, 10),
      cols: parseInt(q('#cfg-cols').value, 10),
      shH: q('#cfg-shelves-h').value,
      shV: q('#cfg-shelves-v').value,
    };
  }

  _validateLayoutForm() {
    const { rows, cols, shH, shV } = this._readLayoutForm();
    const dimOk = (n) => Number.isInteger(n) && n >= 1 && n <= 50;
    if (!dimOk(rows)) return { ok: false, msg: 'Le nombre de lignes doit être un entier entre 1 et 50.' };
    if (!dimOk(cols)) return { ok: false, msg: 'Le nombre de colonnes doit être un entier entre 1 et 50.' };
    const parse = (raw, dim, label) => {
      const out = new Set();
      for (const part of String(raw).replace(/;/g, ',').split(',')) {
        const t = part.trim();
        if (!t) continue;
        if (!/^\d+$/.test(t)) return { err: `${label} : « ${t} » n'est pas un nombre entier.` };
        const n = parseInt(t, 10);
        if (n < 1 || n >= dim) return { err: `${label} : ${n} invalide (entre 1 et ${dim - 1} pour ${dim} au total).` };
        out.add(n);
      }
      return { list: Array.from(out).sort((a, b) => a - b) };
    };
    const h = parse(shH, rows, 'Clayettes horizontales');
    if (h.err) return { ok: false, msg: h.err };
    const v = parse(shV, cols, 'Clayettes verticales');
    if (v.err) return { ok: false, msg: v.err };
    return {
      ok: true,
      rows,
      cols,
      shelvesH: h.list.join(','),
      shelvesV: v.list.join(','),
      blocks: (h.list.length + 1) * (v.list.length + 1),
    };
  }

  _updateLayoutHint() {
    const err = this.querySelector('#cfg-layout-error');
    const sum = this.querySelector('#cfg-layout-summary');
    const btn = this.querySelector('#btn-layout-apply');
    if (!err || !sum || !btn) return;
    const res = this._validateLayoutForm();
    err.textContent = res.ok ? '' : res.msg;
    const isAdmin = !(this._hass && this._hass.user && this._hass.user.is_admin === false);
    btn.disabled = !res.ok || !isAdmin;
    if (res.ok) {
      sum.textContent = `${res.rows} × ${res.cols} = ${res.rows * res.cols} emplacements • ${res.blocks} compartiment${res.blocks > 1 ? 's' : ''}`;
    } else {
      sum.textContent = '';
    }
    if (!isAdmin) err.textContent = 'Réservé aux administrateurs de Home Assistant.';
  }

  _syncLayoutForm(attrs) {
    const rowsEl = this.querySelector('#cfg-rows');
    if (!rowsEl || this._layoutDirty) return;
    const set = (id, v) => {
      const el = this.querySelector(id);
      if (el && document.activeElement !== el && v !== undefined && v !== null) el.value = String(v);
    };
    set('#cfg-rows', attrs.nb_lignes);
    set('#cfg-cols', attrs.nb_colonnes);
    set('#cfg-shelves-h', attrs.shelves_h);
    set('#cfg-shelves-v', attrs.shelves_v);
    this._updateLayoutHint();

    const orphans = Array.isArray(attrs.hors_grille) ? attrs.hors_grille : [];
    const box = this.querySelector('#cfg-orphans');
    if (box) {
      box.style.display = orphans.length ? 'block' : 'none';
      const txt = this.querySelector('#cfg-orphans-text');
      if (txt && orphans.length) {
        const shown = orphans.slice(0, 8).join(', ') + (orphans.length > 8 ? '…' : '');
        txt.textContent = `⚠️ ${orphans.length} case(s) occupée(s) se trouvent hors de la grille actuelle (${shown}). `
          + 'Ces bouteilles sont conservées mais invisibles sur le plan.';
      }
    }
  }

  _bindLayoutForm() {
    ['#cfg-rows', '#cfg-cols', '#cfg-shelves-h', '#cfg-shelves-v'].forEach((id) => {
      this.querySelector(id).addEventListener('input', () => {
        this._layoutDirty = true;
        this._updateLayoutHint();
      });
    });
    this.querySelector('#btn-layout-reset').addEventListener('click', () => {
      this._layoutDirty = false;
      const sup = this._findEntity('sensor.cave_ia_cellar_overview', 'nb_lignes');
      this._syncLayoutForm((sup && sup.attributes) || {});
    });
    this.querySelector('#btn-layout-apply').addEventListener('click', async () => {
      const res = this._validateLayoutForm();
      if (!res.ok) { this._toast(`❌ ${res.msg}`, true); return; }
      const sup = this._findEntity('sensor.cave_ia_cellar_overview', 'nb_lignes');
      const cur = (sup && sup.attributes) || {};
      const shrinks = res.rows < Number(cur.nb_lignes || 0) || res.cols < Number(cur.nb_colonnes || 0);
      if (shrinks && !confirm('Réduire la grille : les bouteilles placées hors de la nouvelle grille seront conservées '
        + 'en base mais n\'apparaîtront plus sur le plan (vous pourrez les remettre « à ranger »). Continuer ?')) return;
      const btn = this.querySelector('#btn-layout-apply');
      btn.disabled = true;
      try {
        const out = await this._callAiService('set_cellar_layout', {
          nb_lignes: res.rows,
          nb_colonnes: res.cols,
          positions_clayettes: res.shelvesH,
          positions_clayettes_verticales: res.shelvesV,
        });
        this._layoutDirty = false;
        const orphans = (out && Array.isArray(out.hors_grille)) ? out.hors_grille : [];
        this._toast(orphans.length
          ? `⚠️ Dimensions appliquées (${res.rows}×${res.cols}) — ${orphans.length} bouteille(s) hors grille conservée(s).`
          : `✅ Dimensions appliquées : ${res.rows} × ${res.cols}`, orphans.length > 0);
        const fb = this.querySelector('#cfg-action-feedback');
        if (fb) fb.textContent = `Cave redimensionnée : ${res.rows} lignes × ${res.cols} colonnes.`;
      } catch (err) {
        this._toast(`❌ ${(err && err.message) || err}`, true);
      } finally {
        this._updateLayoutHint();
      }
    });
    this.querySelector('#btn-release-orphans').addEventListener('click', async () => {
      if (!confirm('Retirer du plan toutes les bouteilles situées hors de la grille ? Elles redeviendront « à ranger ».')) return;
      try {
        const out = await this._callAiService('release_out_of_grid_slots', {});
        this._toast(`✅ ${(out && out.liberees) || 0} bouteille(s) remise(s) « à ranger ».`);
      } catch (err) {
        this._toast(`❌ ${(err && err.message) || err}`, true);
      }
    });
  }

  // ------------------------------------------------------------------ Agent IA
  _getAiAgents() {
    const states = (this._hass && this._hass.states) || {};
    return Object.keys(states)
      .filter((k) => k.startsWith('ai_task.'))
      .sort()
      .map((id) => {
        const e = states[id];
        const name = (e.attributes && e.attributes.friendly_name) || id;
        return { id, name, unavailable: e.state === 'unavailable' };
      });
  }

  _syncAiForm(attrs) {
    const sel = this.querySelector('#cfg-ai-agent');
    if (!sel) return;
    const agents = this._getAiAgents();
    const configured = String(attrs.ai_agent || '');
    const effective = String(attrs.ai_agent_effective || '');
    const problem = String(attrs.ai_agent_problem || '');

    if (!this._aiDirty && document.activeElement !== sel) {
      const known = new Set(agents.map((a) => a.id));
      const opts = [html`<option value="">Automatique (Google en priorité, sinon le premier disponible)</option>`];
      if (configured && !known.has(configured)) {
        opts.push(html`<option value="${configured}">⚠️ ${configured} (introuvable)</option>`);
      }
      agents.forEach((a) => {
        opts.push(html`<option value="${a.id}">${a.name} — ${a.id}${a.unavailable ? ' (indisponible)' : ''}</option>`);
      });
      this._setHtml('ai-agent-options', sel, opts.map((o) => o.v).join(''));
      sel.value = configured;
    }

    const status = this.querySelector('#cfg-ai-status');
    if (status) {
      if (!agents.length) {
        status.style.color = '#ef4444';
        status.textContent = 'Aucun agent IA détecté : configurez une intégration IA (Google Generative AI, OpenAI, '
          + 'Anthropic…) avec une entité Tâche IA (Home Assistant ≥ 2025.8).';
      } else if (problem) {
        status.style.color = '#ef4444';
        status.textContent = `❌ ${problem}`;
      } else {
        status.style.color = 'var(--text-muted)';
        status.textContent = `Agent actuellement utilisé : ${effective || '—'}${configured ? '' : ' (automatique)'}`;
      }
    }
    const btn = this.querySelector('#btn-ai-apply');
    const isAdmin = !(this._hass && this._hass.user && this._hass.user.is_admin === false);
    if (btn) btn.disabled = !isAdmin;
    sel.disabled = !isAdmin;
    if (!isAdmin && status) {
      status.style.color = '#ef4444';
      status.textContent = 'Réservé aux administrateurs de Home Assistant.';
    }
  }

  _bindAiForm() {
    this.querySelector('#cfg-ai-agent').addEventListener('change', () => { this._aiDirty = true; });
    this.querySelector('#btn-ai-reset').addEventListener('click', () => {
      this._aiDirty = false;
      this._htmlCache['ai-agent-options'] = null;
      const sup = this._findEntity('sensor.cave_ia_cellar_overview', 'nb_lignes');
      this._syncAiForm((sup && sup.attributes) || {});
    });
    this.querySelector('#btn-ai-apply').addEventListener('click', async () => {
      const value = this.querySelector('#cfg-ai-agent').value;
      const btn = this.querySelector('#btn-ai-apply');
      btn.disabled = true;
      try {
        const out = await this._callAiService('set_ai_agent', { entity_id: value });
        this._aiDirty = false;
        if (out && out.probleme) {
          this._toast(`⚠️ Agent enregistré, mais : ${out.probleme}`, true);
        } else {
          this._toast(value ? `✅ Agent IA : ${value}` : '✅ Agent IA : sélection automatique');
        }
      } catch (err) {
        this._toast(`❌ ${(err && err.message) || err}`, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  _refreshLayout() {
    clearTimeout(this._layoutTimer);
    this._layoutTimer = setTimeout(async () => {
      const iframe = this.querySelector('#cave-iframe');
      if (!iframe || !this._hass || this._layoutPending) return;
      this._layoutPending = true;
      try {
        const res = await this._hass.callWS({ type: 'cave_ia/layout' });
        iframe.setAttribute('sandbox', 'allow-scripts');
        iframe.srcdoc = res.html;
        iframe.onload = () => {
          if (iframe.contentWindow) iframe.contentWindow.postMessage({ type: 'set-theme', dark: this._darkMode }, '*');
        };
      } catch (err) {
        console.error('cave-ia layout', err);
        this._toast(`❌ Plan de cave indisponible : ${(err && err.message) || err}`, true);
      } finally {
        this._layoutPending = false;
      }
    }, 150);
  }

  async _prepareImage(file) {
    const readAsDataUrl = (f) => new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result || ''));
      r.onerror = () => reject(r.error || new Error('lecture impossible'));
      r.readAsDataURL(f);
    });
    let bmp = null;
    try {
      bmp = await createImageBitmap(file);
      const MAX = 1100;
      const ratio = Math.min(1, MAX / Math.max(bmp.width, bmp.height));
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(bmp.width * ratio));
      canvas.height = Math.max(1, Math.round(bmp.height * ratio));
      canvas.getContext('2d').drawImage(bmp, 0, 0, canvas.width, canvas.height);
      if (typeof bmp.close === 'function') bmp.close();
      return { dataUrl: canvas.toDataURL('image/jpeg', 0.78), mime: 'image/jpeg' };
    } catch (_e) {
      if (bmp && typeof bmp.close === 'function') bmp.close();
      const original = await readAsDataUrl(file);
      return { dataUrl: original, mime: file.type || 'image/jpeg' };
    }
  }

  _applyTheme(isDark) {
    this._darkMode = Boolean(isDark);
    const themeVal = this._darkMode ? 'dark' : 'light';
    this.setAttribute('data-theme', themeVal);
    this.classList.toggle('dark-theme', this._darkMode);

    const root = this.querySelector('#panel-root');
    if (root) {
      root.classList.toggle('dark', this._darkMode);
    }

    const toggleBtn = this.querySelector('#btn-toggle-theme');
    if (toggleBtn) {
      toggleBtn.textContent = this._darkMode ? '☀️' : '🌙';
      toggleBtn.title = this._darkMode ? 'Passer en thème Clair' : 'Passer en thème Sombre';
    }
    const iframe = this.querySelector('#cave-iframe');
    if (iframe && iframe.contentWindow) {
      iframe.contentWindow.postMessage({ type: 'set-theme', dark: this._darkMode }, '*');
    }
  }

  _bindEvents() {
    this.querySelectorAll('.tab-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const tab = btn.getAttribute('data-tab');
        if (tab !== 'gestion') this._stopLiveCamera();
        this._activeTab = tab;
        try { sessionStorage.setItem('cave_ia_active_tab', tab); } catch (_e) {}
        this.querySelectorAll('.tab-btn').forEach((b) => b.classList.toggle('active', b === btn));
        this.querySelectorAll('.tab-content').forEach((sec) => {
          sec.style.display = sec.id === `tab-${tab}` ? 'block' : 'none';
        });
      });
    });

    this.querySelector('#btn-toggle-theme').addEventListener('click', () => {
      const nextDark = !this._darkMode;
      this._applyTheme(nextDark);
      this._call('switch', nextDark ? 'turn_on' : 'turn_off', { entity_id: 'switch.cave_ia_dark_mode' });
    });

    this.querySelector('#btn-refresh').addEventListener('click', () => {
      const btn = this.querySelector('#btn-refresh');
      btn.classList.remove('spin');
      void btn.offsetWidth;
      btn.classList.add('spin');
      this._htmlCache = {};
      this._signature = '';
      this._layoutVer = null;
      this._call('cave_ia', 'render_layout_html', {}, 'Cave actualisée.');
    });

    this._addGlobalListeners();

    this.querySelector('#btn-close-place-modal').addEventListener('click', () => {
      this._closePlaceUnplacedModal();
    });
    this.querySelector('#modal-unplaced-search').addEventListener('input', () => {
      this._renderUnplacedList();
    });

    this.querySelector('#btn-open-slot-picker').addEventListener('click', () => {
      this._openSlotPickerModal();
    });
    this.querySelector('#btn-close-picker-modal').addEventListener('click', () => {
      this.querySelector('#modal-slot-picker').classList.remove('open');
    });
    this.querySelector('#btn-picker-clear').addEventListener('click', () => {
      this._modalSlotSelection.clear();
      this._renderMiniGrid();
    });
    this.querySelector('#btn-picker-validate').addEventListener('click', () => {
      const joined = Array.from(this._modalSlotSelection).join(', ');
      const slotInput = this.querySelector('#storage-slot-input');
      slotInput.value = joined || 'R1C1';
      this._call('text', 'set_value', { entity_id: 'text.cave_ia_target_slot', value: slotInput.value });
      this.querySelector('#modal-slot-picker').classList.remove('open');
    });

    const searchInput = this.querySelector('#cat-search-input');
    const dropdown = this.querySelector('#cat-dropdown');

    searchInput.addEventListener('focus', () => {
      this._dropdownOpen = true;
      this._renderDropdown();
    });

    searchInput.addEventListener('input', (e) => {
      const val = e.target.value;
      this._localSearchQuery = val;
      this._dropdownOpen = true;
      this._renderDropdown();
      this._populateStorageSelect(this._getAllKnownWines(), this._getActiveWineId());
    });

    this.querySelector('#cat-clear-btn').addEventListener('click', () => {
      searchInput.value = '';
      this._localSearchQuery = '';
      this._dropdownOpen = false;
      if (dropdown) dropdown.style.display = 'none';
      this._renderDropdown();
      this._populateStorageSelect(this._getAllKnownWines(), this._getActiveWineId());
    });

    this.querySelector('#btn-add-wine').addEventListener('click', () => {
      const nomEl = this.querySelector('#add-nom');
      const couleurEl = this.querySelector('#add-couleur');
      const anneeEl = this.querySelector('#add-annee');
      const qteEl = this.querySelector('#add-qte');
      const fbEl = this.querySelector('#add-wine-feedback');
      const nom = (nomEl?.value || '').trim();
      if (!nom) {
        if (fbEl) fbEl.textContent = 'Veuillez saisir un nom de vin.';
        return;
      }
      const couleur = (couleurEl?.value || '').trim() || 'Rouge';
      const annee = (anneeEl?.value || '').trim();
      const nombre_bouteilles = Math.max(1, parseInt(qteEl?.value || '1', 10) || 1);
      this._call('cave_ia', 'add_wine', { nom, couleur, annee, nombre_bouteilles }).then((ok) => {
        if (!ok) return;
        if (fbEl) fbEl.textContent = `Ajouté : ${nom} (${annee || '-'}) • ${nombre_bouteilles} btl`;
        nomEl.value = '';
        if (anneeEl) anneeEl.value = '';
        if (qteEl) qteEl.value = '1';
      });
    });

    const wineSelect = this.querySelector('#storage-wine-select');
    const slotInput = this.querySelector('#storage-slot-input');

    wineSelect.addEventListener('change', (e) => {
      if (e.target.value) {
        this._selectWineLocally(e.target.value);
      }
    });

    slotInput.addEventListener('change', (e) => {
      this._call('text', 'set_value', { entity_id: 'text.cave_ia_target_slot', value: e.target.value });
    });

    this.querySelector('#btn-place-slot').addEventListener('click', () => {
      this._call('cave_ia', 'place_bottle', {
        slot: slotInput.value,
        wine_id: wineSelect.value,
      });
    });

    this.querySelector('#btn-clear-slot').addEventListener('click', () => {
      this._call('cave_ia', 'clear_slot', { slot: slotInput.value });
    });

    this.querySelector('#btn-stock-minus').addEventListener('click', () => {
      if (wineSelect.value) {
        this._call('cave_ia', 'adjust_stock', { wine_id: wineSelect.value, delta: -1 });
      }
    });

    this.querySelector('#btn-stock-plus').addEventListener('click', () => {
      if (wineSelect.value) {
        this._call('cave_ia', 'adjust_stock', { wine_id: wineSelect.value, delta: 1 });
      }
    });

    this.querySelector('#btn-delete-wine').addEventListener('click', () => {
      if (wineSelect.value && confirm('Supprimer définitivement ce vin de la base SQLite ?')) {
        this._call('cave_ia', 'delete_wine', { wine_id: wineSelect.value });
      }
    });

    const labelInput = this.querySelector('#gem-label-file');
    let _scanLockPromise = null;
    const runPreparedLabelScan = (imagePromise) => {
      if (_scanLockPromise || this._pendingSearchAction === 'scan') {
        this._toast('⏳ Analyse d\'étiquette déjà en cours, patientez...', false);
        return;
      }
      this._pendingSearchAction = 'scan';
      const box = this.querySelector('#gem-search-result');
      if (box) box.innerHTML = html`<div style="color:var(--accent); font-size:13px;">📸 Préparation de l'image et analyse Sommelier IA en cours...</div>`.v;
      _scanLockPromise = imagePromise.then(async ({ dataUrl, mime }) => {
        const prevBox = this.querySelector('#gem-scan-preview');
        if (prevBox) {
          const img = document.createElement('img');
          img.src = dataUrl;
          img.alt = 'Aperçu étiquette';
          img.style.cssText = 'max-height:110px; border-radius:8px; border:1px solid var(--border-color);';
          prevBox.replaceChildren(img);
        }
        if (box) box.innerHTML = html`<div style="color:var(--accent); font-size:13px;">📸 Analyse de l'étiquette et recherche Sommelier IA en cours...</div>`.v;
        if (!this._hass || typeof this._hass.callService !== 'function') {
          if (box) box.innerHTML = html`<div style="color:var(--danger); font-size:13px;">❌ Contexte Home Assistant indisponible.</div>`.v;
          return;
        }
        try {
          const rawResp = await this._callAiService('scan_wine_label', { image_data: dataUrl, mime_type: mime, auto_search: true });
          if (rawResp && rawResp.scanned && typeof rawResp.scanned === 'object') {
            const nomEl = this.querySelector('#gem-nom');
            const colEl = this.querySelector('#gem-couleur');
            const annEl = this.querySelector('#gem-annee');
            if (nomEl && rawResp.scanned.nom) nomEl.value = rawResp.scanned.nom;
            if (colEl && rawResp.scanned.couleur) colEl.value = rawResp.scanned.couleur;
            if (annEl && rawResp.scanned.annee) annEl.value = rawResp.scanned.annee;
          }
          if (rawResp && rawResp.fiche && typeof rawResp.fiche === 'object' && Object.keys(rawResp.fiche).length) {
            this._localSearchFiche = rawResp.fiche;
          }
          this._pendingSearchAction = null;
          this._renderGeminiSearch(this._findEntity('sensor.cave_ia_wine_lookup'));
        } catch (err) {
          this._pendingSearchAction = null;
          if (box) box.innerHTML = html`<div style="color:var(--danger); font-size:13px;">❌ Erreur scan étiquette : ${err?.message || err}</div>`.v;
        }
      }).catch((err) => {
        this._pendingSearchAction = null;
        this._toast(`❌ Image illisible : ${err && err.message ? err.message : err}`, true);
      }).finally(() => {
        _scanLockPromise = null;
        if (labelInput) labelInput.value = '';
      });
    };
    const triggerLabelScan = (file) => {
      if (!file) return;
      runPreparedLabelScan(this._prepareImage(file));
    };

    const btnLiveCam = this.querySelector('#btn-gem-live-cam');
    const btnSnapPhoto = this.querySelector('#btn-gem-snap-photo');
    const btnCloseCam = this.querySelector('#btn-gem-close-cam');
    if (btnLiveCam) {
      btnLiveCam.addEventListener('click', async () => {
        const wrap = this.querySelector('#gem-live-camera-wrap');
        const video = this.querySelector('#gem-live-video');
        if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') {
          this._toast('❌ Caméra en direct non supportée sur ce navigateur/contexte (HTTPS requis). Utilisez le sélecteur de fichier.', true);
          return;
        }
        try {
          this._stopLiveCamera();
          const stream = await navigator.mediaDevices.getUserMedia({
            video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 960 } },
            audio: false,
          });
          this._cameraStream = stream;
          if (video) {
            video.srcObject = stream;
            await video.play();
          }
          if (wrap) wrap.style.display = 'block';
        } catch (err) {
          this._stopLiveCamera();
          this._toast(`❌ Accès caméra refusé ou indisponible : ${err && err.message ? err.message : err}`, true);
        }
      });
    }
    if (btnCloseCam) {
      btnCloseCam.addEventListener('click', () => this._stopLiveCamera());
    }
    if (btnSnapPhoto) {
      btnSnapPhoto.addEventListener('click', () => {
        const video = this.querySelector('#gem-live-video');
        if (!video || !video.videoWidth || !video.videoHeight) {
          this._toast('⏳ Flux vidéo pas encore prêt, réessayez dans 1 seconde.', true);
          return;
        }
        const MAX = 1100;
        const ratio = Math.min(1, MAX / Math.max(video.videoWidth, video.videoHeight));
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(video.videoWidth * ratio));
        canvas.height = Math.max(1, Math.round(video.videoHeight * ratio));
        canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
        const dataUrl = canvas.toDataURL('image/jpeg', 0.80);
        this._stopLiveCamera();
        runPreparedLabelScan(Promise.resolve({ dataUrl, mime: 'image/jpeg' }));
      });
    }
    if (labelInput) {
      labelInput.addEventListener('change', (e) => {
        const f = e.target.files && e.target.files[0];
        triggerLabelScan(f);
      });
    }
    this.querySelector('#btn-gem-scan-label').addEventListener('click', () => {
      const f = labelInput && labelInput.files && labelInput.files[0];
      if (f) {
        triggerLabelScan(f);
      } else if (labelInput) {
        labelInput.click();
      }
    });

    this.querySelector('#btn-gem-search').addEventListener('click', async () => {
      const box = this.querySelector('#gem-search-result');
      this._pendingSearchAction = 'lookup';
      if (box) box.innerHTML = html`<div style="color:var(--accent); font-size:13px;">🔄 Analyse Sommelier IA en cours...</div>`.v;
      if (!this._hass || typeof this._hass.callService !== 'function') {
        if (box) box.innerHTML = html`<div style="color:var(--danger); font-size:13px;">❌ Contexte Home Assistant indisponible.</div>`.v;
        return;
      }
      try {
        const rawResp = await this._callAiService('lookup_wine', {
          nom: (this.querySelector('#gem-nom')?.value || '').trim(),
          couleur: (this.querySelector('#gem-couleur')?.value || '').trim(),
          annee: (this.querySelector('#gem-annee')?.value || '').trim(),
        });
        const directFiche = rawResp.fiche
          || (typeof rawResp === 'object' && (rawResp.nom || rawResp.appellation || rawResp.commentaire_degustation) ? rawResp : null)
          || null;
        if (directFiche && typeof directFiche === 'object') {
          this._localSearchFiche = directFiche;
        }
        this._pendingSearchAction = null;
        this._renderGeminiSearch(this._findEntity('sensor.cave_ia_wine_lookup'));
      } catch (err) {
        this._pendingSearchAction = null;
        if (box) box.innerHTML = html`<div style="color:var(--danger); font-size:13px;">❌ Erreur recherche IA : ${err?.message || err}</div>`.v;
      }
    });

    this.querySelector('#btn-gem-add').addEventListener('click', () => {
      const qty = Math.max(1, parseInt(this.querySelector('#gem-qte').value || '1', 10) || 1);
      const payload = { nombre_bouteilles: qty, use_lookup: true };
      const nom = this.querySelector('#gem-nom').value.trim();
      if (nom) {
        payload.nom = nom;
        payload.couleur = this.querySelector('#gem-couleur').value.trim() || 'Rouge';
        payload.annee = this.querySelector('#gem-annee').value.trim();
      }
      this._call('cave_ia', 'add_wine', payload, 'Vin ajouté à la cave.');
    });

    this.querySelector('#btn-gen-accord').addEventListener('click', async () => {
      const platVal = (this.querySelector('#adv-plat')?.value || '').trim();
      const objVal = (this.querySelector('#adv-objectif')?.value || '').trim();
      const box = this.querySelector('#gem-advice-pairing-card');
      this._pendingAiAction = 'pairing';
      if (box) box.innerHTML = html`<div style="color:var(--accent); font-size:13px;">🧠 Recherche d'accord mets-vins en cours...</div>`.v;
      if (!this._hass || typeof this._hass.callService !== 'function') {
        if (box) box.innerHTML = html`<div style="color:var(--danger); font-size:13px;">❌ Contexte Home Assistant indisponible.</div>`.v;
        return;
      }
      try {
        const rawResp = await this._callAiService('pair_food_wine', { plat: platVal, objectif: objVal });
        const directAccord = rawResp.accord_sommelier
          || (typeof rawResp === 'object' && (rawResp.vin_recommande || rawResp.choix || rawResp.justification || rawResp.raison || rawResp.reponse_texte) ? rawResp : null)
          || null;
        if (directAccord && typeof directAccord === 'object') {
          this._localAccordSommelier = {
            vin_recommande: directAccord.vin_recommande || directAccord.choix || directAccord.vin || '',
            position: directAccord.position || directAccord.emplacement || '',
            temperature_service: directAccord.temperature_service || directAccord.service || '',
            carafer: directAccord.carafer || directAccord.service || '',
            justification: directAccord.justification || directAccord.raison || directAccord.reponse_texte || '',
            reponse_texte: directAccord.reponse_texte || directAccord.justification || directAccord.raison || '',
          };
        }
        this._pendingAiAction = null;
        this._renderGeminiAdvice(this._findEntity('sensor.cave_ia_ai_sommelier'));
        if (!this._localAccordSommelier && box && box.textContent.includes('En attente de demande')) {
          box.innerHTML = html`<div style="color:var(--warn); font-size:12px;">⚠️ Réponse reçue du serveur mais non reconnue par le navigateur (v0.8.9) : ${JSON.stringify(rawResp)}</div>`.v;
        }
      } catch (err) {
        this._pendingAiAction = null;
        if (box) box.innerHTML = html`<div style="color:var(--danger); font-size:13px;">❌ Erreur appel service accord : ${err?.message || err}</div>`.v;
      }
    });

    this.querySelector('#btn-gen-audit').addEventListener('click', async () => {
      const box = this.querySelector('#gem-advice-audit-card');
      this._pendingAiAction = 'audit';
      if (box) box.innerHTML = html`<div style="color:var(--accent); font-size:13px;">🧠 Audit de cave en cours...</div>`.v;
      if (!this._hass || typeof this._hass.callService !== 'function') {
        if (box) box.innerHTML = html`<div style="color:var(--danger); font-size:13px;">❌ Contexte Home Assistant indisponible.</div>`.v;
        return;
      }
      try {
        const rawResp = await this._callAiService('audit_cellar', {
          budget_max: parseFloat(this.querySelector('#adv-budget')?.value || '40') || 40,
          region_prioritaire: this.querySelector('#adv-region')?.value || 'Toutes',
          objectif: (this.querySelector('#adv-objectif')?.value || '').trim(),
        });
        const directAudit = rawResp.conseil_achat
          || (typeof rawResp === 'object' && (rawResp.analyse || rawResp.bilan || rawResp.achats_texte || rawResp.suggestions_achat) ? rawResp : null)
          || null;
        if (directAudit && typeof directAudit === 'object') {
          this._localConseilAchat = directAudit;
        }
        this._pendingAiAction = null;
        this._renderGeminiAdvice(this._findEntity('sensor.cave_ia_ai_sommelier'));
      } catch (err) {
        this._pendingAiAction = null;
        if (box) box.innerHTML = html`<div style="color:var(--danger); font-size:13px;">❌ Erreur appel service audit : ${err?.message || err}</div>`.v;
      }
    });

    this.querySelector('#btn-gen-opp').addEventListener('click', async () => {
      const box = this.querySelector('#gem-advice-opp-card');
      this._pendingAiAction = 'opp';
      if (box) box.innerHTML = html`<div style="color:var(--accent); font-size:13px;">🧠 Analyse d'opportunité en cours...</div>`.v;
      if (!this._hass || typeof this._hass.callService !== 'function') {
        if (box) box.innerHTML = html`<div style="color:var(--danger); font-size:13px;">❌ Contexte Home Assistant indisponible.</div>`.v;
        return;
      }
      try {
        const rawResp = await this._callAiService('evaluate_purchase', {
          vin_convoite: (this.querySelector('#adv-convoite')?.value || '').trim(),
          objectif: (this.querySelector('#adv-objectif')?.value || '').trim(),
        });
        const directOpp = rawResp.opportunite_achat
          || (typeof rawResp === 'object' && (rawResp.verdict || rawResp.prix_conseille || rawResp.millesime_vise || rawResp.ressemblance) ? rawResp : null)
          || null;
        if (directOpp && typeof directOpp === 'object') {
          this._localOpportuniteAchat = directOpp;
        }
        this._pendingAiAction = null;
        this._renderGeminiAdvice(this._findEntity('sensor.cave_ia_ai_sommelier'));
      } catch (err) {
        this._pendingAiAction = null;
        if (box) box.innerHTML = html`<div style="color:var(--danger); font-size:13px;">❌ Erreur appel service opportunité : ${err?.message || err}</div>`.v;
      }
    });

    this._bindLayoutForm();
    this._bindAiForm();
    this._bindAction('#btn-autofill', 'auto_fill_cellar', {}, 'Remplissage automatique exécuté.');
    this._bindAction('#btn-merge', 'merge_duplicates', {}, 'Fusion des doublons terminée.');
    this._bindAction('#btn-clear-plan', 'clear_cellar', {}, 'Plan de cave vidé.', 'Vider tout le plan de cave ?');
    this._bindAction('#btn-migrate', 'migrate_existing_cellar', {}, 'Migration des données existantes terminée.');
    this._bindAction('#btn-force-html', 'render_layout_html', {}, 'Visuel HTML régénéré.');
    this.querySelector('#btn-import-csv').addEventListener('click', () => {
      const filePath = this.querySelector('#cfg-csv-path').value.trim();
      const fb = this.querySelector('#cfg-action-feedback');
      this._call('cave_ia', 'import_csv', filePath ? { file_path: filePath } : {}).then((ok) => {
        if (ok && fb) fb.textContent = `Import CSV terminé${filePath ? ` (${filePath})` : ''}.`;
      });
    });

    this.querySelector('#sw-dark-mode').addEventListener('change', (e) => {
      const isDark = Boolean(e.target.checked);
      this._darkOverrideValue = isDark;
      this._darkOverrideUntil = Date.now() + 2500;
      this._applyTheme(isDark);
      this._call('switch', isDark ? 'turn_on' : 'turn_off', { entity_id: 'switch.cave_ia_dark_mode' });
    });
    this._bindSwitch('#sw-show-add', 'switch.cave_ia_show_add');
    this._bindSwitch('#sw-show-mgmt', 'switch.cave_ia_show_management');
    this._bindSwitch('#sw-show-legend', 'switch.cave_ia_show_legend');
  }

  _showOccupiedBanner(slot, wineId) {
    const banner = this.querySelector('#occupied-action-banner');
    const catEnt = this._hass.states['sensor.cave_ia_filtered_wines'];
    const vins = (catEnt && catEnt.attributes && catEnt.attributes.vins) || [];
    const wine = vins.find((v) => v.wine_id === wineId);
    const label = wine ? `${wine.nom} (${wine.annee || '-'})` : slot;

    banner.innerHTML = html`
      <div class="banner-alert">
        <div class="banner-left">
          <div class="kpi-icon red">🍾</div>
          <div>
            <div class="banner-title">Emplacement ${slot} occupé — ${label}</div>
            <div class="banner-sub">La fiche détaillée du vin est affichée ci-dessous.</div>
          </div>
        </div>
        <div style="display:flex; gap:8px;">
          <button id="btn-banner-empty-slot" class="action danger">🗑️ Vider l'emplacement ${slot}</button>
          <button id="btn-banner-close" class="action">Fermer</button>
        </div>
      </div>
    `.v;
    banner.style.display = 'block';

    banner.querySelector('#btn-banner-empty-slot').addEventListener('click', () => {
      this._call('cave_ia', 'clear_slot', { slot });
      this._hideOccupiedBanner();
    });
    banner.querySelector('#btn-banner-close').addEventListener('click', () => {
      this._hideOccupiedBanner();
    });
  }

  _hideOccupiedBanner() {
    const banner = this.querySelector('#occupied-action-banner');
    if (banner) {
      banner.style.display = 'none';
      banner.innerHTML = '';
    }
  }

  _openPlaceUnplacedModal() {
    const modal = this.querySelector('#modal-place-unplaced');
    const lbl = this.querySelector('#modal-target-slots-label');
    lbl.textContent = `${this._selectedSlotsForPlace.join(', ')} (${this._selectedSlotsForPlace.length} emplacement${this._selectedSlotsForPlace.length > 1 ? 's' : ''})`;
    this.querySelector('#modal-unplaced-search').value = '';
    this._renderUnplacedList();
    modal.classList.add('open');
  }

  _closePlaceUnplacedModal() {
    this.querySelector('#modal-place-unplaced').classList.remove('open');
    const iframe = this.querySelector('#cave-iframe');
    if (iframe && iframe.contentWindow) {
      iframe.contentWindow.postMessage({ type: 'clear-selection' }, '*');
    }
  }

  _renderUnplacedList() {
    const container = this.querySelector('#modal-unplaced-list');
    const searchEl = this.querySelector('#modal-unplaced-search');
    const rawQuery = (searchEl ? searchEl.value : '').trim();
    const matchedCatalog = this._getFilteredWines(rawQuery);

    const calcRemaining = (w) => (typeof w.nb_non_placees === 'number'
      ? w.nb_non_placees
      : Math.max(0, Number(w.nombre_bouteilles || 0) - ((w.emplacements && w.emplacements.length) || 0)));

    const unplaced = matchedCatalog.filter((w) => calcRemaining(w) > 0);

    if (unplaced.length === 0) {
      const alreadyPlacedCount = matchedCatalog.length;
      const msg = alreadyPlacedCount > 0
        ? `${alreadyPlacedCount} vin(s) trouvé(s) pour « ${rawQuery} », mais toutes leurs bouteilles sont déjà rangées dans le casier.`
        : 'Aucun vin non rangé disponible en stock pour cette recherche.';
      container.innerHTML = html`<div style="padding:16px; text-align:center; color:var(--text-muted); font-size:13px;">${msg}</div>`.v;
      return;
    }

    const needed = this._selectedSlotsForPlace.length;
    container.innerHTML = unplaced
      .map((w) => {
        const rem = calcRemaining(w);
        const warn = rem < needed ? html`<span class="pill amber">Seulement ${rem} dispo</span>` : html`<span class="pill green">${rem} à ranger</span>`;
        return html`
          <div class="dropdown-item unplaced-pick" data-wid="${w.wine_id}">
            <div>
              <div style="font-weight:700; color:var(--text-main);">${w.nom} (${w.annee || '-'})</div>
              <div style="font-size:12px; color:var(--text-muted);">${w.couleur || ''} • ${w.appellation || '-'} • Stock total : ${w.nombre_bouteilles ?? 0}</div>
            </div>
            <div style="display:flex; align-items:center; gap:8px;">
              ${warn}
              <button class="action primary">Placer ici</button>
            </div>
          </div>
        `;
      })
      .join('');

    container.querySelectorAll('.unplaced-pick').forEach((row) => {
      row.addEventListener('click', () => {
        const wid = row.getAttribute('data-wid');
        const slotsStr = this._selectedSlotsForPlace.join(',');
        this._call('cave_ia', 'place_bottle', {
          slot: slotsStr,
          wine_id: wid,
        });
        this._call('cave_ia', 'load_wine_card', { wine_id: wid });
        this._closePlaceUnplacedModal();
      });
    });
  }

  _openSlotPickerModal() {
    const currentRaw = this.querySelector('#storage-slot-input').value || '';
    this._modalSlotSelection = new Set(
      currentRaw.split(',').map((s) => s.trim().toUpperCase()).filter(Boolean)
    );
    this._renderMiniGrid();
    this.querySelector('#modal-slot-picker').classList.add('open');
  }

  _renderMiniGrid() {
    const gridEl = this.querySelector('#picker-mini-grid');
    const sumEl = this.querySelector('#picker-selected-summary');
    const supEnt = this._findEntity('sensor.cave_ia_cellar_overview', 'slots_map')
      || this._findEntity('sensor.cave_ia_stock_status', 'slots_map');
    const attrs = (supEnt && supEnt.attributes) || {};
    const rows = Number(attrs.nb_lignes) || 8;
    const cols = Number(attrs.nb_colonnes) || 10;
    const slotsMap = attrs.slots_map || {};

    const vinsList = this._getAllKnownWines();
    const wineById = new Map(vinsList.map((w) => [w.wine_id, w]));

    const splitsH = this._parseSplits(attrs.shelves_h, rows);
    const splitsV = this._parseSplits(attrs.shelves_v, cols);
    const rowRanges = this._buildRanges(rows, splitsH);
    const colRanges = this._buildRanges(cols, splitsV);

    gridEl.style.display = 'grid';
    gridEl.style.overflowX = 'auto';
    gridEl.style.padding = '10px';
    gridEl.style.background = 'var(--bg-subcard)';
    gridEl.style.border = '3px solid var(--border-strong)';
    gridEl.style.borderRadius = '14px';
    gridEl.style.gap = '6px';
    gridEl.style.gridTemplateColumns = colRanges
      .map(([cStart, cEnd]) => `minmax(${(cEnd - cStart + 1) * 30}px, ${cEnd - cStart + 1}fr)`)
      .join(' ');

    sumEl.textContent = this._modalSlotSelection.size
      ? `Emplacements sélectionnés (${this._modalSlotSelection.size}) : ${Array.from(this._modalSlotSelection).join(', ')}`
      : 'Aucun emplacement sélectionné';

    const alcoves = [];
    for (const [rStart, rEnd] of rowRanges) {
      for (const [cStart, cEnd] of colRanges) {
        const subCols = cEnd - cStart + 1;
        const cells = [];
        for (let r = rStart; r <= rEnd; r++) {
          for (let c = cStart; c <= cEnd; c++) {
            const slot = `R${r}C${c}`;
            const wid = slotsMap[slot];
            const wine = wid ? wineById.get(wid) : null;
            const occ = Boolean(wid);
            const picked = this._modalSlotSelection.has(slot);
            const bgStyle = occ && !picked
              ? raw(`style="background:${escHtml(this._wineDotColor(wine ? wine.couleur : ''))}; border-color:rgba(0,0,0,0.35); color:#fff;"`)
              : '';
            const title = occ
              ? `${slot} — ${wine ? `${wine.nom} (${wine.annee || '-'})` : 'Occupée'}`
              : `${slot} — Libre`;
            cells.push(
              html`<div class="mini-slot ${occ ? 'occupied' : ''} ${picked ? 'picked' : ''}" data-slot="${slot}" title="${title}" ${bgStyle}>${slot}</div>`
            );
          }
        }
        alcoves.push(
          html`<div style="display:grid; grid-template-columns:repeat(${subCols}, minmax(26px, 1fr)); gap:3px; padding:5px; border:2px solid var(--border-strong); border-radius:10px 10px 5px 5px; background:var(--bg-card); align-content:start;">${cells}</div>`
        );
      }
    }

    gridEl.innerHTML = alcoves.join('');

    gridEl.querySelectorAll('.mini-slot').forEach((cell) => {
      cell.addEventListener('click', () => {
        const s = cell.getAttribute('data-slot');
        if (this._modalSlotSelection.has(s)) {
          this._modalSlotSelection.delete(s);
        } else {
          this._modalSlotSelection.add(s);
        }
        this._renderMiniGrid();
      });
    });
  }

  _bindAction(selector, service, data, msg, confirmText = null) {
    this.querySelector(selector).addEventListener('click', () => {
      if (confirmText && !confirm(confirmText)) return;
      this._call('cave_ia', service, data).then((ok) => {
        const fb = this.querySelector('#cfg-action-feedback');
        if (ok && fb) fb.textContent = msg;
      });
    });
  }

  _bindSwitch(selector, entityId) {
    this.querySelector(selector).addEventListener('change', (e) => {
      this._call('switch', e.target.checked ? 'turn_on' : 'turn_off', { entity_id: entityId });
    });
  }

  _syncStates() {
    if (!this._hass) return;
    if (this._activeTab) {
      this.querySelectorAll('.tab-btn').forEach((b) => b.classList.toggle('active', b.getAttribute('data-tab') === this._activeTab));
      this.querySelectorAll('.tab-content').forEach((sec) => {
        sec.style.display = sec.id === `tab-${this._activeTab}` ? 'block' : 'none';
      });
    }
    const s = this._hass.states;

    const darkEnt = this._findEntity('switch.cave_ia_dark_mode');
    const nowMs = Date.now();
    if (this._darkOverrideUntil && nowMs < this._darkOverrideUntil) {
      this._applyTheme(this._darkOverrideValue);
      const swDark = this.querySelector('#sw-dark-mode');
      if (swDark) swDark.checked = this._darkOverrideValue;
    } else if (darkEnt) {
      const isDark = darkEnt.state === 'on';
      this._applyTheme(isDark);
      const swDark = this.querySelector('#sw-dark-mode');
      if (swDark) swDark.checked = isDark;
    }

    const bottleEnt = this._findEntity('sensor.cave_ia_total_bottles');
    const stockEnt = this._findEntity('sensor.cave_ia_stock_status');
    const valEnt = this._findEntity('sensor.cave_ia_cellar_value');
    const supEnt = this._findEntity('sensor.cave_ia_cellar_overview', 'nb_references')
      || this._findEntity('sensor.cave_ia_stock_status', 'nb_references');
    const catEnt = this._findEntity('sensor.cave_ia_filtered_wines', 'vins');

    const supAttrs = (supEnt && supEnt.attributes) || {};
    this._syncLayoutForm(supAttrs);
    this._syncAiForm(supAttrs);
    const stockAttrs = (stockEnt && stockEnt.attributes) || {};
    const vinsList = (catEnt && catEnt.attributes && catEnt.attributes.vins) || [];

    const [statePlanRaw, stateInvRaw] = String((stockEnt && stockEnt.state) || '0/0').split('/');
    const parsedPlan = !Number.isNaN(Number(statePlanRaw)) ? Number(statePlanRaw) : null;
    const parsedInv = !Number.isNaN(Number(stateInvRaw)) ? Number(stateInvRaw) : null;

    const totalInv = Number(
      stockAttrs.total_inv
      ?? supAttrs.total_inv
      ?? parsedInv
      ?? (bottleEnt && !Number.isNaN(Number(bottleEnt.state)) ? Number(bottleEnt.state) : 0)
    ) || 0;

    const totalPlan = Number(
      stockAttrs.total_plan
      ?? supAttrs.total_plan
      ?? parsedPlan
      ?? 0
    ) || 0;

    const nbRefs = Number(
      stockAttrs.nb_references
      ?? supAttrs.nb_references
      ?? vinsList.length
    ) || 0;

    const nonRangees = totalInv > 0
      ? Math.max(0, totalInv - totalPlan)
      : Number(stockAttrs.non_rangees ?? supAttrs.non_rangees ?? 0);

    const stockMon = (stockEnt && stockEnt.state && stockEnt.state !== 'unknown' && stockEnt.state !== 'unavailable')
      ? stockEnt.state
      : `${totalPlan}/${totalInv}`;
    const totalVal = (valEnt && valEnt.state && valEnt.state !== 'unknown' && valEnt.state !== 'unavailable')
      ? valEnt.state
      : (supAttrs.total_valeur ?? '0');

    const hdrSub = this.querySelector('#header-subtitle');
    if (hdrSub) hdrSub.textContent = `${totalInv} bouteilles · ${nbRefs} références · ${nonRangees} à ranger`;
    const hdrBadge = this.querySelector('#header-badge-summary');
    if (hdrBadge) {
      let prioList = Array.isArray(supAttrs.prioritaires) ? supAttrs.prioritaires : [];
      if (!prioList.length) {
        try { prioList = this._computePriorityFromCatalog() || []; } catch (_e) { prioList = []; }
      }
      const hasLevel = prioList.some((x) => x && x.urgence);
      const urgent = hasLevel
        ? prioList.filter((x) => /maintenant|d[ée]pass/i.test(String(x.urgence || ''))).length
        : prioList.length;
      hdrBadge.classList.toggle('ok', urgent === 0);
      const txt = this.querySelector('#header-alert-text');
      if (txt) txt.textContent = urgent > 0 ? `À boire en priorité : ${urgent}` : "Rien d'urgent";
    }
    const pillCave = this.querySelector('#pill-tab-cave');
    if (pillCave) pillCave.textContent = `${totalPlan}/${totalInv}`;
    const pillRefs = this.querySelector('#pill-tab-refs');
    if (pillRefs) pillRefs.textContent = `${nbRefs}`;

    this._setHtml('kpis', this.querySelector('#panel-kpis'), html`
      <div class="kpi-tile">
        <div class="kpi-icon red">🍷</div>
        <div>
          <div class="kpi-val">${stockMon}</div>
          <div class="kpi-lbl">rangées / total</div>
        </div>
      </div>
      <div class="kpi-tile">
        <div class="kpi-icon amber">📦</div>
        <div>
          <div class="kpi-val">${nonRangees}</div>
          <div class="kpi-lbl">à ranger</div>
        </div>
      </div>
      <div class="kpi-tile">
        <div class="kpi-icon blue">🏷️</div>
        <div>
          <div class="kpi-val">${nbRefs}</div>
          <div class="kpi-lbl">références</div>
        </div>
      </div>
      <div class="kpi-tile">
        <div class="kpi-icon green">💶</div>
        <div>
          <div class="kpi-val">${totalVal} €</div>
          <div class="kpi-lbl">valeur estimée</div>
        </div>
      </div>
    `);

    const ver = (s['sensor.cave_ia_layout_revision'] && s['sensor.cave_ia_layout_revision'].state) || '1';
    if (ver !== this._layoutVer) {
      this._layoutVer = ver;
      this._refreshLayout();
    }

    this._getAllKnownWines();
    const searchInput = this.querySelector('#cat-search-input');
    this._renderDropdown();

    const activeId = this._getActiveWineId();
    const activeAttrs = this._resolveActiveWineAttrs(activeId);
    const currentReq = ((this._localSearchQuery !== undefined && this._localSearchQuery !== null)
      ? this._localSearchQuery
      : (searchInput ? searchInput.value : '')).trim();
    const vins = currentReq ? this._getFilteredWines(currentReq) : this._getAllKnownWines();
    this._populateStorageSelect(vins, activeId);

    const slotEnt = s['text.cave_ia_target_slot'];
    const slotInput = this.querySelector('#storage-slot-input');
    if (slotEnt && document.activeElement !== slotInput) {
      slotInput.value = slotEnt.state || 'R1C1';
    }

    const slotPickerModal = this.querySelector('#modal-slot-picker');
    if (slotPickerModal && slotPickerModal.classList.contains('open')) {
      this._renderMiniGrid();
    }

    const ficheHtml = this._renderFicheHtml(activeId, activeAttrs);
    this._setHtml('fiche-cave', this.querySelector('#fiche-detail-cave'), ficheHtml);
    this._setHtml('fiche-gestion', this.querySelector('#fiche-detail-gestion'), ficheHtml);

    this._renderGeminiSearch(this._findEntity('sensor.cave_ia_wine_lookup'));
    this._renderGeminiAdvice(this._findEntity('sensor.cave_ia_ai_sommelier'));

    const swAdd = this.querySelector('#sw-show-add');
    const swMgmt = this.querySelector('#sw-show-mgmt');
    const swLeg = this.querySelector('#sw-show-legend');
    if (s['switch.cave_ia_show_add']) swAdd.checked = s['switch.cave_ia_show_add'].state === 'on';
    if (s['switch.cave_ia_show_management']) swMgmt.checked = s['switch.cave_ia_show_management'].state === 'on';
    if (s['switch.cave_ia_show_legend']) swLeg.checked = s['switch.cave_ia_show_legend'].state === 'on';
  }

  _normText(v) {
    return String(v || '')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, ' ')
      .trim();
  }

  _getAllKnownWines() {
    if (!this._hass || !this._hass.states) return this._catalogCache || [];
    const s = this._hass.states;
    const byId = new Map();
    const addWine = (w) => {
      if (w && w.wine_id) {
        byId.set(w.wine_id, w);
      }
    };
    const catEnt = this._findEntity('sensor.cave_ia_filtered_wines', 'vins');
    if (catEnt && catEnt.attributes && Array.isArray(catEnt.attributes.vins)) {
      catEnt.attributes.vins.forEach(addWine);
    }
    for (const key of Object.keys(s)) {
      if (key.includes('cave_ia')) {
        const attrs = s[key] && s[key].attributes;
        if (attrs && Array.isArray(attrs.vins)) {
          attrs.vins.forEach(addWine);
        }
      }
    }
    if (byId.size > 0) {
      this._catalogCache = Array.from(byId.values());
    }
    return this._catalogCache || [];
  }

  _getActiveWineId() {
    const selectedEnt = this._findEntity('sensor.cave_ia_active_wine');
    const entState = selectedEnt ? String(selectedEnt.state || '') : '';
    if (entState && !['Aucun', 'Introuvable', 'unknown', 'unavailable', ''].includes(entState)) {
      if (this._pendingActiveWineId && entState === this._pendingActiveWineId) {
        this._pendingActiveWineId = '';
      }
      return entState;
    }
    if (this._pendingActiveWineId) {
      return this._pendingActiveWineId;
    }
    return '';
  }

  _resolveActiveWineAttrs(activeId) {
    if (!activeId) return {};
    const selectedEnt = this._findEntity('sensor.cave_ia_active_wine');
    const entAttrs = (selectedEnt && String(selectedEnt.state || '') === activeId && selectedEnt.attributes) || {};
    const fromCatalog = this._getAllKnownWines().find((w) => String(w.wine_id) === String(activeId)) || {};
    return { ...fromCatalog, ...entAttrs };
  }

  _getFilteredWines(queryStr) {
    const all = this._getAllKnownWines();
    const tokens = this._normText(queryStr).split(' ').filter(Boolean);
    if (!tokens.length) return all;
    return all.filter((w) => {
      const hay = this._normText(`${w.nom || ''} ${w.annee || ''} ${w.couleur || ''} ${w.appellation || ''} ${w.region || ''} ${w.cepage || ''}`);
      return tokens.every((t) => hay.includes(t));
    });
  }

  _populateStorageSelect(winesList, activeId) {
    const wineSelect = this.querySelector('#storage-wine-select');
    if (!wineSelect) return;
    const prevVal = wineSelect.value;
    const optionsMap = new Map();
    (winesList || []).forEach((w) => {
      if (w && w.wine_id && !optionsMap.has(w.wine_id)) {
        optionsMap.set(w.wine_id, `${w.nom} (${w.annee || '-'}) - ${w.couleur || ''} [${w.nombre_bouteilles ?? 0} btl]`);
      }
    });
    if (optionsMap.size === 0) {
      this._setHtml('select', wineSelect, '<option value="">-- Aucun vin trouve / selectionne --</option>');
      return;
    }
    const chosenId = (activeId && optionsMap.has(activeId))
      ? activeId
      : (prevVal && optionsMap.has(prevVal) ? prevVal : Array.from(optionsMap.keys())[0]);
    // Ne reconstruit pas la liste (et ne referme pas le menu ouvert) si rien n'a changé.
    const optHtml = Array.from(optionsMap.entries())
      .map(([wid, lbl]) => html`<option value="${wid}" ${raw(wid === chosenId ? 'selected' : '')}>${lbl}</option>`.v)
      .join('');
    if (document.activeElement === wineSelect && this._htmlCache.select !== undefined) return;
    this._setHtml('select', wineSelect, optHtml);
  }

  _renderDropdown() {
    const searchInput = this.querySelector('#cat-search-input');
    const req = ((this._localSearchQuery !== undefined && this._localSearchQuery !== null)
      ? this._localSearchQuery
      : (searchInput ? searchInput.value : '')).trim();
    const matched = this._getFilteredWines(req);
    const activeId = this._getActiveWineId();
    const dropdown = this.querySelector('#cat-dropdown');
    const statusEl = this.querySelector('#cat-status');

    if (statusEl) {
      statusEl.textContent = req
        ? `${matched.length} vin(s) trouve(s) pour « ${req} »`
        : `${matched.length} reference(s) en catalogue`;
    }

    if (!dropdown) return;
    if (!this._dropdownOpen || !req) {
      dropdown.style.display = 'none';
      return;
    }

    if (matched.length === 0) {
      dropdown.innerHTML = '<div style="padding:10px 12px; color:var(--text-muted);">Aucun vin trouve</div>';
      dropdown.style.display = 'block';
      return;
    }

    dropdown.innerHTML = matched
      .slice(0, 15)
      .map((w) => {
        const bg = w.wine_id === activeId ? 'rgba(2, 132, 199, 0.14)' : 'transparent';
        const slotsText = (w.emplacements && w.emplacements.length) ? ` • Cases : ${w.emplacements.join(', ')}` : '';
        return html`
          <div class="dropdown-item" data-wid="${w.wine_id}" style="background:${bg};">
            <div>
              <div style="font-weight:700; color:var(--text-main);">${w.nom} (${w.annee || '-'})</div>
              <div style="font-size:12px; color:var(--text-muted);">${w.couleur || ''} • ${w.appellation || '-'}${slotsText}</div>
            </div>
            <span class="pill">${w.nombre_bouteilles ?? 0} btl</span>
          </div>
        `;
      })
      .join('');
    dropdown.querySelectorAll('.dropdown-item').forEach((el) => {
      el.addEventListener('click', () => this._pickWine(el.getAttribute('data-wid')));
    });
    dropdown.style.display = 'block';
  }


  _computePriorityFromCatalog() {
    const catEnt = this._hass && this._hass.states && this._hass.states['sensor.cave_ia_filtered_wines'];
    const vins = (catEnt && catEnt.attributes && catEnt.attributes.vins) || [];
    const curYear = new Date().getFullYear();
    const list = [];

    for (const w of vins) {
      const stock = Number(w.nombre_bouteilles || 0);
      if (stock <= 0) continue;
      const apogeeStr = String(w.apogee || '');
      const gardeStr = String(w.garde_conseillee || '');
      const yrMatch = `${apogeeStr} ${gardeStr}`.match(/\b(19\d\d|20\d\d)\b/);
      const apogeeYr = yrMatch ? parseInt(yrMatch[1], 10) : null;
      const gardeLow = gardeStr.toLowerCase();

      let urgence = '';
      let score = 9999;
      let raison = '';

      if (apogeeYr !== null) {
        const diff = apogeeYr - curYear;
        if (diff <= -2) {
          urgence = 'Apogée dépassée';
          score = 10 + diff;
          raison = `Apogée atteinte en ${apogeeYr} (depuis ${Math.abs(diff)} an(s)) — à boire en priorité.`;
        } else if (diff >= -1 && diff <= 1) {
          urgence = 'À boire maintenant';
          score = 20 + diff;
          raison = `En pleine apogée (${apogeeYr}) — fenêtre idéale de dégustation.`;
        } else if (diff >= 2 && diff <= 3) {
          urgence = 'Apogée imminente';
          score = 40 + diff;
          raison = `Apogée prévue en ${apogeeYr} — à ouvrir prochainement.`;
        } else {
          continue;
        }
      } else if (gardeLow.includes('boire') || gardeLow.includes('apog') || gardeLow.includes('matur')) {
        urgence = 'Fenêtre idéale';
        score = 35;
        raison = `Garde : ${gardeStr}.`;
      } else {
        continue;
      }

      const slots = Array.isArray(w.emplacements) && w.emplacements.length ? w.emplacements.join(', ') : 'Non rangée';
      list.push({
        score,
        nom: w.nom || '',
        annee: w.annee || '-',
        couleur: w.couleur || '',
        emplacement: slots,
        urgence,
        raison,
      });
    }

    list.sort((a, b) => a.score - b.score);
    return list.slice(0, 15);
  }

  _renderFicheHtml(activeId, a) {
    if (!activeId || !a || !a.nom) {
      return raw(`<p style="color:var(--text-muted); font-size:13px;">Cliquez sur une bouteille ronde dans le casier ou sélectionnez un vin dans la recherche pour afficher sa fiche complète.</p>`);
    }
    const cases = (a.emplacements && a.emplacements.length) ? a.emplacements.join(', ') : 'Non rangée';
    return html`
      <div style="margin-bottom:12px;">
        <div style="font-size:17px; font-weight:700; color:var(--text-main);">🍾 ${a.nom} (${a.annee || '-'})</div>
        <div style="font-size:12px; color:var(--text-muted); margin-top:2px;">
          Stock : <strong>${a.nombre_bouteilles ?? 0}</strong> bouteille(s) • Emplacement(s) : <strong>${cases}</strong>
        </div>
      </div>
      <div class="fiche-grid">
        <div><strong>Couleur :</strong> ${a.couleur || '-'}</div>
        <div><strong>Appellation :</strong> ${a.appellation || '-'}</div>
        <div><strong>Provenance :</strong> ${a.provenance || '-'}</div>
        <div><strong>Cépages :</strong> ${a.cepages || '-'}</div>
        <div><strong>Note :</strong> ${a.note || 'N/A'}</div>
        <div><strong>Prix moyen :</strong> ${a.prix_moyen || '-'} €</div>
        <div><strong>Apogée :</strong> ${a.apogee || '-'}</div>
        <div><strong>Garde :</strong> ${a.garde_conseillee || '-'}</div>
      </div>
      <div style="margin-top:10px; font-size:12px; color:var(--text-label); line-height:1.45;">
        <div><strong>Profil aromatique :</strong> ${a.profil_aromatique || '-'}</div>
        <div style="margin-top:4px;"><strong>Accords mets :</strong> ${a.accords_mets || '-'}</div>
      </div>
    `;
  }

  _renderGeminiSearch(ent) {
    const box = this.querySelector('#gem-search-result');
    if (!box) return;
    if (this._pendingSearchAction) {
      const label = this._pendingSearchAction === 'scan'
        ? "📸 Analyse de l'étiquette et recherche Sommelier IA en cours..."
        : "🔄 Analyse Sommelier IA en cours...";
      box.innerHTML = html`<div style="color:var(--accent); font-size:13px;">${label}</div>`.v;
      return;
    }
    if (!ent && !this._localSearchFiche) {
      box.innerHTML = '';
      return;
    }
    const entAttrs = (ent && ent.attributes) || {};
    const searchAttrs = (this._localSearchFiche && Object.keys(this._localSearchFiche).length)
      ? { ...entAttrs, ...this._localSearchFiche, en_cours: entAttrs.en_cours || false, erreur: entAttrs.erreur || '' }
      : entAttrs;
    if (searchAttrs.erreur) {
      box.innerHTML = html`<div style="color:var(--danger); font-size:13px;">❌ ${searchAttrs.erreur}</div>`.v;
      return;
    }
    if (searchAttrs.en_cours) {
      box.innerHTML = '<div style="color:var(--accent); font-size:13px;">🔄 Analyse Sommelier IA en cours...</div>';
      return;
    }
    const fv = (k) => { const v = searchAttrs[k]; return (v && typeof v === 'object') ? v.valeur : v; };
    const rawNom = fv('nom') || (!ent || ['unknown', 'unavailable', ''].includes(String(ent.state || '')) ? '' : ent.state);
    if (rawNom && rawNom !== 'En attente') {
      const nomEl = this.querySelector('#gem-nom');
      const colEl = this.querySelector('#gem-couleur');
      const annEl = this.querySelector('#gem-annee');
      if (nomEl && !nomEl.value.trim()) nomEl.value = rawNom;
      if (colEl && !colEl.value.trim() && fv('couleur')) colEl.value = fv('couleur');
      if (annEl && !annEl.value.trim() && fv('annee')) annEl.value = fv('annee');
    }
    if (!rawNom || rawNom === 'En attente') {
      box.innerHTML = '<div style="color:var(--text-muted); font-size:12px;">⚪ Prêt pour une recherche sommelier.</div>';
      return;
    }
    const deja = searchAttrs.deja_en_cave ? raw('<span class="pill amber">Déjà en cave</span>') : raw('<span class="pill green">Nouveau</span>');
    const couleurVal = fv('couleur') || '';
    const appellationVal = fv('appellation') || fv('provenance') || '-';
    const cepagesVal = fv('cepages') || '-';
    const noteVal = fv('note_moyenne') || fv('note') || '-';
    const prixVal = fv('prix_moyen') || '-';
    const apogeeVal = fv('apogee') || '-';
    const gardeVal = fv('garde_conseillee') || '-';
    const accordsVal = fv('accords_mets') || '-';
    const profilVal = fv('profil_aromatique') || '';
    const comment = fv('commentaire_degustation') || fv('raw_text') || '';
    const prixAff = (prixVal !== '-' && !String(prixVal).includes('€')) ? `${prixVal} €` : prixVal;
    box.innerHTML = html`
      <div class="prio-item">
        <div style="font-weight:700; margin-bottom:4px; color:var(--text-main);">${rawNom} (${fv('annee') || '-'}) ${couleurVal ? html`<span class="pill">${couleurVal}</span>` : ''} ${deja}</div>
        <div style="font-size:12px;">Appellation : ${appellationVal} • Cépages : ${cepagesVal}</div>
        <div style="font-size:12px; margin-top:2px;">Prix estimé : ${prixAff} • Note : ${noteVal} • Apogée : ${apogeeVal} • Garde : ${gardeVal}</div>
        <div style="font-size:12px; margin-top:4px;">Accords : ${accordsVal}</div>
        ${profilVal ? html`<div style="font-size:12px; margin-top:4px;">Profil aromatique : ${profilVal}</div>` : ''}
        ${comment ? html`<div style="font-size:12px; margin-top:4px; color:var(--text-label);">${comment}</div>` : ''}
      </div>
    `.v;
  }

  _renderGeminiAdvice(ent) {
    const attrs = (ent && ent.attributes) || {};
    const pairingBox = this.querySelector('#gem-advice-pairing-card');
    const auditBox = this.querySelector('#gem-advice-audit-card');
    const oppBox = this.querySelector('#gem-advice-opp-card');
    const prioBox = this.querySelector('#gem-advice-priority');

    const supEnt = this._findEntity('sensor.cave_ia_cellar_overview', 'prioritaires')
      || this._findEntity('sensor.cave_ia_cellar_overview', 'boire_en_priorite')
      || this._findEntity('sensor.cave_ia_stock_status', 'prioritaires');
    const supAttrs = (supEnt && supEnt.attributes) || {};
    let prio = [];
    if (Array.isArray(supAttrs.prioritaires) && supAttrs.prioritaires.length) {
      prio = supAttrs.prioritaires;
    } else if (Array.isArray(supAttrs.boire_en_priorite) && supAttrs.boire_en_priorite.length) {
      prio = supAttrs.boire_en_priorite;
    } else if (Array.isArray(attrs.prioritaires) && attrs.prioritaires.length) {
      prio = attrs.prioritaires;
    } else if (Array.isArray(attrs.boire_en_priorite) && attrs.boire_en_priorite.length) {
      prio = attrs.boire_en_priorite;
    } else {
      prio = this._computePriorityFromCatalog();
    }

    const badgeEl = this.querySelector('#prio-count-badge');
    if (badgeEl) badgeEl.textContent = String(prio.length);

    const prioHtml = !prio.length
      ? '<div style="color:var(--text-muted); font-size:12px;">Aucune bouteille urgente détectée selon les fenêtres d\'apogée.</div>'
      : prio
          .map((item) => html`
            <div class="prio-item" data-prio-wid="${item.wine_id || ''}" style="cursor:${item.wine_id ? 'pointer' : 'default'};">
              <div style="display:flex; justify-content:space-between; align-items:center; gap:6px;">
                <strong style="color:var(--text-main);">${item.nom || ''} (${item.annee || '-'})</strong>
                <span class="pill amber">${item.urgence || 'Prioritaire'}</span>
              </div>
              <div style="font-size:12px; color:var(--text-muted); margin-top:2px;">
                ${item.couleur || ''} • Case : ${item.emplacement || 'Non rangée'}${item.stock ? ` • ${item.stock} btl` : ''}
              </div>
              <div style="font-size:12px; margin-top:3px; color:var(--text-label);">${item.raison || ''}</div>
            </div>
          `)
          .join('');

    [this.querySelector('#gem-advice-priority-cave'), prioBox].forEach((container) => {
      if (!container) return;
      this._setHtml(`prio-${container.id}`, container, Array.isArray(prioHtml) ? prioHtml.join('') : prioHtml);
      container.querySelectorAll('[data-prio-wid]').forEach((el) => {
        const wid = el.getAttribute('data-prio-wid');
        if (wid) {
          el.addEventListener('click', () => {
            if (this._hass) {
              this._call('cave_ia', 'load_wine_card', { wine_id: wid });
            }
          });
        }
      });
    });

    const hasLocalAdvice = Boolean(
      this._localAccordSommelier || this._localConseilAchat || this._localOpportuniteAchat
    );
    if (!ent && !hasLocalAdvice) {
      if (pairingBox) pairingBox.innerHTML = '';
      if (auditBox) auditBox.innerHTML = '';
      if (oppBox) oppBox.innerHTML = '';
      return;
    }

    if (this._pendingAiAction === 'pairing' && pairingBox) {
      pairingBox.innerHTML = '<div style="color:var(--accent); font-size:13px;">🧠 Recherche d\'accord mets-vins en cours...</div>';
    } else if (this._pendingAiAction === 'audit' && auditBox) {
      auditBox.innerHTML = '<div style="color:var(--accent); font-size:13px;">🧠 Audit de cave en cours...</div>';
    } else if (this._pendingAiAction === 'opp' && oppBox) {
      oppBox.innerHTML = '<div style="color:var(--accent); font-size:13px;">🧠 Analyse d\'opportunité en cours...</div>';
    } else if (attrs.en_cours) {
      if (pairingBox && !this._localAccordSommelier) {
        pairingBox.innerHTML = '<div style="color:var(--accent); font-size:13px;">🧠 Traitement Sommelier Gemini en cours...</div>';
      }
      return;
    }

    if (attrs.erreur) {
      const targetBox = this._pendingAiAction === 'audit'
        ? auditBox
        : (this._pendingAiAction === 'opp' ? oppBox : pairingBox);
      if (targetBox) {
        targetBox.innerHTML = html`<div style="color:var(--danger); font-size:13px;">❌ ${attrs.erreur}</div>`.v;
      }
      return;
    }

    const buy = (attrs.conseil_achat && Object.keys(attrs.conseil_achat).length)
      ? attrs.conseil_achat
      : (this._localConseilAchat || {});
    const pairing = (attrs.accord_sommelier && Object.keys(attrs.accord_sommelier).length)
      ? attrs.accord_sommelier
      : (this._localAccordSommelier || {});
    const opp = (attrs.opportunite_achat && Object.keys(attrs.opportunite_achat).length)
      ? attrs.opportunite_achat
      : (this._localOpportuniteAchat || {});

    if (pairingBox && this._pendingAiAction !== 'pairing') {
      const pairingText = pairing.justification || pairing.reponse_texte || 'Indiquez un plat et cliquez sur « Trouver un accord IA ».';
      pairingBox.innerHTML = html`
        <div class="prio-item">
          <div style="font-size:13px; font-weight:700; color:var(--text-main);">${pairing.vin_recommande || 'En attente de demande'} ${pairing.position ? html`<span class="pill">Case : ${pairing.position}</span>` : ''}</div>
          <div style="font-size:12px; margin-top:4px;">Service / Carafe : ${pairing.temperature_service || pairing.carafer || '-'}</div>
          <div style="font-size:12px; margin-top:4px; color:var(--text-muted);">${pairingText}</div>
        </div>
      `.v;
    }

    if (auditBox && this._pendingAiAction !== 'audit') {
      const achatsLines = buy.achats_texte
        ? String(buy.achats_texte).split('\n').map((l) => l.trim()).filter(Boolean)
        : (Array.isArray(buy.suggestions_achat) ? buy.suggestions_achat : []);
      const suggestionsHtml = achatsLines.length
        ? html`<ul style="margin:6px 0 0 18px; padding:0; font-size:12px;">${achatsLines.map((x) => html`<li>${x}</li>`)}</ul>`
        : '';
      auditBox.innerHTML = html`
        <div class="prio-item">
          <div style="font-weight:700; color:var(--text-main);">Statut <span class="pill green">${buy.opportunite || 'Prêt'}</span></div>
          <div style="font-size:12px; margin-top:4px; color:var(--text-muted);">${buy.analyse || 'Lancez « Analyser stratégie achat » pour l’audit des 5 vins.'}</div>
          ${suggestionsHtml}
        </div>
      `.v;
    }

    if (oppBox && this._pendingAiAction !== 'opp') {
      if (opp.verdict || opp.prix_conseille || opp.millesime_vise || opp.vin_convoite) {
        oppBox.innerHTML = html`
          <div class="prio-item">
            <div style="font-weight:700; color:var(--text-main);">${opp.vin_convoite || 'Vin évalué'}</div>
            <div style="font-size:12px; margin-top:4px;"><strong>Ressemblance :</strong> ${opp.ressemblance || '-'}</div>
            <div style="font-size:12px; margin-top:3px;"><strong>Analyse :</strong> ${opp.pertinence || '-'}</div>
            <div style="font-size:12px; margin-top:3px;"><strong>Prix conseillé :</strong> ${opp.prix_conseille || '-'}</div>
            <div style="font-size:12px; margin-top:3px;"><strong>Millésime à viser :</strong> ${opp.millesime_vise || '-'}</div>
            <div style="font-size:12px; margin-top:4px;"><strong>Verdict :</strong> ${opp.verdict || '-'}</div>
          </div>
        `.v;
      } else {
        oppBox.innerHTML = html`
          <div class="prio-item">
            <div style="font-size:12px; color:var(--text-muted);">Saisissez un vin convoité et cliquez sur « Évaluer l'opportunité ».</div>
          </div>
        `.v;
      }
    }
  }
}

if (!customElements.get('cave-ia-panel')) {
  customElements.define('cave-ia-panel', CaveIaPanel);
}