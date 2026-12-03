import io
import re
import shutil
import uuid
import zipfile
from datetime import datetime, timezone

import markdown as markdown_lib
from cli import DEFAULT_CHUNK_SIZE, prune_unused_images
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
from markdown_utils import sanitize_markdown
from werkzeug.utils import secure_filename

from . import db, jobs, vision_settings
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


def _show_described_images(md_text: str, doc_dir) -> str:
    """Setzt in der Vorschau das Originalbild vor jeden Bildbeschreibungs-Block
    (die Datei im Markdown bleibt unverändert; im Markdown steht nur der Text)."""
    if "Quelle: " not in md_text:
        return md_text
    by_name = {}
    for path in doc_dir.rglob("*"):
        if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp"}:
            by_name.setdefault(path.name, path.relative_to(doc_dir).as_posix())

    out = []
    for line in md_text.splitlines():
        m = IMAGE_BLOCK_HEADER_RE.match(line)
        if m and m.group(1) in by_name:
            out += [f"![{m.group(1)}]({by_name[m.group(1)]})", ""]
        out.append(line)
    return "\n".join(out)


def _doc_or_404(db_path, doc_id):
    row = db.get_document(db_path, doc_id)
    if row is None:
        abort(404)
    return row


@bp.route("/")
def index():
    db_path, _uploads_dir, _output_dir = _paths()
    keyword_filter = request.args.get("keyword") or None
    documents = db.list_documents(db_path, keyword_filter)
    all_keywords = db.distinct_keywords(db_path)
    vision = _vision_overview(db_path)
    return render_template(
        "index.html",
        vision=vision,
        documents=documents,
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


@bp.route("/documents/<doc_id>/delete", methods=["POST"])
def delete(doc_id):
    db_path, uploads_dir, output_dir = _paths()
    _doc_or_404(db_path, doc_id)
    shutil.rmtree(uploads_dir / doc_id, ignore_errors=True)
    shutil.rmtree(output_dir / doc_id, ignore_errors=True)
    db.delete_document(db_path, doc_id)
    return redirect(url_for("main.index"))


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

    md_text = md_path.read_text(encoding="utf-8")
    md_text = _show_described_images(md_text, doc_dir)
    md_text, math_store = protect_math(md_text)
    html = markdown_lib.markdown(md_text, extensions=["tables", "fenced_code", "nl2br"])
    html = restore_math(html, math_store)
    html = IMAGE_BLOCK_HTML_RE.sub(lambda m: '<p class="image-desc">' + m.group(0)[3:], html)

    files_base = url_for("main.serve_file", doc_id=doc_id, filename="")
    html = IMG_SRC_RE.sub(lambda m: f"{m.group(1)}{files_base}{m.group(2)}{m.group(3)}", html)

    return render_template("preview.html", document=row, content=html)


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

    try:
        prune_unused_images(md_path)
    except FileNotFoundError as e:
        print(f"Warnung beim Aufräumen nach manueller Bearbeitung: {e}")

    return redirect(url_for("main.preview", doc_id=doc_id))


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
            if path.is_file():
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
            db.set_setting(db_path, vision_settings.KEY_OCR_MODEL, "")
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
            }
            for row in documents
        ]
    )
