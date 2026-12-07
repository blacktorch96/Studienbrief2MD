"""Zweiter Versuch in Kacheln für unsichere Beschreibungen großer Bilder."""

import json
from types import SimpleNamespace

from PIL import Image

from image_describe import MAX_TILES, VisionConfig, _merge_tile_texts, _tile_boxes, describe_images_in_markdown

OVERVIEW = "RELEVANZ: Lerninhalt\nTYP: Diagramm\nKERNAUSSAGE: Ein Plan.\nBESCHREIBUNG: Ein breiter Plan."


class TileClient:
    """Unterscheidet Gesamtbild- und Kachelaufrufe am System-Prompt."""

    def __init__(self, overview, tiles):
        self.overview = overview
        self.tiles = list(tiles)
        self.overview_calls = 0
        self.tile_calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        system = kwargs["messages"][0]["content"]
        if "Ausschnitt" in system:
            self.tile_calls += 1
            content = self.tiles.pop(0) if self.tiles else ""
        else:
            self.overview_calls += 1
            content = self.overview
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def _doc(tmp_path, size):
    Image.new("RGB", size, "white").save(tmp_path / "plan.png")
    md_path = tmp_path / "d.md"
    md_path.write_text("<!-- Seite 2 -->\n\n![Image](plan.png)\n", encoding="utf-8")
    return md_path


def test_kachelung_nur_bei_grossen_bildern_und_hoechstens_sechs_kacheln():
    assert _tile_boxes(1000, 800) == []
    assert _tile_boxes(1200, 1200) == []  # nicht größer als die Mindestkante
    boxes = _tile_boxes(2400, 1000)
    assert len(boxes) == 3 and boxes[0][0] == 0 and boxes[-1][2] == 2400
    assert boxes[0][2] > boxes[1][0]  # Überlappung
    assert len(_tile_boxes(9000, 9000)) <= MAX_TILES


def test_kachel_texte_werden_ohne_dubletten_zusammengefuehrt():
    text, data = _merge_tile_texts(
        [
            "TEXT_IM_BILD: Start, Prüfen\nDATEN:\n| A | B |\n| --- | --- |\n| 1 | 2 |",
            "TEXT_IM_BILD: Prüfen, Ende\nDATEN:\n| A | B |\n| --- | --- |\n| 3 | 4 |",
        ]
    )
    assert text == "Start, Prüfen, Ende"
    assert data == ["| A | B |", "| --- | --- |", "| 1 | 2 |", "| 3 | 4 |"]


def test_unsichere_beschreibung_wird_in_kacheln_wiederholt_und_gecacht(tmp_path):
    md_path = _doc(tmp_path, (2400, 1000))
    client = TileClient(
        OVERVIEW + "\nFRAGBARE_FAKTEN:\n- Ein Plan",  # Typ Diagramm ohne Text = unsicher
        ["TEXT_IM_BILD: Anforderungen, Entwurf", "TEXT_IM_BILD: Entwurf, Implementierung", "TEXT_IM_BILD: Test, Betrieb"],
    )
    config = VisionConfig.from_env(model="m")
    result = describe_images_in_markdown(md_path, config, client=client)

    out = md_path.read_text(encoding="utf-8")
    assert client.tile_calls == 3 and client.overview_calls == 1
    assert result.tiled == ["plan.png"] and not result.uncertain
    assert "TEXT_IM_BILD: Anforderungen, Entwurf, Implementierung, Test, Betrieb" in out
    assert "KERNAUSSAGE: Ein Plan." in out and "- Ein Plan" in out  # Gesamtansicht bleibt erhalten
    assert out.index("TEXT_IM_BILD") < out.index("FRAGBARE_FAKTEN")

    cache = json.loads((tmp_path / "d.image_descriptions.json").read_text(encoding="utf-8"))
    assert next(iter(cache.values()))["tiles"] == 3

    again = describe_images_in_markdown(md_path.parent / "d.md", config, client=client)  # Cache: keine neuen Aufrufe
    assert client.tile_calls == 3 and client.overview_calls == 1 and again.tiled == []


def test_ohne_verbesserung_bleibt_die_beschreibung_und_der_versuch_wird_nur_einmal_gemacht(tmp_path):
    md_path = _doc(tmp_path, (2400, 1000))
    client = TileClient(OVERVIEW, [])  # Kacheln liefern nichts Brauchbares
    config = VisionConfig.from_env(model="m")
    result = describe_images_in_markdown(md_path, config, client=client)

    assert client.tile_calls == 3 and result.tiled == [] and len(result.uncertain) == 1
    assert "Ein breiter Plan." in md_path.read_text(encoding="utf-8")
    cache = json.loads((tmp_path / "d.image_descriptions.json").read_text(encoding="utf-8"))
    assert next(iter(cache.values()))["tiles"] == 0

    describe_images_in_markdown(md_path, config, client=client)
    assert client.tile_calls == 3  # kein zweiter Versuch


def test_kein_zweiter_versuch_bei_kleinem_bild_oder_abgeschaltet(tmp_path):
    small = tmp_path / "klein"
    small.mkdir()
    client = TileClient(OVERVIEW, ["TEXT_IM_BILD: Wort"] * 6)
    describe_images_in_markdown(_doc(small, (1000, 800)), VisionConfig.from_env(model="m"), client=client)
    assert client.tile_calls == 0

    big = tmp_path / "gross"
    big.mkdir()
    off = VisionConfig.from_env(model="m")
    off.tile_retry = False
    describe_images_in_markdown(_doc(big, (2400, 1000)), off, client=client)
    assert client.tile_calls == 0
