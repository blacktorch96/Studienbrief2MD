import io
import json
from types import SimpleNamespace

from PIL import Image

from image_describe import (
    SYMBOL_PREFIX,
    VisionConfig,
    _cut_repetition,
    _extract_table,
    _find_images,
    _html_tables_to_markdown,
    _interpret_answer,
    _symbol_replacement,
    describe_images_in_markdown,
)

import pytest


def test_dekoration_und_symbol_werden_erkannt():
    assert _interpret_answer("RELEVANZ: Dekoration") == "DEKORATIV"
    assert _interpret_answer("RELEVANZ: Symbol\nSYMBOLTYP: Frage") == SYMBOL_PREFIX + "Frage"
    assert _interpret_answer("RELEVANZ: Symbol\nSYMBOLTYP: Unbekannt") == "DEKORATIV"


def test_lerninhalt_verliert_die_relevanzzeile_und_braucht_struktur():
    out = _interpret_answer("RELEVANZ: Lerninhalt\nTYP: Diagramm\nBESCHREIBUNG: Ein Balkendiagramm.")
    assert out.startswith("TYP: Diagramm")
    with pytest.raises(ValueError):
        _interpret_answer("Irgendein Text ohne Struktur")


def test_symbol_marker_wird_dem_folgenden_absatz_vorangestellt():
    lines = ["![Image](q.png)", "", "Was ist ein Gemeinkostenzuschlag?"]
    assert _symbol_replacement(lines, 0, "Frage") == []
    assert lines[2] == "**Frage:** Was ist ein Gemeinkostenzuschlag?"


def test_symbol_marker_steht_allein_vor_listen_und_entfaellt_bei_doppelung():
    assert _symbol_replacement(["![Image](q.png)", "", "- Punkt"], 0, "Frage") == ["**Frage:**"]
    assert _symbol_replacement(["![Image](q.png)", "", "Frage 3: Was ist ...?"], 0, "Frage") == []


def test_tabelle_nur_bei_typ_tabelle_und_normalisiert():
    desc = "TYP: Tabelle\nBESCHREIBUNG: x\nDATEN:\n| a | b |\n| :--- | ---: |\n| 1 | 2 |\n| 3 |"
    assert _extract_table(desc).splitlines()[-1] == "| 3 |  |"
    assert _extract_table("TYP: Diagramm\nDATEN:\n| a | b |\n| 1 | 2 |") == ""


def test_html_tabelle_aus_ocr_wird_markdown_mit_aufgeloesten_spans():
    html = "<table><tr><th colspan='2'>Kopf</th></tr><tr><td>1</td><td>2</td></tr></table>"
    md = _html_tables_to_markdown(html)
    assert "| Kopf | Kopf |" in md and "| 1 | 2 |" in md


def test_ocr_wiederholungsschleife_wird_abgeschnitten():
    block = "| Komponente | Betreiber |\n| --- | --- |\n| 1 | 2 |\n"
    text, looped = _cut_repetition(block * 6)
    assert looped and text.count("| 1 | 2 |") < 6
    assert _cut_repetition(block)[1] is False


def test_docling_caption_im_alt_text_hat_vorrang_vor_nachbarzeilen():
    lines = ["Abbildung 9.9 Falsche Nachbarzeile", "", "![Abbildung 1.2 Kostenstellenplan](x.png)"]
    ref = _find_images(lines)[0]
    assert ref.caption_label == "Abbildung 1.2"
    assert "Kostenstellenplan" in ref.caption_text


def test_generischer_alt_text_faellt_auf_nachbarzeilen_zurueck():
    lines = ["![Image](x.png)", "", "Abbildung 3 Ablauf"]
    assert _find_images(lines)[0].caption_label == "Abbildung 3"


