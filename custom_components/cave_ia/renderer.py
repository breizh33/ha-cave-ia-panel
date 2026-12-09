from __future__ import annotations

import re
import unicodedata

from html import escape
from pathlib import Path
from typing import Any


def _parse_splits(raw: str | list[int] | None, max_val: int) -> list[int]:
    """Retourne les indices de séparation (entre la case N et N+1), bornés entre 1 et max_val - 1.
    Ex: '0, 9' avec max_val=10 -> [9] (0 est la paroi extérieure gauche, 9 sépare C9 et C10).
    """
    if not raw:
        return []
    if isinstance(raw, list):
        items = raw
    else:
        items = [p.strip() for p in str(raw).replace(";", ",").split(",") if p.strip()]
    splits: set[int] = set()
    for it in items:
        try:
            val = int(str(it).strip())
        except (TypeError, ValueError):
            continue
        if 1 <= val < max_val:
            splits.add(val)
    return sorted(splits)


def _build_ranges(total: int, splits: list[int]) -> list[tuple[int, int]]:
    """Découpe [1..total] en intervalles fermés (start, end) séparés APRÈS chaque index de splits."""
    ranges: list[tuple[int, int]] = []
    start = 1
    for s in splits:
        if start <= s <= total:
            ranges.append((start, s))
            start = s + 1
    if start <= total:
        ranges.append((start, total))
    return ranges


def _fv(wine: dict[str, Any], key: str) -> str:
    """Valeur texte d'un champ de fiche ({"valeur": ..} ou valeur simple, None toléré)."""
    raw = wine.get(key)
    if isinstance(raw, dict):
        raw = raw.get("valeur")
    return "" if raw is None else str(raw)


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


_CAPSULES = {
    "blanc": ("#eab308", "#fef08a", "#a16207", "Blanc"),
    "liquoreux": ("#d97706", "#fde68a", "#92400e", "Liquoreux"),
    "rose": ("#ec4899", "#fbcfe8", "#9d174d", "Rosé"),
    "bulles": ("#0284c7", "#bae6fd", "#075985", "Bulles"),
    "fortifie": ("#7c2d12", "#fdba74", "#431407", "Fortifié"),
    "rouge": ("#991b1b", "#fca5a5", "#7f1d1d", "Rouge"),
}


def _wine_capsule_style(couleur: str) -> tuple[str, str, str, str]:
    return _CAPSULES[color_family(couleur)]


