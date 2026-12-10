from __future__ import annotations

import base64
import binascii
import json
import os
import time
import logging
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger("custom_components.cave_ia")

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_PROMPT_FIELD = 300
MAX_CAVE_LINES = 300  # références envoyées à l'IA (≈ 40 tokens chacune)
MEDIA_TMP_MAX_AGE_S = 3600


WINE_SEARCH_INSTRUCTIONS = """Agis comme un sommelier expert et analyste de données. Ta réponse doit être uniquement un dictionnaire JSON pur (sans markdown ```json).
SOURCES OBLIGATOIRES À CONSULTER ET CROISER : Vivino, CellarTracker, Robert Parker Wine Advocate, James Suckling, Jancis Robinson, Vinous (Antonio Galloni), Bettane + Desseauve, Wine-Searcher, Wine-Decider, Idealwine, Le Figaro Vin, Guide Hachette des Vins, Wine Folly.
Analyse ce vin : Nom="{nom}", Couleur="{couleur}", Année="{annee}".
CONSIGNES :
1. Note Moyenne : calcule la moyenne pondérée des critiques pro et utilisateurs. Liste les sites dans "sites consultes".
2. Prix Moyen : estime le prix médian actuel sur le marché européen (nombre entier en euros dans "valeur"). Liste les sources dans "magasins sources".
3. Profil aromatique : utilise le format "Famille (Détail) X%" (Total 100%). Familles autorisées : Fruité, floral, boisé, mineral, épicé, végétal, grillé, animal, lacté, terreux, tertiaire.
4. Accords Mets : mots-clés séparés par des virgules dans : [Viande rouge, Viande blanche, Poisson, Fruits de mer, Plats en sauce, Grillades, Fromages, Desserts chocolat, Desserts fruités, Apéritif].
STRUCTURE OBLIGATOIRE :
{
  "nom": {"valeur": "...", "confiance": "98%"},
  "annee": {"valeur": "...", "confiance": "95%"},
  "couleur": {"valeur": "Rouge|Blanc|Rosé|Effervescent", "confiance": "98%"},
  "cepages": {"valeur": "...", "confiance": "92%"},
  "note": {"valeur": ".../20 ou .../100", "sites consultes": "...", "confiance": "95%"},
  "note_moyenne": {"valeur": ".../20 ou .../100", "sites consultes": "...", "confiance": "95%"},
  "appellation": {"valeur": "...", "confiance": "95%"},
  "provenance": {"valeur": "...", "confiance": "95%"},
  "garde_conseillee": {"valeur": "...", "confiance": "90%"},
  "apogee": {"valeur": "YYYY", "confiance": "88%"},
  "prix_moyen": {"valeur": "0", "magasins sources": "...", "confiance": "90%"},
  "profil_aromatique": {"valeur": "...", "confiance": "90%"},
  "accords_mets": {"valeur": "...", "confiance": "90%"}
}"""

LABEL_SCAN_INSTRUCTIONS = """Tu es un sommelier expert et lecteur d'étiquettes de vin. Analyse cette photo d'étiquette / bouteille de vin et réponds UNIQUEMENT par un objet JSON pur (sans markdown ```json).
Extrais le nom exact du domaine/château/cuvée, la couleur probable (Rouge, Blanc, Rosé ou Effervescent) et le millésime (année) si visible.
FORMAT JSON STRICT :
{
  "nom": "...",
  "couleur": "Rouge|Blanc|Rosé|Effervescent",
  "annee": "...",
  "appellation": "...",
  "confiance": "90%"
}"""

ACCORD_METS_INSTRUCTIONS = """Agis comme un sommelier expert. Ta réponse doit être uniquement un dictionnaire JSON pur (sans markdown ```json).
MA CAVE :
{cave_resume}
ANALYSE POUR LE PLAT : "{plat}"
OBJECTIF / PRÉFÉRENCE : "{objectif}"
STRUCTURE OBLIGATOIRE :
{
  "choix": "Nom + Année",
  "position": "Indiquer ici la POSITION / emplacement trouvé dans la liste ci-dessus ou 'Non rangée'",
  "raison": "Explication détaillée",
  "service": "Carafe/Température"
}"""

