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

    def fake_describe(path, config, review_only=False, client=None, progress=None, **kw):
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

    def fake(md_path, vision, progress=None, **kw):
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

    def broken(md_path, vision, progress=None, **kw):
        md_path.write_text("halb fertig", encoding="utf-8")
        raise RuntimeError("Ollama nicht erreichbar")

    monkeypatch.setattr(jobs, "redescribe_images", broken)
    with pytest.raises(RuntimeError):
        jobs._run_redescribe(cfg["DB_PATH"], cfg["OUTPUT_DIR"], "d1", vision_settings.BACKEND_LOCAL)
    assert (out / "Beispiel.md").read_text(encoding="utf-8") == before


def _image_doc(tmp_path):
    Image.new("RGB", (120, 120), "white").save(tmp_path / "a.png")
    md = tmp_path / "d.md"
    md.write_text("<!-- Seite 1 -->\n\n![Image](a.png)\n", encoding="utf-8")
    image_links_path(md).write_text(md.read_text(encoding="utf-8"), encoding="utf-8")
    return md


def test_bearbeitete_beschreibung_landet_ohne_modellaufruf_im_markdown(tmp_path):
    from types import SimpleNamespace

    from image_describe import CacheMiss, describe_images_in_markdown, edit_cached_description

    md = _image_doc(tmp_path)
    config = VisionConfig.from_env(model="m")
    answer = "RELEVANZ: Lerninhalt\nTYP: Foto\nKERNAUSSAGE: k\nBESCHREIBUNG: Falsch beschrieben."
    message = SimpleNamespace(content=answer)
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kw: SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")]))))
    describe_images_in_markdown(md, config, client=client)
    assert "Falsch beschrieben" in md.read_text(encoding="utf-8")

    assert edit_cached_description(tmp_path, "d", "a.png", config.fingerprint(),
                                   "TYP: Foto\nKERNAUSSAGE: k\nBESCHREIBUNG: Richtig beschrieben.")
    assert not edit_cached_description(tmp_path, "d", "unbekannt.png", config.fingerprint(), "x")
    redescribe_images(md, config, cache_only=True)  # darf kein Modell aufrufen (kein Client möglich)
    text = md.read_text(encoding="utf-8")
    assert "Richtig beschrieben" in text and "Falsch" not in text

    # Anderes Modell: kein Cache-Eintrag -> CacheMiss statt Modellaufruf, Markdown bleibt wie es war
    other = VisionConfig.from_env(model="anderes-modell")
    with pytest.raises(CacheMiss):
        redescribe_images(md, other, cache_only=True)


def test_route_speichert_beschreibung_und_baut_markdown_neu(client, monkeypatch):  # noqa: F811
    app, c, tmp_path = client
    out = _add_done_document(app, tmp_path)
    cfg = app.config
    db.set_image_description(cfg["DB_PATH"], "d1", vision_settings.BACKEND_LOCAL)
    config = VisionConfig.from_env(model="m")
    monkeypatch.setattr(vision_settings, "resolve_config", lambda *a, **k: config)
    calls = []
    monkeypatch.setattr(jobs, "rebuild_from_cache", lambda *a: calls.append(a))
    import json

    (out / "Beispiel.image_descriptions.json").write_text(
        json.dumps({f"abc:{config.fingerprint()}": {"file": "a.png", "text": "TYP: Foto\nBESCHREIBUNG: alt", "v": 2}}),
        encoding="utf-8",
    )
    image_links_path(out / "Beispiel.md").write_text("x", encoding="utf-8")

    response = c.post("/documents/d1/image-description", data={"file": "a.png", "page": "1", "text": "TYP: Foto\nBESCHREIBUNG: neu"})
    assert response.status_code == 302 and len(calls) == 1
    entry = json.loads((out / "Beispiel.image_descriptions.json").read_text(encoding="utf-8"))[f"abc:{config.fingerprint()}"]
    assert entry["text"].endswith("neu") and entry["edited"] is True

    # Leere Beschreibung wird abgelehnt
    c.post("/documents/d1/image-description", data={"file": "a.png", "page": "1", "text": "  "})
    assert len(calls) == 1


