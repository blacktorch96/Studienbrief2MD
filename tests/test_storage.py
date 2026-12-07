"""Speicheranzeige in der Bibliothek."""

from datetime import datetime, timezone

import pytest

from webapp import create_app, db, jobs, storage


@pytest.fixture(autouse=True)
def _fresh_cache():
    storage.invalidate()
    yield
    storage.invalidate()


def test_format_size_mit_dezimalkomma():
    assert storage.format_size(0) == "0 B"
    assert storage.format_size(900) == "900 B"
    assert storage.format_size(1536) == "1,5 KB"
    assert storage.format_size(5 * 1024 * 1024) == "5,0 MB"
    assert storage.format_size(150 * 1024 * 1024) == "150 MB"
    assert storage.format_size(3 * 1024**3) == "3,0 GB"


def test_dir_size_summiert_rekursiv_und_kennt_fehlende_ordner(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "x.bin").write_bytes(b"1" * 100)
    (tmp_path / "a" / "b" / "y.bin").write_bytes(b"1" * 250)
    assert storage.dir_size(tmp_path) == 350
    assert storage.dir_size(tmp_path / "gibt-es-nicht") == 0


def test_bibliothek_zeigt_gesamtverbrauch_und_aufteilung_je_dokument(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "start_worker", lambda *a, **k: None)
    app = create_app(tmp_path)
    cfg = app.config
    db.insert_document(cfg["DB_PATH"], "d1", "B.pdf", "B", "", 8, datetime.now(timezone.utc).isoformat(timespec="seconds"))
    db.update_status(cfg["DB_PATH"], "d1", "done")
    (cfg["UPLOADS_DIR"] / "d1").mkdir(parents=True)
    (cfg["UPLOADS_DIR"] / "d1" / "B.pdf").write_bytes(b"0" * 2048)
    out = cfg["OUTPUT_DIR"] / "d1" / "B"
    (out / "chunks_md").mkdir(parents=True)
    (out / "chunks_md" / "bild.png").write_bytes(b"0" * 4096)
    (out / "B.md").write_bytes(b"0" * 1024)

    usage = storage.document_usage(cfg["UPLOADS_DIR"], cfg["OUTPUT_DIR"], "d1", "B")
    assert usage == {"pdf": 2048, "chunks": 4096, "rest": 1024, "total": 7168}

    html = app.test_client().get("/").get_data(as_text=True)
    assert "7,0 KB" in html  # Summe des Dokuments
    assert "PDF: 2,0 KB" in html and "Bilder und Zwischenstand: 4,0 KB" in html
    assert "belegt" in html and "frei auf dem Laufwerk" in html


def test_loeschen_aktualisiert_die_anzeige_sofort(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "start_worker", lambda *a, **k: None)
    app = create_app(tmp_path)
    cfg = app.config
    db.insert_document(cfg["DB_PATH"], "d1", "B.pdf", "B", "", 8, datetime.now(timezone.utc).isoformat(timespec="seconds"))
    (cfg["UPLOADS_DIR"] / "d1").mkdir(parents=True)
    (cfg["UPLOADS_DIR"] / "d1" / "B.pdf").write_bytes(b"0" * 1024 * 1024)
    c = app.test_client()
    assert "1,0 MB" in c.get("/").get_data(as_text=True)
    c.post("/documents/d1/delete")
    assert "1,0 MB" not in c.get("/").get_data(as_text=True)
