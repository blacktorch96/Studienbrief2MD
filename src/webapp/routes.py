import io
import json
from html import escape, unescape
import re
import shutil
import uuid
import zipfile
from datetime import datetime, timezone

import markdown as markdown_lib
from cli import DEFAULT_CHUNK_SIZE, IMAGE_REF_RE, image_links_path, prune_unused_images, unused_images
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    url_for,
)
from image_describe import (
    DECORATIVE_MARKER,
    SYMBOL_PREFIX,
    CacheMiss,
    drop_cached_description,
    edit_cached_description,
    find_cache_entry,
    restore_cached_description,
)
from markdown_utils import BLOCK_MARKER_RE, PAGE_MARKER_RE, replace_page_content, sanitize_markdown, split_by_page_marker
from quality import facts, load_quality, problems
from werkzeug.utils import secure_filename

from . import db, irrelevant, jobs, storage, vision_settings
from .math import protect_math, restore_math
from .vision_settings import VisionUnavailable

bp = Blueprint("main", __name__)

IMG_SRC_RE = re.compile(r'(<img[^>]*\ssrc=")([^"]+)(")')
# Kopfzeile eines Bildbeschreibungs-Blocks (siehe image_describe.py)
# (auch der Kommentar vor einer aus einem Bild übernommenen Tabelle: `<!-- Tabelle aus Bild [... Quelle: x.png] -->`)
IMAGE_BLOCK_HEADER_RE = re.compile(
    r"^(?:\*\*\[|<!-- Tabelle aus Bild \[)(?:.* · )?Quelle: ([^\]]+)\](?:\*\*| -->)\s*$"
)
IMAGE_BLOCK_HTML_RE = re.compile(r"<p><strong>\[(?:[^<]* · )?Quelle: [^<\]]+\]</strong>")


def _paths():
    cfg = current_app.config
    return cfg["DB_PATH"], cfg["UPLOADS_DIR"], cfg["OUTPUT_DIR"]


def _doc_dir(output_dir, doc_id, pdf_stem):
    return output_dir / doc_id / pdf_stem


def _vision_overview(db_path):
    """Fasst zusammen, welche Bildbeschreibungs-Backends gerade nutzbar sind."""
    local_model = db.get_setting(db_path, vision_settings.KEY_LOCAL_MODEL)
    ext = vision_settings.external_settings(db_path)
    return {
        "local_model": local_model,
        "local_problem": vision_settings.local_problem(db_path),
        "external": ext if ext.configured else None,
    }


CHUNK_DIR_RE = re.compile(r"_pages_(\d+)_(\d+)_artifacts")
HEADER_PAGE_RE = re.compile(r"Seite (\d+)")


def _pick_image(candidates: list[str], page: int | None) -> str:
    """Gleiche Dateinamen in verschiedenen Blöcken (ältere Ausschnitte `vector_p005_1.png`): den Block
    wählen, dessen Seitenbereich zur Seite des Beschreibungsblocks passt."""
    if len(candidates) > 1 and page is not None:
        for rel in candidates:
            m = CHUNK_DIR_RE.search(rel)
            if m and int(m.group(1)) <= page <= int(m.group(2)):
                return rel
    return candidates[0]


def _images_by_name(doc_dir) -> dict[str, list[str]]:
    by_name: dict[str, list[str]] = {}
    for path in sorted(doc_dir.rglob("*")):
        if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp"}:
            by_name.setdefault(path.name, []).append(path.relative_to(doc_dir).as_posix())
    return by_name


def _show_described_images(md_text: str, doc_dir) -> str:
    """Setzt in der Vorschau das Originalbild vor jeden Bildbeschreibungs-Block
    (die Datei im Markdown bleibt unverändert; im Markdown steht nur der Text)."""
    if "Quelle: " not in md_text:
        return md_text
    by_name = _images_by_name(doc_dir)

    out = []
    for line in md_text.splitlines():
        m = IMAGE_BLOCK_HEADER_RE.match(line)
        if m and m.group(1) in by_name:
            page = HEADER_PAGE_RE.search(line)
            rel = _pick_image(by_name[m.group(1)], int(page.group(1)) if page else None)
            out += [f"![{m.group(1)}]({rel})", ""]
        out.append(line)
    return "\n".join(out)