def test_seitenvergleich_zeigt_bearbeitung_der_bildbeschreibungen(client, monkeypatch):  # noqa: F811
    import json

    app, c, tmp_path = client
    out = _add_done_document(app, tmp_path)
    db.set_image_description(app.config["DB_PATH"], "d1", vision_settings.BACKEND_LOCAL)
    config = VisionConfig.from_env(model="m")
    monkeypatch.setattr(vision_settings, "resolve_config", lambda *a, **k: config)
    (out / "Beispiel.md").write_text(
        "<!-- Seite 1 -->\n\n**[Bild · Seite 1 · Quelle: a.png]**\nTYP: Foto\nBESCHREIBUNG: Ein Bild.\n", encoding="utf-8"
    )
    image_links_path(out / "Beispiel.md").write_text("x", encoding="utf-8")
    (out / "Beispiel.image_descriptions.json").write_text(
        json.dumps({f"abc:{config.fingerprint()}": {"file": "a.png", "text": "TYP: Foto\nBESCHREIBUNG: Ein Bild.", "v": 2}}),
        encoding="utf-8",
    )
    html = c.get("/documents/d1/compare?page=1").get_data(as_text=True)
    assert 'name="text"' in html and "Bildbeschreibungen dieser Seite" in html


def _doc_with_cache(client, monkeypatch, text):
    import json

    app, c, tmp_path = client
    out = _add_done_document(app, tmp_path)
    db.set_image_description(app.config["DB_PATH"], "d1", vision_settings.BACKEND_LOCAL)
    config = VisionConfig.from_env(model="m")
    monkeypatch.setattr(vision_settings, "resolve_config", lambda *a, **k: config)
    (out / "Beispiel.image_descriptions.json").write_text(
        json.dumps({f"abc:{config.fingerprint()}": {"file": "a.png", "text": text, "v": 2}}), encoding="utf-8"
    )
    image_links_path(out / "Beispiel.md").write_text("<!-- Seite 1 -->\n\n![Image](x/a.png)\n", encoding="utf-8")
    return app, c, out, config


def test_als_dekorativ_markieren_setzt_marker_und_baut_neu(client, monkeypatch):  # noqa: F811
    import json

    app, c, out, config = _doc_with_cache(client, monkeypatch, "TYP: Foto\nBESCHREIBUNG: Logo")
    calls = []
    monkeypatch.setattr(jobs, "rebuild_from_cache", lambda *a: calls.append(a))
    c.post("/documents/d1/image-description", data={"file": "a.png", "page": "1", "action": "decorative"})
    entry = json.loads((out / "Beispiel.image_descriptions.json").read_text(encoding="utf-8"))[f"abc:{config.fingerprint()}"]
    assert entry["text"] == "DEKORATIV" and len(calls) == 1


def test_dekorative_bilder_erscheinen_zum_wiederherstellen(client, monkeypatch):  # noqa: F811
    import json

    app, c, out, config = _doc_with_cache(client, monkeypatch, "DEKORATIV")
    html = c.get("/documents/d1/compare?page=1").get_data(as_text=True)
    assert "Als dekorativ entfernt" in html and "a.png" in html

    queued = []
    monkeypatch.setattr(jobs, "enqueue", lambda *a, **k: queued.append((a, k)))
    c.post("/documents/d1/image-description", data={"file": "a.png", "page": "1", "action": "restore"})
    assert queued == []  # Bilddatei fehlt: nichts wird verworfen oder eingereiht
    (out / "x").mkdir()
    Image.new("RGB", (60, 60), "red").save(out / "x" / "a.png")
    c.post("/documents/d1/image-description", data={"file": "a.png", "page": "1", "action": "restore"})
    assert json.loads((out / "Beispiel.image_descriptions.json").read_text(encoding="utf-8")) == {}
    assert queued and queued[0][1]["redescribe"] is True


def test_vergleich_zeigt_thumbnail_des_bildes(client, monkeypatch):  # noqa: F811
    app, c, out, config = _doc_with_cache(client, monkeypatch, "DEKORATIV")
    (out / "x").mkdir()
    Image.new("RGB", (60, 60), "red").save(out / "x" / "a.png")
    html = c.get("/documents/d1/compare?page=1").get_data(as_text=True)
    assert 'src="/documents/d1/files/x/a.png"' in html


