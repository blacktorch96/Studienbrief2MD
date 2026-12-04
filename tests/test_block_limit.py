"""Kürzung der Beschreibungsblöcke (dichte Diagramme dürfen keine Felder verlieren) und Cache-Version."""

from image_describe import CACHE_VERSION, MAX_BLOCK_CHARS, _cut_by_old_limit, _limit_block


def test_frueher_gekuerzter_cache_wird_neu_erzeugt():
    old = {"text": "TYP: Diagramm\nBESCHREIBUNG: " + "x" * 400}
    assert _cut_by_old_limit(old) is True  # Version 1, keine Fakten: vermutlich abgeschnitten
    assert _cut_by_old_limit({**old, "v": CACHE_VERSION}) is False
    assert _cut_by_old_limit({"text": old["text"] + "\nFRAGBARE_FAKTEN:\n- a"}) is False
    assert _cut_by_old_limit({"text": "DEKORATIV"}) is False


def test_dichter_block_behaelt_alle_felder_nur_text_im_bild_wird_gekuerzt():
    block = (
        "TYP: Ablaufplan\nKERNAUSSAGE: Kern.\nBESCHREIBUNG: Beschreibung.\n"
        "TEXT_IM_BILD: " + ", ".join(f"Begriff{i}" for i in range(2000)) + "\n"
        "DATEN:\n| A | B |\n| --- | --- |\n| 1 | 2 |\nFRAGBARE_FAKTEN:\n- Fakt eins.\n- Fakt zwei."
    )
    out = _limit_block(block)
    assert len(out) <= MAX_BLOCK_CHARS
    for needed in ("KERNAUSSAGE: Kern.", "BESCHREIBUNG: Beschreibung.", "| 1 | 2 |", "- Fakt zwei."):
        assert needed in out
    assert "TEXT_IM_BILD:" in out and out.count("Begriff") < 2000 and " …" in out


def test_kurzer_block_bleibt_unveraendert():
    block = "TYP: Diagramm\nBESCHREIBUNG: x"
    assert _limit_block(block) == block