IMG_TAG_RE = re.compile(r'<img\b[^>]*?\balt="([^"]*)"[^>]*>')


def _add_decorative_buttons(html: str, names: set[str]) -> str:
    """Hängt an jedes Bild der Seitenvergleich-Vorschau, dessen Beschreibung bearbeitbar ist, ein kleines (x),
    das es als dekorativ entfernt. Die Schaltfläche gehört zum Formular `deco-form` der Seite (kein Formular im <p>)."""
    def wrap(m):
        name = unescape(m.group(1))
        if name not in names:
            return m.group(0)
        label = escape(name, quote=True)
        return (
            f'<span class="img-deco">{m.group(0)}'
            f'<button type="submit" form="deco-form" name="file" value="{label}" class="deco-x" '
            f'title="Als dekorativ entfernen" aria-label="Bild {label} als dekorativ entfernen" '
            f"onclick=\"return confirm('Bild als dekorativ entfernen? Die Beschreibung bleibt gesichert und lässt sich wiederherstellen.');\">"
            f"&times;</button></span>"
        )

    return IMG_TAG_RE.sub(wrap, html)


def _doc_or_404(db_path, doc_id):
    row = db.get_document(db_path, doc_id)
    if row is None:
        abort(404)
    return row


@bp.route("/")
def index():
    db_path, uploads_dir, _output_dir = _paths()
    keyword_filter = request.args.get("keyword") or None
    documents = db.list_documents(db_path, keyword_filter)
    qualities = {}
    usages = {}
    for doc in documents:
        usages[doc["id"]] = storage.document_usage(uploads_dir, _output_dir, doc["id"], doc["pdf_stem"])
        if doc["status"] == "done":
            q = load_quality(_doc_dir(_output_dir, doc["id"], doc["pdf_stem"]), doc["pdf_stem"])
            if q:
                qualities[doc["id"]] = {"problems": problems(q), "facts": facts(q)}
    all_keywords = db.distinct_keywords(db_path)
    vision = _vision_overview(db_path)
    return render_template(
        "index.html",
        vision=vision,
        documents=documents,
        qualities=qualities,
        usages=usages,
        storage_overview=storage.overview(db_path.parent),
        format_size=storage.format_size,
        all_keywords=all_keywords,
        active_keyword=keyword_filter,
        default_chunk_size=DEFAULT_CHUNK_SIZE,
    )