def test_einzelne_seite_neu_aufbauen_laesst_andere_seiten_unveraendert(tmp_path):
    from types import SimpleNamespace

    from cli import rebuild_page
    from image_describe import describe_images_in_markdown, edit_cached_description

    Image.new("RGB", (120, 120), "white").save(tmp_path / "a.png")
    Image.new("RGB", (120, 120), "black").save(tmp_path / "b.png")
    backup = (
        "# Titel\n\n<!-- Seite 1 -->\n\nText eins.\n\n![Image](a.png)\n\n"
        "<!-- Seite 2 -->\n\nText zwei.\n\n![Image](b.png)\n\n<!-- Seite 3 -->\n\nText drei.\n"
    )
    md = tmp_path / "d.md"
    md.write_text(backup, encoding="utf-8")
    image_links_path(md).write_text(backup, encoding="utf-8")

    config = VisionConfig.from_env(model="m")
    answer = "RELEVANZ: Lerninhalt\nTYP: Foto\nKERNAUSSAGE: k\nBESCHREIBUNG: Original."
    message = SimpleNamespace(content=answer)
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kw: SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")]))))
    describe_images_in_markdown(md, config, client=client)

    # Von Hand geänderter Text auf Seite 3 und geänderte Beschreibung von Bild b (Seite 2)
    md.write_text(md.read_text(encoding="utf-8").replace("Text drei.", "Text drei, von Hand korrigiert."), encoding="utf-8")
    assert edit_cached_description(tmp_path, "d", "b.png", config.fingerprint(), "TYP: Foto\nBESCHREIBUNG: Neu für b.")
    rebuild_page(md, 2, config, cache_only=True)

    text = md.read_text(encoding="utf-8")
    assert "Neu für b." in text
    assert "Original." in text                       # Bild a auf Seite 1 unverändert
    assert "Text drei, von Hand korrigiert." in text  # Handänderung auf anderer Seite bleibt
    assert text.count("<!-- Seite") == 3 and text.startswith("# Titel")
    assert not list(tmp_path.glob("*page_tmp*"))


def _prune_doc(tmp_path):
    chunks = tmp_path / "chunks_md" / "x_artifacts"
    chunks.mkdir(parents=True)
    for name in ("a.png", "deko.png", "lose.png"):
        Image.new("RGB", (60, 60), "white").save(chunks / name)
    md = tmp_path / "d.md"
    md.write_text(
        "**[Seite 1 · Quelle: a.png]**\nBESCHREIBUNG: x\n\n[Dekoratives Bild entfernt]\n", encoding="utf-8"
    )
    image_links_path(md).write_text(
        "![Image](chunks_md/x_artifacts/a.png)\n\n![Image](chunks_md/x_artifacts/deko.png)\n", encoding="utf-8"
    )
    return md, chunks


def test_unbenutzte_bilder_werden_nur_gemeldet_und_nicht_gelöscht(tmp_path):
    from cli import unused_images

    md, chunks = _prune_doc(tmp_path)
    assert sorted(p.name for p in unused_images(md)) == ["deko.png", "lose.png"]
    assert (chunks / "deko.png").exists()


def test_aufraeumen_loescht_und_bereinigt_die_sicherung(tmp_path):
    from cli import prune_unused_images

    md, chunks = _prune_doc(tmp_path)
    assert prune_unused_images(md) == 2
    assert (chunks / "a.png").exists() and not (chunks / "deko.png").exists()
    backup = image_links_path(md).read_text(encoding="utf-8")
    assert "a.png" in backup and "deko.png" not in backup


def test_speichern_im_editor_loescht_keine_bilder(client):  # noqa: F811
    app, c, tmp_path = client
    out = _add_done_document(app, tmp_path)
    chunks = out / "chunks_md" / "x_artifacts"
    chunks.mkdir(parents=True)
    Image.new("RGB", (60, 60), "white").save(chunks / "deko.png")
    c.post("/documents/d1/edit", data={"content": "# Neu\n"})
    assert (chunks / "deko.png").exists()