AUDIT_CAVE_INSTRUCTIONS = """Agis en sommelier conseil. Analyse ma cave (Année {annee_courante}) :
{cave_resume}
CONSIGNES :
1. Analyse l'équilibre (couleurs et maturité).
2. Propose exactement 5 vins sous le seuil de {budget_max}€, avec l'intervalle de millésimes à viser pour équilibrer la cave.
3. Région prioritaire : {region_prioritaire}.
4. Objectif complémentaire : {objectif}.
FORMAT JSON OBLIGATOIRE :
{
  "bilan": "Une phrase synthétique.",
  "achats": "\n1. [Nom] ([Appellation]) - [Couleur] - [Prix] - [Nombre de bouteilles à viser] : [Utilité]\n2. [Vin 2]...\n3. [Vin 3]...\n4. [Vin 4]...\n5. [Vin 5]..."
}"""

OPPORTUNITE_ACHAT_INSTRUCTIONS = """Expert en vin, analyse ce projet d'achat : "{vin_convoite}" (Budget max / objectif : "{objectif}").
MA CAVE ACTUELLE :
{cave_resume}
MISSIONS :
1. PRIX : Estime un prix d'achat conseillé (moyenne du marché actuel).
2. MILLÉSIME : En fonction de ma cave, quel millésime de ce vin devrais-je viser ?
RÉPONSE JSON STRICTE :
{
  "ressemblance": "Vin proche en cave + pourquoi",
  "pertinence": "Doublon ou manque ? (court)",
  "prix_conseille": "X € (basé sur [source])",
  "millesime_vise": "Année + raison stratégique",
  "verdict": "ACHAT VALIDÉ ou DÉCONSEILLÉ + raison + nombre de bouteilles à viser"
}"""


class AiTaskError(RuntimeError):
    """Erreur lisible renvoyée à l'utilisateur (ai_task absent, réponse inexploitable…)."""


_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")


def _sanitize(value: Any, max_len: int = MAX_PROMPT_FIELD) -> str:
    """Nettoie une saisie avant de l'insérer dans un prompt (longueur, caractères de contrôle)."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(value if value is not None else ""))
    text = " ".join(text.split())
    return text[:max_len].replace('"', "'")


def _render_prompt(template: str, **values: Any) -> str:
    """Remplace {clé} par sa valeur en une seule passe, SANS interpréter les autres accolades
    (JSON du gabarit, accolades saisies par l'utilisateur ou présentes dans une valeur)."""
    return _PLACEHOLDER_RE.sub(lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), template)


