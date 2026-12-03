from converter import _put_captions_into_alt_text, looks_scanned, pdf_chars_per_page
from quality import build_quality, count_tables, facts, load_quality, pages_without_text, problems, write_quality

MD = """# Doc

<!-- Seite 1 -->

Dies ist ein ausreichend langer Absatz mit echtem Inhalt.

| A | B |
| --- | --- |
| 1 | 2 |

<!-- Seite 2 -->

![Image](a.png)

3

<!-- Seite 3 -->

Noch ein Absatz mit genug Text auf der dritten Seite.

<!-- BLOCK END: Seiten 1-3 -->
"""


def test_seiten_ohne_text_ignoriert_bilder_und_seitenzahlen():
    assert pages_without_text(MD) == [2]


def test_tabellen_werden_gezaehlt():
    assert count_tables(MD) == 1
    assert count_tables("| nur | eine |\nZeile") == 0


def test_qualitaet_roundtrip_und_hinweise(tmp_path):
    q = build_quality(
        MD, chunks_total=1, failed_chunks=0, ocr_chunks=1, table_merges=2, undecoded_formulas=0,
        audit_findings=3, audit_running_titles=1, audit_in_image=0, images=1,
    )
    assert q["pages"] == 3 and q["tables"] == 1
    write_quality(tmp_path, "doc", q)
    assert load_quality(tmp_path, "doc") == q
    assert load_quality(tmp_path, "gibtsnicht") is None
    texts = " ".join(problems(q))
    assert "Seiten ohne Text: 2" in texts and "3 Seite(n)" in texts
    assert any("OCR" in f for f in facts(q))


def test_saubere_qualitaet_hat_keine_hinweise():
    q = build_quality(
        "<!-- Seite 1 -->\n\nGenug Text für eine ganz normale Seite.", chunks_total=1, failed_chunks=0, ocr_chunks=0,
        table_merges=0, undecoded_formulas=0, audit_findings=0, audit_running_titles=0, audit_in_image=0, images=0,
    )
    assert problems(q) == []


def test_caption_wird_in_alt_text_der_reihe_nach_geschrieben():
    md = "![Image](a.png)\n\nText\n\n![Image](b.png)\n"
    out = _put_captions_into_alt_text(md, ["Abbildung 1 Erste", ""])
    assert out.splitlines()[0] == "![Abbildung 1 Erste](a.png)"
    assert "![Image](b.png)" in out
    assert _put_captions_into_alt_text(md, ["", ""]) == md


def test_scan_erkennung(text_pdf, blank_pdf):
    assert pdf_chars_per_page(text_pdf) > 40
    assert looks_scanned(blank_pdf) is True
    assert looks_scanned(text_pdf) is False
