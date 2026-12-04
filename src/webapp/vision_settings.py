"""Konfiguration der Bildbeschreibung in der Web-Oberfläche: installierte
Ollama-Modelle ermitteln, externes Modell verwalten, Konfiguration auflösen."""

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from image_checks import pick_ocr_model
from image_describe import VisionConfig

from . import db

DEFAULT_OLLAMA_HOST = "http://localhost:11434"
OLLAMA_TIMEOUT = 3

BACKEND_LOCAL = "local"
BACKEND_EXTERNAL = "external"

KEY_OLLAMA_HOST = "ollama_host"
KEY_LOCAL_MODEL = "vision_local_model"
KEY_OCR_MODEL = "ocr_model"
KEY_EXT_URL ="vision_ext_base_url"
KEY_EXT_MODEL = "vision_ext_model"
KEY_EXT_KEY = "vision_ext_api_key"


class VisionUnavailable(Exception):
    """Die gewählte Bildbeschreibung kann nicht genutzt werden (Meldung ist für Anwender gedacht)."""


@dataclass
class OllamaModel:
    name: str
    vision: bool
    size_gb: float


@dataclass
class OllamaStatus:
    host: str
    models: list[OllamaModel]
    error: str | None = None

    @property
    def vision_models(self) -> list[OllamaModel]:
        return [m for m in self.models if m.vision]

    def has_vision_model(self, name: str) -> bool:
        return any(m.name == name for m in self.vision_models)


def _post_json(url: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT) as resp:
        return json.loads(resp.read())


def ollama_host(db_path: Path) -> str:
    return (db.get_setting(db_path, KEY_OLLAMA_HOST) or DEFAULT_OLLAMA_HOST).rstrip("/")


def query_ollama(host: str) -> OllamaStatus:
    """Fragt die installierten Modelle samt Vision-Fähigkeit ab (Fehler landen in .error)."""
    try:
        with urllib.request.urlopen(f"{host}/api/tags", timeout=OLLAMA_TIMEOUT) as resp:
            tags = json.loads(resp.read()).get("models", [])
    except (urllib.error.URLError, OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        return OllamaStatus(host, [], f"Ollama unter {host} nicht erreichbar ({reason}).")

    models = []
    for tag in tags:
        name = tag.get("name") or tag.get("model")
        if not name:
            continue
        try:
            caps = _post_json(f"{host}/api/show", {"model": name}).get("capabilities") or []
        except (urllib.error.URLError, OSError, ValueError):
            caps = []
        models.append(OllamaModel(name, "vision" in caps, round(tag.get("size", 0) / 1e9, 1)))
    return OllamaStatus(host, sorted(models, key=lambda m: m.name.lower()))


@dataclass
class ExternalSettings:
    base_url: str
    model: str
    api_key: str

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model)


def external_settings(db_path: Path) -> ExternalSettings:
    return ExternalSettings(
        db.get_setting(db_path, KEY_EXT_URL) or "",
        db.get_setting(db_path, KEY_EXT_MODEL) or "",
        db.get_setting(db_path, KEY_EXT_KEY) or "",
    )


def local_problem(db_path: Path, status: OllamaStatus | None = None) -> str | None:
    """Meldung, wenn das als Standard gewählte Ollama-Modell nicht nutzbar ist (sonst None)."""
    model = db.get_setting(db_path, KEY_LOCAL_MODEL)
    if not model:
        return "Es ist noch kein Ollama-Modell für die Bildbeschreibung ausgewählt."
    status = status or query_ollama(ollama_host(db_path))
    if status.error:
        return status.error
    if not status.has_vision_model(model):
        return (
            f"Das ausgewählte Ollama-Modell „{model}“ ist nicht mehr vorhanden "
            "(oder hat keine Bildverarbeitung). Bitte ein neues Modell auswählen."
        )
    return None


OCR_NONE = "none"


def auto_ocr_model(status: "OllamaStatus") -> str | None:
    return pick_ocr_model([m.name for m in status.vision_models])


def effective_ocr_model(db_path: Path, status: "OllamaStatus | None" = None) -> str | None:
    """Das tatsächlich genutzte OCR-Modell: gewähltes (falls noch installiert), sonst automatisch gefundenes."""
    chosen = db.get_setting(db_path, KEY_OCR_MODEL)
    if chosen == OCR_NONE:
        return None
    status = status or query_ollama(ollama_host(db_path))
    if chosen:
        return chosen if status.has_vision_model(chosen) else None
    return auto_ocr_model(status)


def resolve_config(db_path: Path, backend: str) -> VisionConfig:
    """Baut die VisionConfig für das gewählte Backend oder wirft VisionUnavailable."""
    if backend == BACKEND_EXTERNAL:
        ext = external_settings(db_path)
        if not ext.configured:
            raise VisionUnavailable(
                "Es ist kein externes Modell konfiguriert. Bitte unter Einstellungen eintragen."
            )
        config = VisionConfig(model=ext.model, base_url=ext.base_url, api_key=ext.api_key or "none")
    else:
        problem = local_problem(db_path)
        if problem:
            raise VisionUnavailable(problem + " (Einstellungen > Bildbeschreibung)")
        config = VisionConfig(
            model=db.get_setting(db_path, KEY_LOCAL_MODEL),
            base_url=ollama_host(db_path) + "/v1",
            api_key="ollama",
        )

    # Optionales OCR-Modell: läuft immer lokal über Ollama (auch bei externem Vision-Modell).
    # Ist es nicht mehr installiert, wird der OCR-Hinweis stillschweigend übersprungen.
    # Nicht gewählt = automatisch (installiertes Modell mit "ocr" im Namen), "none" = bewusst kein OCR.
    ocr_model = effective_ocr_model(db_path)
    if ocr_model:
        config.ocr_model = ocr_model
        config.ocr_base_url = ollama_host(db_path) + "/v1"
    return config
