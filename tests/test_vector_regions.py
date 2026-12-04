"""Grafikbereiche ohne Text und Bild: ein farbiger Block aus Vektorflächen (wie eine aus Excel eingefügte Tabelle)."""

from pathlib import Path

from conftest import make_text_pdf
from converter import _insert_vector_images
from vector_regions import find_regions, save_crops


def _pdf_with_boxes(path: Path, with_text_inside: bool = False) -> Path:
    """Seite mit Titeltext und einem Block aus vier gefüllten Zeilen (reine Vektorflächen)."""
    make_text_pdf(path, ["Ueberschrift der Folie"])
    data = path.read_bytes()
    rows = "".join(f"0.25 0.55 0.5 rg 72 {500 - i * 40} 400 30 re f\n" for i in range(4))
    inside = "BT /F1 12 Tf 80 512 Td (4.2 ERP-Anbieter auswaehlen) Tj ET\n" if with_text_inside else ""
    content = f"{rows}{inside}BT /F1 14 Tf 72 720 Td (Ueberschrift der Folie) Tj ET".encode("latin-1")
    # Inhaltsstrom der erzeugten Mini-PDF ersetzen (Länge anpassen)
    old_start = data.index(b"<< /Length")
    old_end = data.index(b"endstream") + len(b"endstream")
    new = b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"
    path.write_bytes(data[:old_start] + new + data[old_end:])  # xref wird von pdfium/pdfplumber repariert
    return path


def test_vektorflaeche_ohne_text_wird_als_region_gefunden(tmp_path):
    pdf = _pdf_with_boxes(tmp_path / "v.pdf")
    regions = find_regions(pdf)
    assert len(regions) == 1 and regions[0].page == 1
    l, t, r, b = regions[0].box
    assert r - l > 350 and b - t > 100
    saved = save_crops(pdf, regions, tmp_path / "out")
    assert saved[1][0].name == "vector_p001_1.png" and saved[1][0].exists()


def test_farbbalken_mit_text_ist_keine_grafik(tmp_path):
    """Hervorgehobene Zeile eines Inhaltsverzeichnisses: Fläche mit mehreren Textwörtern -> kein Fund."""
    pdf = _pdf_with_boxes(tmp_path / "v.pdf", with_text_inside=True)
    assert find_regions(pdf) == []


def test_seite_nur_mit_text_hat_keine_region(text_pdf):
    assert find_regions(text_pdf) == []


def test_bereich_der_als_docling_bild_bekannt_ist_wird_ausgeblendet(tmp_path):
    pdf = _pdf_with_boxes(tmp_path / "v.pdf")
    # Docling-Box (Ursprung unten links: l, t, r, b) um den gesamten Block (y 330..660 von unten)
    assert find_regions(pdf, {1: [[60.0, 660.0, 480.0, 330.0]]}) == []


def test_bildzeilen_werden_am_seitenende_eingefuegt_und_positionen_bleiben_synchron(tmp_path):
    md = "<!-- Seite 5 -->\n![Image](a.png)\n\nText\n<!-- Seite 6 -->\nMehr Text\n"
    saved = {2: [tmp_path / "vector_p002_1.png"]}  # chunk-lokale Seite 2 = Seite 6 bei start_page 5
    out, positions = _insert_vector_images(md, 5, saved, "chunk_artifacts", [(0.1, 0.1, 0.2, 0.2)])
    lines = [line for line in out.split("\n") if line.startswith("![")]
    assert lines == ["![Image](a.png)", "![Image](chunk_artifacts/vector_p002_1.png)"]
    assert positions == [(0.1, 0.1, 0.2, 0.2), None]


def _pdf_with_light_bitmap(path: Path) -> Path:
    """Seite mit Titeltext und einem eingebetteten hellen Bitmap (wie eine als Bild eingefügte Tabelle mit grauen Linien)."""
    from PIL import Image, ImageDraw
    import PIL.JpegImagePlugin  # noqa: F401 - Plugin für den PDF-Export laden

    img = Image.new("RGB", (900, 200), "white")
    draw = ImageDraw.Draw(img)
    for y in (40, 100, 160):
        draw.line([(0, y), (900, y)], fill=(215, 215, 215), width=2)
    draw.rectangle([0, 0, 899, 199], outline=(150, 150, 150))
    img.save(path, "PDF", resolution=72)
    return path


def test_eingebettetes_helles_bitmap_wird_als_region_gefunden(tmp_path):
    regions = find_regions(_pdf_with_light_bitmap(tmp_path / "b.pdf"))
    assert len(regions) == 1
    l, t, r, b = regions[0].box
    assert r - l > 800 and b - t > 150


def test_bitmap_das_docling_kennt_wird_nicht_doppelt_gemeldet(tmp_path):
    pdf = _pdf_with_light_bitmap(tmp_path / "b.pdf")
    # Docling-Box über die ganze Seite (Ursprung unten links; Seite 900 x 200 Punkte)
    assert find_regions(pdf, {1: [[0.0, 200.0, 900.0, 0.0]]}) == []


def test_dateiname_enthaelt_die_dokumentweite_seitenzahl(tmp_path):
    pdf = _pdf_with_boxes(tmp_path / "v.pdf")
    saved = save_crops(pdf, find_regions(pdf), tmp_path / "out", page_offset=56)
    assert saved[1][0].name == "vector_p057_1.png"  # lokale Seite 1 in einem Block ab Seite 57


def test_bitmap_mit_kleinerer_docling_box_wird_nicht_doppelt_gemeldet(tmp_path):
    pdf = _pdf_with_light_bitmap(tmp_path / "b.pdf")
    # Docling-Box deckt nur die Mitte des Bitmaps ab (z. B. nur die Schrift ohne Weißrand)
    assert find_regions(pdf, {1: [[250.0, 150.0, 650.0, 50.0]]}) == []
