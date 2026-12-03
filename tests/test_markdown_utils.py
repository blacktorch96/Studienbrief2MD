from markdown_utils import (
    UNDECODED_FORMULA_MARKER,
    merge_split_tables,
    normalize_formulas,
    prefix_image_paths,
    sanitize_markdown,
    split_by_page_marker,
    used_image_paths,
)

TABLE_A = "| A | B |\n| --- | --- |\n| 1 | 2 |"
TABLE_B = "| A | B |\n| --- | --- |\n| 3 | 4 |"


def test_tabelle_mit_wiederholter_kopfzeile_wird_zusammengefuehrt():
    md = f"{TABLE_A}\n\n<!-- Seite 2 -->\n\n{TABLE_B}\n\nText"
    merged, count = merge_split_tables(md)
    assert count == 1
    assert "| 1 | 2 |\n| 3 | 4 |" in merged
    assert merged.count("| A | B |") == 1
    assert "<!-- Seite 2 -->" in merged  # Marker bleibt erhalten (hinter der Tabelle)


def test_tabellen_mit_anderer_kopfzeile_bleiben_getrennt():
    md = f"{TABLE_A}\n\n<!-- Seite 2 -->\n\n| X | Y |\n| --- | --- |\n| 3 | 4 |"
    assert merge_split_tables(md)[1] == 0


def test_formel_ziffernluecken_werden_bereinigt_geldbetraege_nicht():
    out, changed = normalize_formulas("Preis $5 und $6, aber $x ^ { 1 0 }$ und $$a = 1 2 3$$")
    assert "$5 und $6" in out
    assert "{ 10 }" in out and "a = 123" in out
    assert changed == 2


def test_formel_marker_konstante():
    assert UNDECODED_FORMULA_MARKER.startswith("<!--")


def test_seiten_marker_werden_aufgeteilt():
    pages = split_by_page_marker("kopf\n<!-- Seite 3 -->\nA\n<!-- Seite 4 -->\nB")
    assert [p for p, _ in pages] == [3, 4]
    assert pages[1][1].strip() == "B"


def test_bildpfade_praefix_und_liste():
    md = "![Alt](a/b.png)\n\nText\n\n![](c.png)"
    prefixed = prefix_image_paths(md, "chunks_md/")
    assert used_image_paths(prefixed) == ["chunks_md/a/b.png", "chunks_md/c.png"]


def test_sanitize_entfernt_roh_html_tags_nicht_den_text():
    out = sanitize_markdown("Ein <html> Beispiel\n")
    assert "<html>" not in out
    assert "html" in out