def _unwrap(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("valeur", "")
    return str(value if value is not None else "").strip()


def _to_float(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number == number and abs(number) != float("inf") and number > 0 else default


def _fmt_budget(budget: float) -> str:
    return str(int(budget)) if float(budget).is_integer() else f"{budget:g}"


def _extract_json_block(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        for wrapper_key in ("data", "response", "result"):
            if wrapper_key in raw and isinstance(raw[wrapper_key], (dict, str)) and raw[wrapper_key]:
                nested = _extract_json_block(raw[wrapper_key])
                if nested:
                    return nested
        return raw
    txt = str(raw or "").strip()
    if not txt:
        return {}
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.MULTILINE).strip()
    for cand in (cleaned, re.sub(r",\s*([}\]])", r"\1", cleaned)):
        try:
            parsed = json.loads(cand)
            return parsed if isinstance(parsed, dict) else {"valeur": parsed}
        except ValueError:
            pass
    match = re.search(r"\{[\s\S]*\}", cleaned)
    if match:
        candidate = re.sub(r",\s*([}\]])", r"\1", match.group(0))
        try:
            parsed = json.loads(candidate)
            return parsed if isinstance(parsed, dict) else {"valeur": parsed}
        except ValueError:
            pass
    extracted: dict[str, Any] = {}
    for k, v in re.findall(r'"([a-zA-Z0-9_]+)"\s*:\s*"((?:[^"\\]|\\.)*)"', cleaned, flags=re.DOTALL):
        try:
            extracted[k] = json.loads('"' + v.replace("\n", "\\n") + '"')
        except ValueError:
            extracted[k] = v.replace("\n", " ")
    for k, v in re.findall(r'"([a-zA-Z0-9_]+)"\s*:\s*(-?\d+(?:\.\d+)?|true|false|null)', cleaned):
        extracted.setdefault(k, v)
    if extracted:
        return extracted
    return {"raw_text": cleaned}


CONFIG_DOMAIN = "cave_ia"  # clé de hass.data (gemini.py reste importable sans le paquet)
NO_AI_TASK_MESSAGE = (
    "Aucune entité « ai_task » disponible. Configurez une intégration IA (Google Generative AI, OpenAI, "
    "Anthropic…) avec une entité Tâche IA (Home Assistant ≥ 2025.8)."
)


def configured_ai_entity(hass: Any) -> str:
    """Agent IA choisi par l'utilisateur (Configuration → Agent IA). Chaîne vide = automatique."""
    data = getattr(hass, "data", None)
    if not isinstance(data, dict):
        return ""
    for store in (data.get(CONFIG_DOMAIN) or {}).values():
        if isinstance(store, dict) and store.get("ai_entity"):
            return str(store["ai_entity"])
    return ""


def _auto_pick_ai_entity(ai_tasks: list[str]) -> str | None:
    if "ai_task.google_ai_task" in ai_tasks:
        return "ai_task.google_ai_task"
    for eid in ai_tasks:
        if "google" in eid.lower() or "gemini" in eid.lower():
            return eid
    return ai_tasks[0] if ai_tasks else None


def resolve_ai_entity(hass: Any) -> tuple[str | None, str]:
    """Retourne (entity_id, message d'erreur). L'agent configuré est TOUJOURS respecté :
    s'il a disparu ou est indisponible, on signale l'erreur au lieu de basculer en silence sur un autre modèle."""
    if not hass or not getattr(hass, "states", None):
        return None, "Contexte Home Assistant indisponible."
    ai_tasks = list(hass.states.async_entity_ids("ai_task"))
    configured = configured_ai_entity(hass)
    if configured:
        if configured not in ai_tasks:
            return None, (f"L'agent IA configuré « {configured} » est introuvable. "
                          "Choisissez-en un autre dans Configuration → Agent IA.")
        state = hass.states.get(configured)
        if state is not None and state.state == "unavailable":
            return None, (f"L'agent IA configuré « {configured} » est indisponible. "
                          "Vérifiez l'intégration correspondante ou choisissez-en un autre.")
        return configured, ""
    auto = _auto_pick_ai_entity(ai_tasks)
    return (auto, "") if auto else (None, NO_AI_TASK_MESSAGE)


def _find_ai_task_entity(hass: HomeAssistant | None) -> str | None:
    return resolve_ai_entity(hass)[0]


def _decode_image_data(image_data_or_b64: str, mime_type: str = "image/jpeg") -> tuple[bytes, str]:
    raw = (image_data_or_b64 or "").strip()
    detected_mime = mime_type or "image/jpeg"
    if raw.startswith("data:") and ";base64," in raw:
        header, raw = raw.split(";base64,", 1)
        m = header[5:].split(";")[0].strip()
        if m:
            detected_mime = m
    if not detected_mime.startswith("image/"):
        raise ValueError("Le fichier fourni n'est pas une image.")
    raw = "".join(raw.split())
    if len(raw) > MAX_IMAGE_BYTES * 4 // 3 + 8:
        raise ValueError("Image trop volumineuse (8 Mo maximum).")
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as err:
        raise ValueError(f"Image invalide (base64 incorrect) : {err}") from err
    if not data:
        raise ValueError("Image vide.")
    return data, detected_mime


def _resolve_media_dir(hass: HomeAssistant) -> tuple[str, Path]:
    """Retourne (source_id, dossier_physique) pour un média local reconnu par media_source."""
    media_dirs = getattr(getattr(hass, "config", None), "media_dirs", None) or {}
    if isinstance(media_dirs, dict) and media_dirs:
        if "local" in media_dirs:
            return "local", Path(media_dirs["local"])
        first_key = next(iter(media_dirs))
        return str(first_key), Path(media_dirs[first_key])
    default_media = Path("/media")
    if default_media.is_dir():
        return "local", default_media
    return "local", Path(hass.config.path("media"))


def _write_media_image(hass: HomeAssistant, image_bytes: bytes, ext: str) -> tuple[Path, str]:
    source_key, base_dir = _resolve_media_dir(hass)
    target_dir = base_dir / "cave_ia_tmp"
    target_dir.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for old in target_dir.glob("label_*"):  # purge des restes d'un arrêt brutal
        try:
            if now - old.stat().st_mtime > MEDIA_TMP_MAX_AGE_S:
                old.unlink()
        except OSError:
            pass
    fd, raw_path = tempfile.mkstemp(dir=str(target_dir), prefix="label_", suffix=ext)
    try:
        os.write(fd, image_bytes)
    finally:
        os.close(fd)
    file_path = Path(raw_path)
    media_id = f"media-source://media_source/{source_key}/cave_ia_tmp/{file_path.name}"
    return file_path, media_id


def _remove_tmp(path: str | Path) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


async def _call_ha_ai_task(
    hass: HomeAssistant,
    task_name: str,
    instructions: str,
    image_bytes: bytes | None = None,
    mime_type: str = "image/jpeg",
) -> dict[str, Any]:
    """Appelle ai_task.generate_data. Lève AiTaskError (message lisible) en cas d'échec."""
    entity_id, problem = resolve_ai_entity(hass)
    if not entity_id:
        raise AiTaskError(problem)
    if not hass.services.has_service("ai_task", "generate_data"):
        raise AiTaskError(NO_AI_TASK_MESSAGE)

    tmp_path: Path | None = None
    service_data: dict[str, Any] = {"entity_id": entity_id, "task_name": task_name, "instructions": instructions}
    try:
        if image_bytes is not None:
            clean_mime = mime_type.split(";")[0].strip().lower() or "image/jpeg"
            ext = ".png" if "png" in clean_mime else (".webp" if "webp" in clean_mime else ".jpg")
            tmp_path, media_id = await hass.async_add_executor_job(_write_media_image, hass, image_bytes, ext)
            service_data["attachments"] = [
                {
                    "media_content_id": media_id,
                    "media_content_type": clean_mime,
                }
            ]
        _LOGGER.debug(
            "[DEBUG AI][%s] Appel ai_task.generate_data -> entity=%s | has_image=%s | instructions=%s",
            task_name,
            entity_id,
            image_bytes is not None,
            instructions,
        )
        try:
            result = await hass.services.async_call(
                "ai_task", "generate_data", service_data, blocking=True, return_response=True
            )
        except Exception as err:  # noqa: BLE001 - on re-lève avec un message exploitable
            _LOGGER.debug("[DEBUG AI][%s] Erreur appel ai_task.generate_data : %s", task_name, err)
            raise AiTaskError(f"ai_task.generate_data a échoué ({task_name}) : {err}") from err
        _LOGGER.debug(
            "[DEBUG AI][%s] Réponse brute AVANT traitement (type=%s) : %s",
            task_name,
            type(result).__name__,
            json.dumps(result, ensure_ascii=False, default=str) if isinstance(result, (dict, list)) else str(result),
        )
        if isinstance(result, dict):
            for k in ("data", "response", "result", "text", "content"):
                if k in result and result[k] not in (None, "", {}):
                    payload = result[k]
                    break
            else:
                payload = result
        else:
            payload = result
        extracted = _extract_json_block(payload)
        if not extracted and isinstance(result, dict):
            extracted = _extract_json_block(result)
        return extracted
    finally:
        if tmp_path:
            await hass.async_add_executor_job(_remove_tmp, tmp_path)


async def _run_ai(hass: HomeAssistant | None, task_name: str, instructions: str, **kw: Any) -> dict[str, Any]:
    if hass is None:
        raise AiTaskError("Contexte Home Assistant indisponible.")
    parsed = await _call_ha_ai_task(hass, task_name, instructions, **kw)
    if not isinstance(parsed, dict) or not parsed:
        raise AiTaskError("Aucune réponse exploitable de ai_task.")
    return parsed


def _safe_stock(item: dict[str, Any]) -> int:
    try:
        return int(float(item.get("nombre_bouteilles", item.get("stock", 0)) or 0))
    except (TypeError, ValueError):
        return 0


def _format_cave_lines(inventory: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for item in inventory:
        try:
            stock = int(float(item.get("nombre_bouteilles", item.get("stock", 0)) or 0))
        except (TypeError, ValueError):
            continue
        if stock <= 0:
            continue
        slots = [str(s) for s in (item.get("emplacements") or [])]
        pos_str = ", ".join(slots) if slots else "Non rangée"
        lines.append(
            f"- {_sanitize(item.get('nom', ''))} ({_sanitize(item.get('annee', '-'), 10)}), "
            f"{_sanitize(item.get('appellation', '-'))}, {_sanitize(item.get('couleur', '-'), 30)}, "
            f"Apogée: {_sanitize(item.get('apogee', '-'), 40)}, Nombre de bouteilles {stock}, POSITION: {pos_str}"
        )
        if len(lines) >= MAX_CAVE_LINES:
            break
    total = sum(1 for it in inventory if _safe_stock(it) > 0)
    if total > len(lines):
        lines.append(f"- (… {total - len(lines)} autre(s) référence(s) non listée(s) pour limiter la taille du prompt)")
    return "\n".join(lines) if lines else "- Aucune bouteille en stock"


_FICHE_KEYS = (
    "nom", "annee", "couleur", "cepages", "note", "note_moyenne", "appellation", "provenance",
    "garde_conseillee", "apogee", "prix_moyen", "profil_aromatique", "accords_mets",
)


def _normalize_fiche(parsed: dict[str, Any]) -> dict[str, Any]:
    """Force la forme {"valeur": ..., "confiance": ...} même si l'IA renvoie une simple chaîne."""
    fiche: dict[str, Any] = {k: v for k, v in parsed.items() if k not in _FICHE_KEYS}
    for key in _FICHE_KEYS:
        if key not in parsed:
            continue
        val = parsed[key]
        if isinstance(val, dict):
            fiche[key] = {**val, "valeur": _unwrap(val)}
        else:
            fiche[key] = {"valeur": _unwrap(val), "confiance": "?"}
    return fiche


async def scan_label_with_gemini(
    hass: HomeAssistant | None,
    image_data_or_b64: str,
    mime_type: str = "image/jpeg",
) -> dict[str, Any]:
    img_bytes, resolved_mime = _decode_image_data(image_data_or_b64, mime_type)
    parsed = await _run_ai(
        hass, "scan etiquette vin", LABEL_SCAN_INSTRUCTIONS, image_bytes=img_bytes, mime_type=resolved_mime
    )
    if set(parsed) <= {"raw_text"}:
        raise AiTaskError("Étiquette non reconnue : la réponse de l'IA n'est pas exploitable.")
    return {
        "nom": _unwrap(parsed.get("nom")),
        "couleur": _unwrap(parsed.get("couleur")),
        "annee": _unwrap(parsed.get("annee")),
        "appellation": _unwrap(parsed.get("appellation")),
        "confiance": _unwrap(parsed.get("confiance")) or "90%",
    }


async def fetch_wine_from_gemini(
    nom: str,
    couleur: str = "",
    annee: str = "",
    hass: HomeAssistant | None = None,
) -> dict[str, Any]:
    prompt = _render_prompt(
        WINE_SEARCH_INSTRUCTIONS,
        nom=_sanitize(nom),
        couleur=_sanitize(couleur, 30) or "Non précisée",
        annee=_sanitize(annee, 10) or "Non précisée",
    )
    parsed = await _run_ai(hass, "infos vin", prompt)
    if not any(k in parsed for k in _FICHE_KEYS):
        raw_txt = _unwrap(parsed.get("raw_text"))
        if raw_txt:
            parsed = {
                "nom": nom,
                "couleur": couleur or "Rouge",
                "annee": str(annee),
                "commentaire_degustation": raw_txt,
                "incomplet": True,
            }
        elif isinstance(parsed, dict) and parsed:
            parsed = {"nom": nom, "couleur": couleur or "Rouge", "annee": str(annee), **parsed}
        else:
            raise AiTaskError("Réponse de l'IA non exploitable (aucune donnée de fiche).")
    fiche = _normalize_fiche(parsed)
    fiche.setdefault("nom", {"valeur": nom, "confiance": "95%"})
    fiche.setdefault("annee", {"valeur": str(annee), "confiance": "95%"})
    fiche.setdefault("couleur", {"valeur": couleur or "Rouge", "confiance": "95%"})
    if "note" not in fiche and "note_moyenne" in fiche:
        fiche["note"] = fiche["note_moyenne"]
    elif "note_moyenne" not in fiche and "note" in fiche:
        fiche["note_moyenne"] = fiche["note"]
    return fiche


async def fetch_food_pairing_from_gemini(
    hass: HomeAssistant | None,
    inventory: list[dict[str, Any]],
    plat: str,
    objectif: str = "",
) -> dict[str, Any]:
    prompt = _render_prompt(
        ACCORD_METS_INSTRUCTIONS,
        cave_resume=_format_cave_lines(inventory),
        plat=_sanitize(plat) or "Repas gastronomique",
        objectif=_sanitize(objectif) or "Meilleur accord avec les bouteilles en cave",
    )
    parsed = await _run_ai(hass, "accord mets vins", prompt)

    raw_txt = _unwrap(parsed.get("raw_text") or parsed.get("text") or parsed.get("speech"))
    choix = _unwrap(
        parsed.get("choix")
        or parsed.get("vin_recommande")
        or parsed.get("vin")
        or parsed.get("nom")
        or parsed.get("recommandation")
    )
    position = _unwrap(parsed.get("position") or parsed.get("emplacement") or parsed.get("case"))
    raison = _unwrap(
        parsed.get("raison")
        or parsed.get("justification")
        or parsed.get("explication")
        or parsed.get("commentaire")
        or parsed.get("description")
    ) or raw_txt
    service = _unwrap(parsed.get("service") or parsed.get("temperature_service") or parsed.get("carafer"))
    if not choix and not raison and isinstance(parsed, dict):
        fallback_parts = [f"{k} : {_unwrap(v)}" for k, v in parsed.items() if _unwrap(v)]
        raison = " • ".join(fallback_parts)
    if not choix:
        choix = "Suggestion IA" if raison else "Accord suggéré"
    summary = choix
    if position and position.lower() not in ("inconnue", "non rangée", "none", ""):
        summary += f" (Case : {position})"
    if raison:
        summary += f" : {raison}"
    if service:
        summary += f" ({service})"
    return {"choix": choix, "position": position, "raison": raison, "service": service, "reponse_texte": summary}


async def fetch_cellar_audit_from_gemini(
    hass: HomeAssistant | None,
    inventory: list[dict[str, Any]],
    budget_max: float = 40.0,
    region_prioritaire: str = "Toutes",
    objectif: str = "",
    current_year: int | None = None,
) -> dict[str, Any]:
    budget = _to_float(budget_max, 40.0)
    prompt = _render_prompt(
        AUDIT_CAVE_INSTRUCTIONS,
        annee_courante=current_year or datetime.now().year,
        cave_resume=_format_cave_lines(inventory),
        budget_max=_fmt_budget(budget),
        region_prioritaire=_sanitize(region_prioritaire, 60) or "Toutes",
        objectif=_sanitize(objectif) or "Équilibrer couleurs et millésimes",
    )
    parsed = await _run_ai(hass, "audit express 5 vins", prompt)

    bilan = _unwrap(parsed.get("bilan"))
    achats = _unwrap(parsed.get("achats"))
    if not achats and isinstance(parsed.get("suggestions_achat"), list):
        achats = "\n".join(f"{i + 1}. {x}" for i, x in enumerate(parsed["suggestions_achat"]))
    if not bilan and not achats:
        achats = _unwrap(parsed.get("raw_text"))

    formatted = ""
    if bilan:
        formatted += f"**Bilan :** {bilan}\n"
    if achats:
        formatted += f"**Suggestions (<{_fmt_budget(budget)}€) :**\n{achats}"
    return {
        "bilan": bilan,
        "achats": achats,
        "conseils_texte": formatted.strip() or json.dumps(parsed, ensure_ascii=False),
    }


async def fetch_purchase_evaluation_from_gemini(
    hass: HomeAssistant | None,
    inventory: list[dict[str, Any]],
    vin_convoite: str,
    objectif: str = "",
) -> dict[str, Any]:
    prompt = _render_prompt(
        OPPORTUNITE_ACHAT_INSTRUCTIONS,
        vin_convoite=_sanitize(vin_convoite),
        objectif=_sanitize(objectif) or "Optimisation de la cave",
        cave_resume=_format_cave_lines(inventory),
    )
    parsed = await _run_ai(hass, "analyse_opportunite_complete", prompt)

    ressemblance = _unwrap(parsed.get("ressemblance")) or "-"
    pertinence = _unwrap(parsed.get("pertinence")) or "-"
    prix_conseille = _unwrap(parsed.get("prix_conseille")) or "-"
    millesime_vise = _unwrap(parsed.get("millesime_vise")) or "-"
    verdict = _unwrap(parsed.get("verdict")) or _unwrap(parsed.get("raw_text")) or "-"
    analyse_txt = (
        f"**🔍 Ressemblance :** {ressemblance}\n"
        f"**⚖️ Analyse :** {pertinence}\n"
        f"**💰 Prix conseillé :** {prix_conseille}\n"
        f"**📅 Millésime à viser :** {millesime_vise}\n"
        f"**🚀 Verdict :** {verdict}"
    )
    return {
        "ressemblance": ressemblance,
        "pertinence": pertinence,
        "prix_conseille": prix_conseille,
        "millesime_vise": millesime_vise,
        "verdict": verdict,
        "analyse_texte": analyse_txt,
    }


async def fetch_cellar_advice_from_gemini(
    inventory: list[dict[str, Any]],
    plat: str = "",
    objectif: str = "",
    hass: HomeAssistant | None = None,
) -> dict[str, Any]:
    year = datetime.now().year
    accord = await fetch_food_pairing_from_gemini(hass, inventory, plat, objectif)
    audit = await fetch_cellar_audit_from_gemini(hass, inventory, 40.0, "Toutes", objectif, current_year=year)
    return {
        "conseil_achat": {
            "opportunite": "Analyse stratégique",
            "titre": f"Budget / Région : {objectif or 'Équilibre cave'}",
            "analyse": audit.get("bilan", ""),
            "suggestions_achat": [line.strip() for line in (audit.get("achats") or "").splitlines() if line.strip()],
        },
        "accord_sommelier": {
            "plat": plat or "Repas",
            "vin_recommande": accord.get("choix", ""),
            "position": accord.get("position", ""),
            "temperature_service": accord.get("service", ""),
            "carafer": accord.get("service", ""),
            "justification": accord.get("raison", ""),
            "en_cave": True,
        },
    }