@bp.route("/upload", methods=["POST"])
def upload():
    db_path, uploads_dir, _output_dir = _paths()
    files = [f for f in request.files.getlist("pdfs") if f and f.filename]
    if not files:
        return redirect(url_for("main.index"))

    keywords = request.form.get("keywords", "")
    try:
        chunk_size = int(request.form.get("chunk_size", DEFAULT_CHUNK_SIZE))
    except ValueError:
        chunk_size = DEFAULT_CHUNK_SIZE

    vision_backend = request.form.get("describe_images", "")
    describe_images = vision_backend in (vision_settings.BACKEND_LOCAL, vision_settings.BACKEND_EXTERNAL)
    if describe_images:
        try:
            vision_settings.resolve_config(db_path, vision_backend)
        except VisionUnavailable as e:
            flash(f"Nicht gestartet: {e}", "error")
            return redirect(url_for("main.index"))

    for file in files:
        filename = secure_filename(file.filename)
        if not filename.lower().endswith(".pdf"):
            continue

        doc_id = uuid.uuid4().hex
        doc_upload_dir = uploads_dir / doc_id
        doc_upload_dir.mkdir(parents=True, exist_ok=True)
        file.save(doc_upload_dir / filename)

        pdf_stem = filename[: -len(".pdf")]
        db.insert_document(
            db_path,
            doc_id=doc_id,
            original_filename=filename,
            pdf_stem=pdf_stem,
            keywords=keywords,
            chunk_size=chunk_size,
            describe_images=describe_images,
            vision_backend=vision_backend or vision_settings.BACKEND_LOCAL,
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        jobs.enqueue(doc_id)

    return redirect(url_for("main.index"))


@bp.route("/documents/<doc_id>/keywords", methods=["POST"])
def update_keywords(doc_id):
    db_path, _uploads_dir, _output_dir = _paths()
    _doc_or_404(db_path, doc_id)
    db.update_keywords(db_path, doc_id, request.form.get("keywords", ""))
    return redirect(url_for("main.index"))


@bp.route("/documents/<doc_id>/retry", methods=["POST"])
def retry(doc_id):
    db_path, _uploads_dir, _output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    if row["status"] == "error":
        db.requeue_document(db_path, doc_id)
        jobs.enqueue(doc_id)
    return redirect(url_for("main.index"))


@bp.route("/documents/<doc_id>/redescribe", methods=["POST"])
def redescribe(doc_id):
    """Bildstufe auf dem vorhandenen Dokument wiederholen (z. B. nach Wechsel des Vision- oder OCR-Modells)."""
    db_path, _uploads_dir, output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    if row["status"] != "done":
        return redirect(url_for("main.index"))

    backend = row["vision_backend"] if row["describe_images"] else vision_settings.BACKEND_LOCAL
    try:
        vision_settings.resolve_config(db_path, backend)
    except VisionUnavailable as e:
        flash(f"Nicht gestartet: {e}", "error")
        return redirect(url_for("main.index"))
    if not jobs.has_image_links_backup(_doc_dir(output_dir, doc_id, row["pdf_stem"]), row["pdf_stem"]):
        flash(
            "Für dieses Dokument gibt es keine Sicherung mit Bildverknüpfungen (es wurde vor dieser Funktion "
            "konvertiert). Bitte das PDF einmal neu hochladen.",
            "error",
        )
        return redirect(url_for("main.index"))

    db.requeue_document(db_path, doc_id)
    jobs.enqueue(doc_id, redescribe=True, backend=backend)
    return redirect(url_for("main.index"))


@bp.route("/documents/<doc_id>/pause", methods=["POST"])
def pause(doc_id):
    """Konvertierung pausieren: Wartende Dokumente sofort, laufende nach dem aktuellen Block."""
    db_path, _uploads_dir, _output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    if jobs.is_redescribing(doc_id):
        flash("Das erneute Beschreiben der Bilder lässt sich nicht pausieren.", "error")
    elif row["status"] == "queued":
        db.update_status(db_path, doc_id, "paused")
        flash(f"{row['original_filename']} ist pausiert.", "success")
    elif row["status"] == "converting":
        db.set_pause_requested(db_path, doc_id, True)
        flash(
            f"Pausieren gestartet für {row['original_filename']}: Der laufende Block wird noch fertig "
            "konvertiert (bei Seiten mit viel OCR kann das etwa eine Minute dauern), danach hält die Konvertierung an.",
            "success",
        )
    return redirect(url_for("main.index"))


@bp.route("/documents/<doc_id>/resume", methods=["POST"])
def resume(doc_id):
    """Pausierte Konvertierung fortsetzen: fertige Blöcke und beschriebene Bilder werden wiederverwendet."""
    db_path, _uploads_dir, _output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    if row["status"] == "paused":
        db.requeue_document(db_path, doc_id)
        jobs.enqueue(doc_id)
    return redirect(url_for("main.index"))


@bp.route("/documents/<doc_id>/delete", methods=["POST"])
def delete(doc_id):
    db_path, uploads_dir, output_dir = _paths()
    _doc_or_404(db_path, doc_id)
    shutil.rmtree(uploads_dir / doc_id, ignore_errors=True)
    shutil.rmtree(output_dir / doc_id, ignore_errors=True)
    db.delete_document(db_path, doc_id)
    storage.invalidate()
    return redirect(url_for("main.index"))


def _render_markdown(md_text: str, doc_id: str, doc_dir) -> str:
    """Markdown -> HTML für Vorschau und Seitenvergleich (Bildbeschreibungen mit Originalbild, Formeln als MathML)."""
    md_text = _show_described_images(md_text, doc_dir)
    md_text, math_store = protect_math(md_text)
    html = markdown_lib.markdown(md_text, extensions=["tables", "fenced_code", "nl2br"])
    html = restore_math(html, math_store)
    html = IMAGE_BLOCK_HTML_RE.sub(lambda m: '<p class="image-desc">' + m.group(0)[3:], html)

    files_base = url_for("main.serve_file", doc_id=doc_id, filename="")
    return IMG_SRC_RE.sub(lambda m: f"{m.group(1)}{files_base}{m.group(2)}{m.group(3)}", html)


@bp.route("/documents/<doc_id>/preview")
def preview(doc_id):
    db_path, _uploads_dir, output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    if row["status"] != "done":
        abort(404)

    doc_dir = _doc_dir(output_dir, doc_id, row["pdf_stem"])
    md_path = doc_dir / f"{row['pdf_stem']}.md"
    if not md_path.exists():
        abort(404)

    html = _render_markdown(md_path.read_text(encoding="utf-8"), doc_id, doc_dir)
    return render_template("preview.html", document=row, content=html)


PAGE_NOISE_RE = BLOCK_MARKER_RE


@bp.route("/documents/<doc_id>/compare")
def compare(doc_id):
    """Seitenweiser Vergleich: links die PDF-Seite, rechts das daraus erzeugte Markdown."""
    db_path, uploads_dir, output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    if row["status"] != "done":
        abort(404)

    doc_dir = _doc_dir(output_dir, doc_id, row["pdf_stem"])
    md_path = doc_dir / f"{row['pdf_stem']}.md"
    if not md_path.exists():
        abort(404)

    pages = {no: text for no, text in split_by_page_marker(md_path.read_text(encoding="utf-8"))}
    if not pages:
        abort(404)
    numbers = sorted(pages)
    page = request.args.get("page", type=int) or numbers[0]
    if page not in pages:
        page = min(numbers, key=lambda n: abs(n - page))
    idx = numbers.index(page)

    page_md = PAGE_NOISE_RE.sub("", pages[page]).strip()
    html = _render_markdown(page_md, doc_id, doc_dir) if page_md else ""
    edits, decorative = _editable_descriptions(db_path, row, doc_dir, page_md, page)
    html = _add_decorative_buttons(html, {e["file"] for e in edits})
    saved_text = irrelevant.load(doc_dir, row["pdf_stem"]).get(page)
    is_irrelevant = saved_text is not None and not page_md  # nur solange die Seite leer ist
    return render_template(
        "compare.html",
        document=row,
        page=page,
        first=numbers[0],
        last=numbers[-1],
        prev_page=numbers[idx - 1] if idx > 0 else None,
        next_page=numbers[idx + 1] if idx + 1 < len(numbers) else None,
        content=html,
        page_markdown=page_md,
        is_irrelevant=is_irrelevant,
        can_restore=is_irrelevant and bool(saved_text and saved_text.strip()),
        edits=edits,
        decorative=decorative,
    )


def _editable_descriptions(db_path, row, doc_dir, page_md: str, page: int) -> tuple[list[dict], list[dict]]:
    """Beschreibungen der Bilder einer Seite für das Bearbeiten (leer, wenn Cache oder Sicherung fehlen)."""
    stem = row["pdf_stem"]
    if not row["describe_images"] or not jobs.has_image_links_backup(doc_dir, stem):
        return [], []
    cache_path = doc_dir / f"{stem}.image_descriptions.json"
    if not cache_path.exists():
        return [], []
    try:
        fingerprint = vision_settings.resolve_config(db_path, row["vision_backend"]).fingerprint()
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (VisionUnavailable, json.JSONDecodeError):
        return [], []

    by_name = _images_by_name(doc_dir)
    files_base = url_for("main.serve_file", doc_id=row["id"], filename="")

    def image_url(name: str) -> str | None:
        return files_base + _pick_image(by_name[name], page) if name in by_name else None

    edits = []
    for line in page_md.splitlines():
        m = IMAGE_BLOCK_HEADER_RE.match(line)
        found = find_cache_entry(cache, m.group(1), fingerprint) if m else None
        if found and not found[1].get("text", "").startswith(SYMBOL_PREFIX) and found[1].get("text") != DECORATIVE_MARKER:
            entry = found[1]
            edits.append({"file": m.group(1), "text": entry.get("text", ""), "table": entry.get("table"),
                          "edited": bool(entry.get("edited")), "url": image_url(m.group(1))})

    # Als dekorativ entfernte Bilder stehen nicht mehr im Markdown, sondern nur noch in der Sicherung
    decorative = []
    backup = image_links_path(doc_dir / f"{stem}.md").read_text(encoding="utf-8")
    for number, text in split_by_page_marker(backup):
        if number != page:
            continue
        for ref in IMAGE_REF_RE.findall(text):
            name = ref.replace("\\", "/").rsplit("/", 1)[-1]
            found = find_cache_entry(cache, name, fingerprint)
            if found and found[1].get("text") == DECORATIVE_MARKER and all(d["file"] != name for d in decorative):
                decorative.append({"file": name, "url": image_url(name), "has_original": bool(found[1].get("before_decorative"))})
    return edits, decorative


@bp.route("/documents/<doc_id>/image-description", methods=["POST"])
def edit_image_description(doc_id):
    """Beschreibung eines Bildes von Hand ändern: Cache aktualisieren, Markdown ohne Modellaufruf neu erzeugen."""
    db_path, _uploads_dir, output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    page = request.form.get("page", type=int)
    back = redirect(url_for("main.compare", doc_id=doc_id, page=page) if page else url_for("main.index"))
    if row["status"] != "done":
        return back

    doc_dir = _doc_dir(output_dir, doc_id, row["pdf_stem"])
    try:
        fingerprint = vision_settings.resolve_config(db_path, row["vision_backend"]).fingerprint()
    except VisionUnavailable as e:
        flash(f"Nicht gespeichert: {e}", "error")
        return back
    action = request.form.get("action", "save")
    if action == "restore":
        if request.form.get("file", "") not in _images_by_name(doc_dir):
            flash(
                "Nicht wiederhergestellt: Die Bilddatei fehlt (vermutlich beim Aufräumen gelöscht). "
                "Bitte das PDF neu hochladen.",
                "error",
            )
            return back
        if restore_cached_description(doc_dir, row["pdf_stem"], request.form.get("file", ""), fingerprint):
            # Die ursprüngliche Beschreibung war gesichert: ohne Modellaufruf wieder einsetzen
            try:
                jobs.rebuild_from_cache(db_path, output_dir, doc_id, page)
                flash("Bild mit der ursprünglichen Beschreibung wiederhergestellt (kein neuer Modellaufruf).", "success")
            except CacheMiss as e:
                flash(f"Wiederhergestellt, aber das Markdown wurde nicht neu erzeugt: Für {e} fehlt die Beschreibung im Cache.", "error")
            return back
        # Nichts gesichert (vom Modell als dekorativ eingestuft): Eintrag verwerfen, das Bild wird im Hintergrund neu beschrieben
        if not drop_cached_description(doc_dir, row["pdf_stem"], request.form.get("file", "")):
            flash("Nicht wiederhergestellt: Das Bild wurde im Cache nicht gefunden.", "error")
            return back
        db.requeue_document(db_path, doc_id)
        jobs.enqueue(doc_id, redescribe=True, backend=row["vision_backend"], page=page)
        return redirect(url_for("main.index"))
    text = DECORATIVE_MARKER if action == "decorative" else request.form.get("text", "")
    table = None if action == "decorative" else request.form.get("table")
    if not text.strip():
        flash("Nicht gespeichert: Die Beschreibung darf nicht leer sein.", "error")
        return back
    if not edit_cached_description(doc_dir, row["pdf_stem"], request.form.get("file", ""), fingerprint, text, table):
        flash("Nicht gespeichert: Das Bild wurde im Cache nicht gefunden.", "error")
        return back
    try:
        jobs.rebuild_from_cache(db_path, output_dir, doc_id, page)
    except CacheMiss as e:
        flash(
            f"Gespeichert, aber das Markdown wurde nicht neu erzeugt: Für {e} fehlt die Beschreibung im Cache. "
            "Bitte zuerst „Bilder neu beschreiben“ ausführen.",
            "error",
        )
    return back


@bp.route("/documents/<doc_id>/page-content", methods=["POST"])
def edit_page_content(doc_id):
    """Markdown einer einzelnen Seite ersetzen oder die Seite als irrelevant leeren. Nur der Abschnitt
    dieser Seite (zwischen ihren Seitenmarkern) ändert sich, alle anderen Seiten bleiben unverändert."""
    db_path, _uploads_dir, output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    page = request.form.get("page", type=int)
    if row["status"] != "done" or page is None:
        abort(404)
    back = redirect(url_for("main.compare", doc_id=doc_id, page=page))

    action = request.form.get("action", "save")
    doc_dir = _doc_dir(output_dir, doc_id, row["pdf_stem"])
    stem = row["pdf_stem"]
    md_path = doc_dir / f"{stem}.md"
    text = md_path.read_text(encoding="utf-8")
    current = BLOCK_MARKER_RE.sub("", dict(split_by_page_marker(text)).get(page, "")).strip()

    if action == "restore":
        saved = irrelevant.load(doc_dir, stem).get(page, "")
        if not saved.strip():
            flash(f"Seite {page}: Es ist kein gesicherter Text vorhanden.", "error")
            return back
        content = saved
    elif action == "irrelevant":
        content = ""
    else:
        content = sanitize_markdown(request.form.get("content", ""))
    if PAGE_MARKER_RE.search(content):
        flash("Nicht gespeichert: Der Seiteninhalt darf keinen Seitenmarker (<!-- Seite N -->) enthalten.", "error")
        return back

    try:
        new_text = replace_page_content(text, page, content)
    except ValueError as e:
        flash(f"Nicht gespeichert: {e}", "error")
        return back
    if action == "irrelevant":
        irrelevant.mark(doc_dir, stem, page, current)  # Text vor dem Leeren sichern
    md_path.write_text(new_text, encoding="utf-8")
    if action == "restore" or (action == "save" and content.strip()):
        irrelevant.clear(doc_dir, stem, page)  # Seite hat wieder Inhalt: nicht mehr irrelevant
    flash(
        {"irrelevant": f"Seite {page} als irrelevant geleert (der Text ist gesichert und lässt sich wiederherstellen).",
         "restore": f"Seite {page}: Text wiederhergestellt."}.get(action, f"Seite {page} gespeichert."),
        "success",
    )
    return back


@bp.route("/documents/<doc_id>/pdfpage/<int:page>.png")
def pdf_page_image(doc_id, page):
    """Rendert eine Seite der Original-PDF als PNG (für den Seitenvergleich)."""
    import pypdfium2 as pdfium

    db_path, uploads_dir, _output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    pdf_path = next((uploads_dir / doc_id).glob("*.pdf"), None)
    if pdf_path is None:
        abort(404)
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        if not 1 <= page <= len(pdf):
            abort(404)
        image = pdf[page - 1].render(scale=1.6).to_pil()
    finally:
        pdf.close()
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    response = send_file(buffer, mimetype="image/png")
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response


@bp.route("/documents/<doc_id>/edit", methods=["GET"])
def edit(doc_id):
    db_path, _uploads_dir, output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    if row["status"] != "done":
        abort(404)

    doc_dir = _doc_dir(output_dir, doc_id, row["pdf_stem"])
    md_path = doc_dir / f"{row['pdf_stem']}.md"
    if not md_path.exists():
        abort(404)

    return render_template("edit.html", document=row, content=md_path.read_text(encoding="utf-8"))


@bp.route("/documents/<doc_id>/edit", methods=["POST"])
def save_edit(doc_id):
    db_path, _uploads_dir, output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    if row["status"] != "done":
        abort(404)

    doc_dir = _doc_dir(output_dir, doc_id, row["pdf_stem"])
    md_path = doc_dir / f"{row['pdf_stem']}.md"
    # sanitize_markdown normalisiert u. a. die Zeilenenden, die Browser beim
    # Absenden eines <textarea>-Formulars auf CRLF vereinheitlichen - ohne das
    # würde Python unter Windows beim Schreiben zusätzlich "\r\n" -> "\r\r\n"
    # übersetzen, was beim nächsten Einlesen eine Leerzeile pro Zeile erzeugt.
    md_path.write_text(sanitize_markdown(request.form.get("content", "")), encoding="utf-8")

    return redirect(url_for("main.preview", doc_id=doc_id))


@bp.route("/documents/<doc_id>/cleanup", methods=["GET", "POST"])
def cleanup(doc_id):
    """Nicht mehr verwendete Bilddateien (z. B. als dekorativ entfernte) auf ausdrücklichen Wunsch löschen."""
    db_path, _uploads_dir, output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    if row["status"] != "done":
        abort(404)
    doc_dir = _doc_dir(output_dir, doc_id, row["pdf_stem"])
    md_path = doc_dir / f"{row['pdf_stem']}.md"
    if request.method == "POST":
        deleted = prune_unused_images(md_path) if (doc_dir / "chunks_md").is_dir() else 0
        storage.invalidate()
        flash(f"{deleted} nicht verwendete Bilddatei(en) gelöscht.", "success")
        return redirect(url_for("main.index"))

    files = unused_images(md_path)
    size = sum(p.stat().st_size for p in files)
    files_base = url_for("main.serve_file", doc_id=doc_id, filename="")
    samples = [files_base + p.relative_to(doc_dir).as_posix() for p in files[:12]]
    return render_template("cleanup.html", document=row, count=len(files), size_kb=round(size / 1024), samples=samples)


@bp.route("/documents/<doc_id>/files/<path:filename>")
def serve_file(doc_id, filename):
    db_path, _uploads_dir, output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    doc_dir = _doc_dir(output_dir, doc_id, row["pdf_stem"])
    return send_from_directory(doc_dir, filename)


@bp.route("/documents/<doc_id>/download")
def download(doc_id):
    db_path, _uploads_dir, output_dir = _paths()
    row = _doc_or_404(db_path, doc_id)
    if row["status"] != "done":
        abort(404)

    doc_dir = _doc_dir(output_dir, doc_id, row["pdf_stem"])
    if request.args.get("format") == "md":
        return send_file(doc_dir / f"{row['pdf_stem']}.md", as_attachment=True)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in doc_dir.rglob("*"):
            if path.is_file() and not path.name.endswith((".image_links.md", irrelevant.SUFFIX)):
                zf.write(path, path.relative_to(doc_dir))
    buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name=f"{row['pdf_stem']}.zip")


