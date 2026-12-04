"""Prüfung von Bildbeschreibungen gegen den OCR-Text, automatische OCR-Modellwahl, Qualitätshinweise."""

from image_checks import pick_ocr_model, uncertainty_reasons, unsupported_words
from image_describe import VisionConfig, describe_images_in_markdown
from quality import add_image_results, problems

OCR = (
    "BLOCK 1 VERSTEHEN\nTERMIN 1 Einführung IT-Infrastruktur\nDatenformate\nJSON, XML, CSV\n"
    "Netzwerkkomponenten\nTopologien\nBackupstrategien\nDisaster Recovery\nBusiness Continuity\nPlattform-betrieb\n"
)


def _answer(text_im_bild: str, typ: str = "Ablaufplan") -> str:
    return f"TYP: {typ}\nKERNAUSSAGE: k\nBESCHREIBUNG: b\nTEXT_IM_BILD: {text_im_bild}\nFRAGBARE_FAKTEN:\n- f"


def test_ocr_modell_wird_am_namen_erkannt():
    assert pick_ocr_model(["gemma4:12b", "qwen3.5:9b"]) is None
    assert pick_ocr_model(["gemma4:12b", "glm-ocr:latest", "deepseek-ocr:3b"]) == "deepseek-ocr:3b"  # alphabetisch stabil


def test_belegte_begriffe_auch_mit_lesefehler_und_trennstrich():
    answer = _answer("Datenformate, Netzwerkkomponenten, Plattformbetrieb, Disaster Recovery, Backupstrategien")
    missing, checked = unsupported_words(answer, OCR)
    assert missing == [] and checked >= 5
    # Ein Lesefehler im OCR-Text ("Netwerkkomponenten") gilt noch als derselbe Begriff
    assert unsupported_words(_answer("Netzwerkkomponenten"), OCR.replace("Netzwerk", "Netwerk"))[0] == []


def test_erfundene_begriffe_werden_gemeldet():
    answer = _answer("Datenformate, Ergebnisverbesserung, Prozessverbindung, Hybridkonzept, Topologien")
    reasons = uncertainty_reasons(answer, OCR)
    assert len(reasons) == 1 and "ergebnisverbesserung" in reasons[0] and "ohne Beleg" in reasons[0]


def test_einzelner_abweichender_begriff_in_langer_liste_ist_unauffaellig():
    words = ["Datenformate", "Topologien", "Backupstrategien", "Netzwerkkomponenten", "Business", "Continuity",
             "Disaster", "Recovery", "Einführung", "Infrastruktur", "Verstehen", "Termin"]
    assert uncertainty_reasons(_answer(", ".join(words) + ", Zusatzbegriff"), OCR) == []


def test_abgebrochene_ocr_und_fehlender_text_werden_gemeldet():
    assert any("OCR abgebrochen" in r for r in uncertainty_reasons(_answer("Datenformate"), OCR, ocr_complete=False))
    no_text = "TYP: Tabelle\nKERNAUSSAGE: k\nBESCHREIBUNG: b"
    assert any("kein Text" in r for r in uncertainty_reasons(no_text))
    assert uncertainty_reasons("TYP: Foto\nKERNAUSSAGE: k\nBESCHREIBUNG: b") == []  # Fotos brauchen keinen Text


def test_zu_kurzer_ocr_text_wird_nicht_verglichen():
    assert uncertainty_reasons(_answer("Ergebnisverbesserung, Prozessverbindung, Hybridkonzept"), "Kurz") == []


def test_qualitaet_nennt_unsichere_bilder_mit_seite_und_grund():
    q = {}
    add_image_results(q, 0, True, [(14, "a.png", "Begriffe ohne Beleg im OCR-Text: x")] + [(p, f"{p}.png", "r") for p in range(20, 27)])
    texts = problems(q)
    assert texts[0] == "Bildbeschreibung prüfen (Seite 14): Begriffe ohne Beleg im OCR-Text: x"
    assert "weitere Bilder" in texts[5] and "3 weitere" in texts[5]


def test_beschreibung_meldet_unsichere_bilder_im_ergebnis(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import openai
    from PIL import Image

    Image.new("RGB", (120, 120), "white").save(tmp_path / "a.png")
    md_path = tmp_path / "d.md"
    md_path.write_text("<!-- Seite 14 -->\n\n![Image](a.png)\n", encoding="utf-8")
    answer = "RELEVANZ: Lerninhalt\n" + _answer("Ergebnisverbesserung, Prozessverbindung, Hybridkonzept, Datenformate")

    # Erst antwortet das OCR-Modell, dann das Vision-Modell (beide über denselben Fake-Client)
    answers = [OCR, answer]

    def create(**kwargs):
        content = answers.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(openai, "OpenAI", lambda **kw: client)  # den OCR-Client erzeugt describe_images_in_markdown selbst

    config = VisionConfig.from_env(model="m")
    config.ocr_model = "ocr-test"
    result = describe_images_in_markdown(md_path, config, client=client)

    assert len(result.uncertain) == 1
    page, name, reason = result.uncertain[0]
    assert page == 14 and name == "a.png" and "ohne Beleg" in reason


def test_ocr_endlosschleife_mit_identischen_zeilen_wird_abgeschnitten():
    from image_describe import _cut_repetition

    text = "Block 1\nTermin 1\nTermin 2\n" + "```\n" * 40
    cut, looped = _cut_repetition(text.rstrip("\n"))
    assert looped and cut == "Block 1\nTermin 1\nTermin 2"
    assert _cut_repetition("a\nb\nb\nc") == ("a\nb\nb\nc", False)  # normale Doppelung bleibt
