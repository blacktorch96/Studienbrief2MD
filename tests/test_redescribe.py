"""„Bilder neu beschreiben": Sicherung mit Bildverknüpfungen, Wiederholung der Bildstufe, Weboberfläche."""

import pytest
from PIL import Image

import cli
from cli import image_links_path, redescribe_images
from image_describe import DescribeResult, VisionConfig
from quality import load_quality, write_quality
from test_webapp import _add_done_document, client  # noqa: F401  (Fixture)
from webapp import db, jobs, vision_settings

def test_ohne_sicherung_gibt_es_eine_klare_fehlermeldung(tmp_path):
    md = tmp_path / "d.md"
    md.write_text("# d\n", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="Sicherung"):
        redescribe_images(md, VisionConfig.from_env(model="m"))


def test_neu_beschreiben_stellt_bildverknuepfungen_aus_der_sicherung_her(tmp_path, monkeypatch):
    Image.new("RGB", (120, 120), "white").save(tmp_path / "a.png")
    md = tmp_path / "d.md"
    with_links = "<!-- Seite 1 -->\n\n![Image](a.png)\n"
    image_links_path(md).write_text(with_links, encoding="utf-8")
    md.write_text("<!-- Seite 1 -->\n\n[Bild: alt]\n", encoding="utf-8")  # bereits beschriebener Stand

    seen = {}

    def fake_describe(path, config, review_only=False, client=None, progress=None):
        seen["text"] = path.read_text(encoding="utf-8")
        return DescribeResult()

    monkeypatch.setattr(cli, "describe_images_in_markdown", fake_describe)
    redescribe_images(md, VisionConfig.from_env(model="m"))
    assert seen["text"] == with_links


def test_convert_pdf_legt_sicherung_vor_dem_beschreiben_an():
    # Der Quelltext ruft die Sicherung vor describe_images_in_markdown auf (Reihenfolge ist entscheidend)
    import inspect

    source = inspect.getsource(cli.convert_pdf)
    assert source.index("image_links_path(") < source.index("describe_images_in_markdown(")


def test_route_ohne_sicherung_startet_nichts_und_meldet_es(client, monkeypatch):  # noqa: F811
    app, c, tmp_path = client
    _add_done_document(app, tmp_path)
    monkeypatch.setattr(vision_settings, "resolve_config", lambda *a, **k: VisionConfig.from_env(model="m"))
    queued = []
    monkeypatch.setattr(jobs, "enqueue", lambda *a, **k: queued.append((a, k)))

    response = c.post("/documents/d1/redescribe")
    assert response.status_code == 302 and queued == []
    assert db.get_document(app.config["DB_PATH"], "d1")["status"] == "done"


def test_route_mit_sicherung_reiht_job_ein(client, monkeypatch):  # noqa: F811
    app, c, tmp_path = client
    out = _add_done_document(app, tmp_path)
    image_links_path(out / "Beispiel.md").write_text("x", encoding="utf-8")
    monkeypatch.setattr(vision_settings, "resolve_config", lambda *a, **k: VisionConfig.from_env(model="m"))
    queued = []
    monkeypatch.setattr(jobs, "enqueue", lambda *a, **k: queued.append((a, k)))

    c.post("/documents/d1/redescribe")
    assert queued == [(("d1",), {"redescribe": True, "backend": vision_settings.BACKEND_LOCAL})]
    assert db.get_document(app.config["DB_PATH"], "d1")["status"] == "queued"


def test_job_aktualisiert_dokument_und_qualitaet(client, monkeypatch):  # noqa: F811
    app, _c, tmp_path = client
    out = _add_done_document(app, tmp_path)
    write_quality(out, "Beispiel", {"pages": 2})
    cfg = app.config
    monkeypatch.setattr(vision_settings, "resolve_config", lambda *a, **k: VisionConfig.from_env(model="m"))

    def fake(md_path, vision, progress=None):
        md_path.write_text("neu beschrieben\n", encoding="utf-8")
        return DescribeResult(uncertain=[(3, "a.png", "Grund")])

    monkeypatch.setattr(jobs, "redescribe_images", fake)
    jobs._run_redescribe(cfg["DB_PATH"], cfg["OUTPUT_DIR"], "d1", vision_settings.BACKEND_LOCAL)

    row = db.get_document(cfg["DB_PATH"], "d1")
    assert row["status"] == "done" and row["describe_images"] == 1
    assert (out / "Beispiel.md").read_text(encoding="utf-8") == "neu beschrieben\n"
    assert load_quality(out, "Beispiel")["uncertain_images"][0]["page"] == 3


def test_fehlgeschlagener_lauf_laesst_das_markdown_unveraendert(client, monkeypatch):  # noqa: F811
    app, _c, tmp_path = client
    out = _add_done_document(app, tmp_path)
    cfg = app.config
    before = (out / "Beispiel.md").read_text(encoding="utf-8")
    monkeypatch.setattr(vision_settings, "resolve_config", lambda *a, **k: VisionConfig.from_env(model="m"))

    def broken(md_path, vision, progress=None):
        md_path.write_text("halb fertig", encoding="utf-8")
        raise RuntimeError("Ollama nicht erreichbar")

    monkeypatch.setattr(jobs, "redescribe_images", broken)
    with pytest.raises(RuntimeError):
        jobs._run_redescribe(cfg["DB_PATH"], cfg["OUTPUT_DIR"], "d1", vision_settings.BACKEND_LOCAL)
    assert (out / "Beispiel.md").read_text(encoding="utf-8") == before