@bp.route("/settings")
def settings():
    db_path, _uploads_dir, _output_dir = _paths()
    terms = db.list_redaction_terms(db_path)
    host = vision_settings.ollama_host(db_path)
    ollama = vision_settings.query_ollama(host)
    selected = db.get_setting(db_path, vision_settings.KEY_LOCAL_MODEL) or ""
    return render_template(
        "settings.html",
        terms=terms,
        ollama=ollama,
        selected_model=selected,
        ocr_model=db.get_setting(db_path, vision_settings.KEY_OCR_MODEL) or "",
        auto_ocr_model=vision_settings.auto_ocr_model(ollama),
        local_problem=vision_settings.local_problem(db_path, ollama) if selected else None,
        external=vision_settings.external_settings(db_path),
    )


@bp.route("/settings/vision/local", methods=["POST"])
def save_local_vision():
    db_path, _uploads_dir, _output_dir = _paths()
    host = request.form.get("ollama_host", "").strip().rstrip("/")
    if host and not host.startswith(("http://", "https://")):
        host = "http://" + host
    db.set_setting(db_path, vision_settings.KEY_OLLAMA_HOST, "" if host == vision_settings.DEFAULT_OLLAMA_HOST else host)

    status = vision_settings.query_ollama(vision_settings.ollama_host(db_path))
    model = request.form.get("model", "").strip()
    if status.error:
        flash(status.error, "error")
    elif not status.has_vision_model(model):
        flash(f"„{model}“ ist in Ollama nicht (mehr) als Vision-Modell vorhanden. Bitte aus der Liste wählen.", "error")
    else:
        db.set_setting(db_path, vision_settings.KEY_LOCAL_MODEL, model)
        flash(f"Ollama-Modell „{model}“ gespeichert.", "info")

    ocr_model = request.form.get("ocr_model", "").strip()
    if not status.error:
        if not ocr_model:
            db.set_setting(db_path, vision_settings.KEY_OCR_MODEL, "")  # automatisch
        elif ocr_model == vision_settings.OCR_NONE:
            db.set_setting(db_path, vision_settings.KEY_OCR_MODEL, vision_settings.OCR_NONE)
        elif status.has_vision_model(ocr_model):
            db.set_setting(db_path, vision_settings.KEY_OCR_MODEL, ocr_model)
        else:
            flash(f"OCR-Modell „{ocr_model}“ ist in Ollama nicht vorhanden.", "error")
    return redirect(url_for("main.settings"))