class FakeClient:
    """Ersetzt den OpenAI-Client: liefert je Aufruf die nächste Antwort."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls += 1
        content = self.answers.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def _png(path, size=(120, 120), color="white"):
    Image.new("RGB", size, color).save(path)


def test_beschreibung_ende_zu_ende_mit_relevanz_symbol_cache_und_fehler(tmp_path):
    doc = tmp_path
    (doc / "chunks_md").mkdir()
    _png(doc / "chunks_md" / "a.png", color="red")
    _png(doc / "chunks_md" / "b.png", color="blue")
    _png(doc / "chunks_md" / "c.png", color="green")
    _png(doc / "chunks_md" / "tiny.png", size=(10, 10))
    md_path = doc / "doc.md"
    md_path.write_text(
        "# Doc\n\n<!-- Seite 1 -->\n\n![Image](chunks_md/a.png)\n\n![Image](chunks_md/b.png)\n\n"
        "Was ist Marge?\n\n![Image](chunks_md/c.png)\n\n![Image](chunks_md/tiny.png)\n",
        encoding="utf-8",
    )
    client = FakeClient(
        [
            "RELEVANZ: Lerninhalt\nTYP: Diagramm\nBESCHREIBUNG: Ein rotes Diagramm.",
            "RELEVANZ: Symbol\nSYMBOLTYP: Frage",
            "RELEVANZ: Dekoration",
        ]
    )
    config = VisionConfig.from_env(model="test-modell", base_url="http://localhost:11434/v1")
    result = describe_images_in_markdown(md_path, config, client=client)

    out = md_path.read_text(encoding="utf-8")
    assert result.described == 1 and result.symbols == 1 and result.decorative == 2 and not result.failed
    assert "Quelle: a.png" in out and "Ein rotes Diagramm." in out
    assert "**Frage:** Was ist Marge?" in out
    assert "![Image]" not in out
    assert client.calls == 3  # das winzige Bild geht gar nicht erst an das Modell

    cache = json.loads((doc / "doc.image_descriptions.json").read_text(encoding="utf-8"))
    assert len(cache) == 3


def test_modellfehler_wird_als_fehlgeschlagen_markiert_und_bild_bleibt(tmp_path):
    (tmp_path / "x.png").write_bytes(b"")
    _png(tmp_path / "ok.png")
    md_path = tmp_path / "d.md"
    md_path.write_text("![Image](x.png)\n\n![Image](ok.png)\n", encoding="utf-8")
    client = FakeClient(["Antwort ohne Struktur"])
    result = describe_images_in_markdown(md_path, VisionConfig.from_env(model="m"), client=client)
    assert len(result.failed) == 2
    assert "![Image](ok.png)" in md_path.read_text(encoding="utf-8")


def test_fortschritt_wird_pro_bild_gemeldet(tmp_path):
    _png(tmp_path / "a.png")
    md_path = tmp_path / "d.md"
    md_path.write_text("![Image](a.png)\n", encoding="utf-8")
    seen = []
    describe_images_in_markdown(
        md_path,
        VisionConfig.from_env(model="m"),
        client=FakeClient(["RELEVANZ: Dekoration"]),
        progress=lambda done, total, label: seen.append((done, total, label)),
    )
    assert seen == [(0, 1, "Bild 1/1")]


def test_lange_tabelle_wird_vollstaendig_uebernommen_obwohl_der_textblock_gekuerzt_wird(tmp_path):
    rows = [f"| Zeile {i} | " + "Beschreibung mit langem Text " * 3 + f"| Ziel {i} |" for i in range(1, 9)]
    answer = (
        "RELEVANZ: Lerninhalt\nTYP: Tabelle\nBESCHREIBUNG: Eine lange Tabelle.\n"
        "TEXT_IM_BILD: " + "Wort " * 150 + "\nDATEN:\n| A | B | C |\n| --- | --- | --- |\n" + "\n".join(rows)
    )
    _png(tmp_path / "t.png")
    md_path = tmp_path / "d.md"
    md_path.write_text("<!-- Seite 3 -->\n\n![Image](t.png)\n", encoding="utf-8")
    result = describe_images_in_markdown(md_path, VisionConfig.from_env(model="m"), client=FakeClient([answer]))
    out = md_path.read_text(encoding="utf-8")
    assert result.tables == 1
    assert all(f"| Zeile {i} |" in out for i in range(1, 9))


def test_frueher_gekuerzter_tabellen_cache_wird_neu_erzeugt():
    from image_describe import MAX_BLOCK_CHARS, _cut_by_old_limit

    cut = "TYP: Tabelle\nBESCHREIBUNG: x\nDATEN:\n| a | b |\n" + "x" * MAX_BLOCK_CHARS
    assert _cut_by_old_limit(cut) is True
    assert _cut_by_old_limit(cut + "\nFRAGBARE_FAKTEN:\n- a") is False
    assert _cut_by_old_limit("TYP: Diagramm\n" + "x" * MAX_BLOCK_CHARS) is False