def test_aufraeumen_seite_zeigt_anzahl_und_loescht_erst_nach_bestaetigung(client):  # noqa: F811
    app, c, tmp_path = client
    out = _add_done_document(app, tmp_path)
    chunks = out / "chunks_md" / "x_artifacts"
    chunks.mkdir(parents=True)
    Image.new("RGB", (60, 60), "white").save(chunks / "lose.png")
    assert "1 Bilddatei" in c.get("/documents/d1/cleanup").get_data(as_text=True)
    assert (chunks / "lose.png").exists()
    c.post("/documents/d1/cleanup")
    assert not (chunks / "lose.png").exists()


def test_dekoratives_bild_hinterlaesst_kommentar_mit_dateiname(tmp_path):
    from types import SimpleNamespace

    from image_describe import VisionConfig, describe_images_in_markdown

    Image.new("RGB", (120, 120), "white").save(tmp_path / "logo.png")
    Image.new("RGB", (10, 10), "white").save(tmp_path / "punkt.png")
    md = tmp_path / "d.md"
    md.write_text("Text\n\n![Image](logo.png)\n\n![Image](punkt.png)\n", encoding="utf-8")
    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **k: SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="RELEVANZ: Dekoration"))])
            )
        )
    )
    describe_images_in_markdown(md, VisionConfig.from_env(model="m"), client=client)
    out = md.read_text(encoding="utf-8")
    assert "<!-- Dekoratives Bild entfernt: logo.png -->" in out and "<!-- Dekoratives Bild entfernt: punkt.png -->" in out
    assert "[Dekoratives Bild entfernt]" not in out


def test_dekorativ_sichert_die_beschreibung_und_stellt_sie_ohne_modellaufruf_wieder_her(client, monkeypatch):  # noqa: F811
    import json

    app, c, out, config = _doc_with_cache(client, monkeypatch, "TYP: Foto\nBESCHREIBUNG: Logo der Firma")
    (out / "x").mkdir(exist_ok=True)
    Image.new("RGB", (60, 60), "red").save(out / "x" / "a.png")
    rebuilt, queued = [], []
    monkeypatch.setattr(jobs, "rebuild_from_cache", lambda *a: rebuilt.append(a))
    monkeypatch.setattr(jobs, "enqueue", lambda *a, **k: queued.append((a, k)))
    cache_file = out / "Beispiel.image_descriptions.json"
    key = f"abc:{config.fingerprint()}"

    c.post("/documents/d1/image-description", data={"file": "a.png", "page": "1", "action": "decorative"})
    entry = json.loads(cache_file.read_text(encoding="utf-8"))[key]
    assert entry["text"] == "DEKORATIV" and entry["before_decorative"]["text"] == "TYP: Foto\nBESCHREIBUNG: Logo der Firma"
    assert "Wiederherstellen" in c.get("/documents/d1/compare?page=1").get_data(as_text=True)

    c.post("/documents/d1/image-description", data={"file": "a.png", "page": "1", "action": "restore"})
    entry = json.loads(cache_file.read_text(encoding="utf-8"))[key]
    assert entry["text"] == "TYP: Foto\nBESCHREIBUNG: Logo der Firma" and "before_decorative" not in entry
    assert queued == [] and len(rebuilt) == 2  # beim Markieren und beim Wiederherstellen nur aus dem Cache aufgebaut


def test_vorschau_zeigt_x_zum_entfernen_nur_bei_bearbeitbaren_bildern(client, monkeypatch):  # noqa: F811
    app, c, out, config = _doc_with_cache(client, monkeypatch, "TYP: Foto\nBESCHREIBUNG: Logo")
    (out / "x").mkdir(exist_ok=True)
    Image.new("RGB", (60, 60), "red").save(out / "x" / "a.png")
    (out / "Beispiel.md").write_text(
        "<!-- Seite 1 -->\n\n**[Seite 1 · Quelle: a.png]**\nTYP: Foto\nBESCHREIBUNG: Logo\n", encoding="utf-8"
    )
    html = c.get("/documents/d1/compare?page=1").get_data(as_text=True)
    assert 'class="deco-x"' in html and 'name="file" value="a.png"' in html
    assert 'id="deco-form"' in html and 'name="action" value="decorative"' in html
