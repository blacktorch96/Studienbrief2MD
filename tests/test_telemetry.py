"""Zeit- und Speicherangaben im Konvertierungs-Log."""

from types import SimpleNamespace

from PIL import Image

import image_describe
from image_describe import VisionConfig, describe_images_in_markdown
from telemetry import memory_text, took


def test_took_nennt_nur_laengere_zeiten():
    assert took(0.2) == "" and took(12.4) == " [12 s]"


def test_speicherangabe_nennt_prozess_und_freien_speicher():
    text = memory_text()
    assert text == "" or ("Prozess" in text and "System frei" in text and "GB" in text)


def test_bildstufe_schreibt_zeit_und_speicher_ins_log(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(image_describe, "MEMORY_LOG_EVERY", 1)
    for i in range(2):
        Image.new("RGB", (120, 120), "white").save(tmp_path / f"{i}.png")
    md = tmp_path / "d.md"
    md.write_text("![Image](0.png)\n\n![Image](1.png)\n", encoding="utf-8")
    answer = "RELEVANZ: Lerninhalt\nTYP: Foto\nBESCHREIBUNG: x\nTEXT_IM_BILD: Wort"
    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **k: SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=answer))])
            )
        )
    )
    describe_images_in_markdown(md, VisionConfig.from_env(model="m"), client=client)
    out = capsys.readouterr().out
    assert "Bildstufe: 2 Bild(er) in " in out
    if memory_text():
        assert "Speicher nach 0 Bildern:" in out
