import json
from datetime import datetime, timezone

import pytest

from conftest import make_text_pdf
from quality import write_quality
from webapp import create_app, db, jobs


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "start_worker", lambda *a, **k: None)  # kein Hintergrund-Worker im Test
    app = create_app(tmp_path)
    app.config["TESTING"] = True
    return app, app.test_client(), tmp_path


def _add_done_document(app, tmp_path, doc_id="d1", stem="Beispiel"):
    cfg = app.config
    db.insert_document(
        cfg["DB_PATH"], doc_id, f"{stem}.pdf", stem, "BWL", 8, datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
    db.update_status(cfg["DB_PATH"], doc_id, "done")
    (cfg["UPLOADS_DIR"] / doc_id).mkdir(parents=True)
    make_text_pdf(cfg["UPLOADS_DIR"] / doc_id / f"{stem}.pdf", ["Erste Seite mit etwas Text", "Zweite Seite mit etwas Text"])
    out = cfg["OUTPUT_DIR"] / doc_id / stem
    out.mkdir(parents=True)
    (out / f"{stem}.md").write_text(
        "# Beispiel\n\n<!-- BLOCK START: Seiten 1-2 -->\n\n<!-- Seite 1 -->\n\nText der ersten Seite.\n\n"
        "<!-- Seite 2 -->\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\n<!-- BLOCK END: Seiten 1-2 -->\n",
        encoding="utf-8",
    )
    return out


def test_status_api_liefert_fortschritt_und_status_wechsel_loescht_ihn(client):
    app, c, tmp_path = client
    _add_done_document(app, tmp_path)
    db.update_status(app.config["DB_PATH"], "d1", "converting")
    db.update_progress(app.config["DB_PATH"], "d1", 2, 17, "Block 3/17")
    data = c.get("/api/documents/status").get_json()[0]
    assert (data["progress_done"], data["progress_total"], data["progress_label"]) == (2, 17, "Block 3/17")
    db.update_status(app.config["DB_PATH"], "d1", "done")
    assert c.get("/api/documents/status").get_json()[0]["progress_total"] is None


def test_bibliothek_zeigt_fortschritt_und_qualitaet(client):
    app, c, tmp_path = client
    out = _add_done_document(app, tmp_path)
    write_quality(out, "Beispiel", {"pages": 2, "pages_without_text": [2], "tables": 1, "images": 0})
    html = c.get("/").get_data(as_text=True)
    assert "Seiten ohne Text: 2" in html
    assert "Seitenvergleich" in c.get("/documents/d1/preview").get_data(as_text=True)


def test_seitenvergleich_zeigt_markdown_der_seite_und_pdf_bild(client):
    app, c, tmp_path = client
    _add_done_document(app, tmp_path)
    page1 = c.get("/documents/d1/compare?page=1").get_data(as_text=True)
    assert "Text der ersten Seite." in page1 and "<table" not in page1
    assert "/pdfpage/1.png" in page1
    page2 = c.get("/documents/d1/compare?page=2").get_data(as_text=True)
    assert "<table" in page2 and "BLOCK" not in page2
    # Außerhalb des Bereichs: nächstgelegene Seite statt Fehler
    assert c.get("/documents/d1/compare?page=99").status_code == 200


def test_pdf_seite_wird_als_png_gerendert(client):
    app, c, tmp_path = client
    _add_done_document(app, tmp_path)
    response = c.get("/documents/d1/pdfpage/1.png")
    assert response.status_code == 200 and response.data[:4] == b"\x89PNG"
    assert c.get("/documents/d1/pdfpage/9.png").status_code == 404


def test_vorschau_waehlt_bei_gleichen_dateinamen_den_block_der_seite(client):
    app, c, tmp_path = client
    out = _add_done_document(app, tmp_path)
    for chunk, color in (("pages_0001_0008", "red"), ("pages_0009_0016", "blue")):
        d = out / "chunks_md" / f"Beispiel_{chunk}_artifacts"
        d.mkdir(parents=True)
        from PIL import Image

        Image.new("RGB", (40, 40), color).save(d / "vector_p005_1.png")
    (out / "Beispiel.md").write_text(
        "# Beispiel\n\n<!-- Seite 5 -->\n\n<!-- Tabelle aus Bild [Seite 5 · Quelle: vector_p005_1.png] -->\n\nA\n\n"
        "<!-- Seite 13 -->\n\n<!-- Tabelle aus Bild [Seite 13 · Quelle: vector_p005_1.png] -->\n\nB\n",
        encoding="utf-8",
    )
    html = c.get("/documents/d1/preview").get_data(as_text=True)
    first, second = html.index("Beispiel_pages_0001_0008"), html.index("Beispiel_pages_0009_0016")
    assert first < second


def test_bearbeiten_speichert_auch_sehr_grosses_markdown(client):
    app, c, tmp_path = client
    out = _add_done_document(app, tmp_path)
    big = "Zeile mit etwas Text.\n" * 40000  # ca. 880 kB
    response = c.post("/documents/d1/edit", data={"content": big})
    assert response.status_code != 413
    assert len((out / "Beispiel.md").read_text(encoding="utf-8")) > 800_000