@bp.route("/settings/vision/external", methods=["POST"])
def save_external_vision():
    db_path, _uploads_dir, _output_dir = _paths()
    form = request.form
    if form.get("clear") == "on":
        for key in (vision_settings.KEY_EXT_URL, vision_settings.KEY_EXT_MODEL, vision_settings.KEY_EXT_KEY):
            db.set_setting(db_path, key, "")
        flash("Externes Modell entfernt.", "info")
        return redirect(url_for("main.settings"))

    base_url = form.get("base_url", "").strip()
    model = form.get("model", "").strip()
    if not (base_url.startswith(("http://", "https://")) and model):
        flash("Für ein externes Modell werden eine URL (http/https) und ein Modellname benötigt.", "error")
        return redirect(url_for("main.settings"))

    db.set_setting(db_path, vision_settings.KEY_EXT_URL, base_url.rstrip("/"))
    db.set_setting(db_path, vision_settings.KEY_EXT_MODEL, model)
    api_key = form.get("api_key", "").strip()
    if api_key:  # leer = vorhandenen Key behalten
        db.set_setting(db_path, vision_settings.KEY_EXT_KEY, api_key)
    flash(f"Externes Modell „{model}“ gespeichert.", "info")
    return redirect(url_for("main.settings"))


@bp.route("/settings/terms", methods=["POST"])
def add_term():
    db_path, _uploads_dir, _output_dir = _paths()
    db.add_redaction_term(
        db_path,
        request.form.get("term", ""),
        datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    return redirect(url_for("main.settings"))


@bp.route("/settings/terms/<int:term_id>/delete", methods=["POST"])
def delete_term(term_id):
    db_path, _uploads_dir, _output_dir = _paths()
    db.delete_redaction_term(db_path, term_id)
    return redirect(url_for("main.settings"))


@bp.route("/api/documents/status")
def api_status():
    db_path, _uploads_dir, _output_dir = _paths()
    documents = db.list_documents(db_path)
    return jsonify(
        [
            {
                "id": row["id"],
                "status": row["status"],
                "error_message": row["error_message"],
                "original_filename": row["original_filename"],
                "progress_done": row["progress_done"],
                "progress_total": row["progress_total"],
                "progress_label": row["progress_label"],
                "pause_requested": bool(row["pause_requested"]),
            }
            for row in documents
        ]
    )
