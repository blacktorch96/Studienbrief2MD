"""OCR-Modell: automatisch gefunden, gewählt oder bewusst abgeschaltet."""

from webapp import db, vision_settings
from webapp.vision_settings import OCR_NONE, OllamaModel, OllamaStatus, effective_ocr_model


def _status(*names: str) -> OllamaStatus:
    return OllamaStatus(host="http://x", models=[OllamaModel(n, True, 1.0) for n in names])


def _db(tmp_path):
    path = tmp_path / "lib.db"
    db.init_db(path)
    return path


def test_ohne_auswahl_wird_installiertes_ocr_modell_automatisch_genutzt(tmp_path):
    path = _db(tmp_path)
    assert effective_ocr_model(path, _status("gemma4:12b", "glm-ocr:latest")) == "glm-ocr:latest"
    assert effective_ocr_model(path, _status("gemma4:12b")) is None


def test_bewusst_kein_ocr_bleibt_aus(tmp_path):
    path = _db(tmp_path)
    db.set_setting(path, vision_settings.KEY_OCR_MODEL, OCR_NONE)
    assert effective_ocr_model(path, _status("glm-ocr:latest")) is None


def test_gewaehltes_modell_hat_vorrang_und_entfaellt_wenn_geloescht(tmp_path):
    path = _db(tmp_path)
    db.set_setting(path, vision_settings.KEY_OCR_MODEL, "deepseek-ocr:3b")
    assert effective_ocr_model(path, _status("glm-ocr:latest", "deepseek-ocr:3b")) == "deepseek-ocr:3b"
    # Das gewählte Modell wurde in Ollama gelöscht: kein stiller Wechsel, sondern kein OCR
    assert effective_ocr_model(path, _status("glm-ocr:latest")) is None