def build_cellar_html(
    render_data: dict[str, Any],
    rows: int,
    cols: int,
    shelves_h_raw: str,
    shelves_v_raw: str,
    dark_mode: bool = False,
) -> str:
    """Construit la page HTML du casier (servie via srcdoc dans le panel, jamais publiée)."""
    splits_h = _parse_splits(shelves_h_raw, rows)
    splits_v = _parse_splits(shelves_v_raw, cols)

    row_ranges = _build_ranges(rows, splits_h)
    col_ranges = _build_ranges(cols, splits_v)

    vins = render_data["vins"]
    slots = render_data["slots"]

    # Chaque compartiment a exactement la largeur de son bloc de colonnes (ex: 9 colonnes puis 1 colonne)
    col_tracks = " ".join(f"minmax({(c_end - c_start + 1) * 36}px, {c_end - c_start + 1}fr)" for c_start, c_end in col_ranges)

    comp_html: list[str] = []
    for r_start, r_end in row_ranges:
        for c_start, c_end in col_ranges:
            sub_cols = c_end - c_start + 1
            bottles_html: list[str] = []
            for r in range(r_start, r_end + 1):
                for c in range(c_start, c_end + 1):
                    slot_id = f"R{r}C{c}"
                    wid = slots.get(slot_id)
                    if wid and wid in vins and isinstance(vins[wid], dict):
                        w = vins[wid]
                        nom_val = _fv(w, "nom")
                        annee_val = _fv(w, "annee")
                        couleur_val = _fv(w, "couleur")
                        core, rim, shadow, _ = _wine_capsule_style(couleur_val)
                        short_year = annee_val[-2:] if annee_val.isdigit() and len(annee_val) == 4 else annee_val[:4]
                        title = escape(f"{slot_id} — {nom_val} ({annee_val}) [{couleur_val}]")
                        bottles_html.append(
                            f'<div class="bottle-cell occupied" data-slot="{slot_id}" data-wid="{escape(str(wid))}" title="{title}">'
                            f'  <div class="bottle-disc" style="background:radial-gradient(circle at 35% 35%, {rim}, {core} 68%); border-color:{shadow};">'
                            f'    <span class="disc-year">{escape(short_year)}</span>'
                            f'  </div>'
                            f'  <span class="disc-code">{slot_id}</span>'
                            f'</div>'
                        )
                    else:
                        title = escape(f"{slot_id} — Emplacement vide (Clic ou Ctrl+Clic pour placer un vin)")
                        bottles_html.append(
                            f'<div class="bottle-cell empty" data-slot="{slot_id}" data-wid="" title="{title}">'
                            f'  <div class="bottle-disc empty-disc"></div>'
                            f'  <span class="disc-code">{slot_id}</span>'
                            f'</div>'
                        )

            comp_html.append(
                f'<div class="alcove" style="grid-template-columns: repeat({sub_cols}, minmax(30px, 1fr));">'
                f'{"".join(bottles_html)}'
                f'</div>'
            )

    theme_class = "dark" if dark_mode else "light"
    html = f"""<!DOCTYPE html>
<html lang="fr" class="{theme_class}">
<head>
<meta charset="utf-8">
<style>
  :root {{
    --bg-outer: #f4f1ea;
    --wall-bg: #e7e1d5;
    --wall-border: #c5bba8;
    --alcove-bg: #d9d1c2;
    --alcove-inner-shadow: inset 0 4px 10px rgba(45, 38, 28, 0.16);
    --text-code: #6b6356;
    --empty-ring: #b8ae9c;
    --empty-fill: rgba(255, 255, 255, 0.45);
  }}
  html.dark {{
    --bg-outer: #141414;
    --wall-bg: #262320;
    --wall-border: #4a4238;
    --alcove-bg: #181614;
    --alcove-inner-shadow: inset 0 4px 12px rgba(0, 0, 0, 0.65);
    --text-code: #9ca3af;
    --empty-ring: #524a40;
    --empty-fill: rgba(255, 255, 255, 0.04);
  }}
  body {{
    margin: 0;
    padding: 10px;
    background: var(--bg-outer);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    user-select: none;
    transition: background 0.2s ease;
    overflow-x: auto;
  }}
  .cellar-frame {{
    display: grid;
    grid-template-columns: {col_tracks};
    gap: 10px;
    padding: 10px;
    background: var(--wall-bg);
    border: 5px solid var(--wall-border);
    border-radius: 16px;
    box-shadow: inset 0 2px 6px rgba(0,0,0,0.08);
    min-width: max-content;
  }}
  .alcove {{
    display: grid;
    gap: 6px 4px;
    padding: 10px 6px 8px 6px;
    background: var(--alcove-bg);
    border: 3px solid var(--wall-border);
    border-radius: 18px 18px 8px 8px;
    box-shadow: var(--alcove-inner-shadow);
    align-items: center;
    justify-items: center;
  }}
  .bottle-cell {{
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    padding: 2px;
    border-radius: 8px;
    transition: transform 0.12s ease;
  }}
  .bottle-cell:hover {{
    transform: scale(1.12);
  }}
  .bottle-disc {{
    width: 28px;
    height: 28px;
    border-radius: 50%;
    border: 2px solid;
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 2px 4px rgba(0, 0, 0, 0.28);
    box-sizing: border-box;
  }}
  .empty-disc {{
    background: var(--empty-fill);
    border: 1.5px dashed var(--empty-ring);
    box-shadow: none;
  }}
  .disc-year {{
    font-size: 9px;
    font-weight: 800;
    color: #ffffff;
    text-shadow: 0 1px 2px rgba(0, 0, 0, 0.75);
    letter-spacing: -0.02em;
  }}
  .disc-code {{
    font-size: 8.5px;
    font-weight: 600;
    color: var(--text-code);
    margin-top: 2px;
  }}
  .bottle-cell.selected .bottle-disc {{
    outline: 3px solid #0284c7;
    outline-offset: 2px;
    background: #bae6fd !important;
    border-color: #0284c7 !important;
  }}
</style>
</head>
<body>
  <div class="cellar-frame" id="grid">{"".join(comp_html)}</div>
  <script>
    const selectedEmpty = new Set();

    function notifyParent(type, payload) {{
      window.parent.postMessage({{ source: 'cave-ia-grid', type, ...payload }}, '*');
    }}

    function syncVisualSelection() {{
      document.querySelectorAll('.bottle-cell').forEach((el) => {{
        const s = el.getAttribute('data-slot');
        el.classList.toggle('selected', selectedEmpty.has(s));
      }});
    }}

    window.addEventListener('message', (ev) => {{
      if (!ev.data || ev.source !== window.parent) return;
      if (ev.data.type === 'clear-selection') {{
        selectedEmpty.clear();
        syncVisualSelection();
      }} else if (ev.data.type === 'set-theme') {{
        document.documentElement.className = ev.data.dark ? 'dark' : 'light';
      }}
    }});

    document.getElementById('grid').addEventListener('click', (e) => {{
      const cell = e.target.closest('.bottle-cell');
      if (!cell) return;
      const slot = cell.getAttribute('data-slot');
      const wid = cell.getAttribute('data-wid');
      const multi = e.ctrlKey || e.metaKey;

      if (wid) {{
        selectedEmpty.clear();
        syncVisualSelection();
        notifyParent('occupied-click', {{ slot, wine_id: wid }});
      }} else {{
        if (multi) {{
          if (selectedEmpty.has(slot)) {{
            selectedEmpty.delete(slot);
          }} else {{
            selectedEmpty.add(slot);
          }}
        }} else {{
          selectedEmpty.clear();
          selectedEmpty.add(slot);
        }}
        syncVisualSelection();
        notifyParent('empty-click', {{
          slot,
          slots: Array.from(selectedEmpty),
          multi
        }});
      }}
    }});
  </script>
</body>
</html>
"""
    return html


def render_cellar_html(
    output_path: Path,
    render_data: dict[str, Any],
    rows: int,
    cols: int,
    shelves_h_raw: str,
    shelves_v_raw: str,
    dark_mode: bool = False,
) -> None:
    """Écrit le HTML dans un fichier (utilitaire de debug ; l'intégration n'écrit plus dans /config/www)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        build_cellar_html(render_data, rows, cols, shelves_h_raw, shelves_v_raw, dark_mode), encoding="utf-8"
    )
