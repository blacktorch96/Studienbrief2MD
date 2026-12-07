import queue
import threading
from datetime import datetime, timezone
from pathlib import Path

from cli import convert_pdf, image_links_path, rebuild_page, redescribe_images, write_image_manifest
from converter import build_docling_converter
from markdown_utils import used_image_paths
from pause import ConversionPaused
from quality import add_image_results, load_quality, merge_page_image_results, write_quality

from . import db, vision_settings
from .redaction import apply_redactions

_job_queue: "queue.Queue[tuple[str, bool, str | None, int | None]]" = queue.Queue()
_converter = None
_converter_lock = threading.Lock()
_worker_started = False
_redescribing: set[str] = set()  # Neubeschreibungen laufen/warten: nicht pausierbar (das Dokument ist schon fertig)
_worker_lock = threading.Lock()


def _get_converter():
    global _converter
    with _converter_lock:
        if _converter is None:
            print("Lade Docling-Modelle (einmalig)...")
            _converter = build_docling_converter()
        return _converter


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def has_image_links_backup(doc_dir: Path, pdf_stem: str) -> bool:
    return image_links_path(doc_dir / f"{pdf_stem}.md").exists()


def is_redescribing(doc_id: str) -> bool:
    return doc_id in _redescribing


def _run_redescribe(db_path: Path, output_dir: Path, doc_id: str, backend: str, page: int | None = None) -> None:
    """Bildstufe auf dem fertigen Dokument wiederholen; schlägt sie fehl, bleibt das Dokument unverändert."""
    row = db.get_document(db_path, doc_id)
    if row is None:
        return
    vision = vision_settings.resolve_config(db_path, backend)
    db.update_status(db_path, doc_id, "converting")
    _rebuild_markdown(
        db_path, output_dir, row, vision, page=page,
        progress=lambda done, total, label: db.update_progress(db_path, doc_id, done, total, label),
    )
    db.set_image_description(db_path, doc_id, backend)
    db.update_status(db_path, doc_id, "done", finished_at=_now())


def _rebuild_markdown(
    db_path: Path, output_dir: Path, row, vision, progress=None, cache_only: bool = False, page: int | None = None
) -> None:
    """Markdown aus der Sicherung mit Bildverknüpfungen neu aufbauen (Schwärzungen und Qualität
    werden aktualisiert). Mit `page` wird nur diese Seite ersetzt, alle anderen bleiben (auch von Hand
    bearbeitet) unverändert. Bei einem Fehler bleibt das bisherige Markdown erhalten."""
    doc_dir = output_dir / row["id"] / row["pdf_stem"]
    md_path = doc_dir / f"{row['pdf_stem']}.md"
    previous = md_path.read_text(encoding="utf-8")
    try:
        if page is None:
            described = redescribe_images(md_path, vision, progress=progress, cache_only=cache_only)
        else:
            described = rebuild_page(md_path, page, vision, progress=progress, cache_only=cache_only)
    except Exception:
        md_path.write_text(previous, encoding="utf-8")
        raise
    _apply_global_redactions(db_path, doc_dir, row["pdf_stem"], rewrite_manifest=False)

    quality = load_quality(doc_dir, row["pdf_stem"]) or {}
    if page is None:
        add_image_results(quality, len(described.failed), True, described.uncertain)
    else:
        merge_page_image_results(quality, page, len(described.failed), described.uncertain)
    write_quality(doc_dir, row["pdf_stem"], quality)


def rebuild_from_cache(db_path: Path, output_dir: Path, doc_id: str, page: int | None = None) -> None:
    """Markdown nach einer Änderung im Bild-Cache neu erzeugen, ohne Modellaufruf
    (wirft CacheMiss, wenn für ein Bild kein Cache-Eintrag zur aktuellen Konfiguration existiert)."""
    row = db.get_document(db_path, doc_id)
    vision = vision_settings.resolve_config(db_path, row["vision_backend"])
    _rebuild_markdown(db_path, output_dir, row, vision, cache_only=True, page=page)


def _worker_loop(db_path: Path, uploads_dir: Path, output_dir: Path) -> None:
    while True:
        doc_id, redescribe, backend, page = _job_queue.get()
        try:
            if redescribe:
                _run_redescribe(db_path, output_dir, doc_id, backend, page)
            else:
                _run_job(db_path, uploads_dir, output_dir, doc_id)
        except Exception as e:
            if redescribe:
                # Das Dokument selbst ist weiter brauchbar: wieder "Fertig", Fehler nur als Hinweis
                db.update_status(db_path, doc_id, "done", finished_at=_now())
                print(f"FEHLER beim erneuten Beschreiben von {doc_id}: {e}")
            else:
                db.update_status(db_path, doc_id, "error", error_message=str(e), finished_at=_now())
                print(f"FEHLER bei Dokument {doc_id}: {e}")
        finally:
            if redescribe:
                _redescribing.discard(doc_id)
            _job_queue.task_done()


def _run_job(db_path: Path, uploads_dir: Path, output_dir: Path, doc_id: str) -> None:
    row = db.get_document(db_path, doc_id)
    if row is None or row["status"] not in ("queued", "converting"):
        return  # gelöscht oder (während des Wartens) pausiert
    if row["pause_requested"]:
        db.update_status(db_path, doc_id, "paused")
        return

    # Bildbeschreibung vorab prüfen: Ein inzwischen gelöschtes Ollama-Modell soll
    # nicht erst nach der (langen) Konvertierung auffallen.
    vision = None
    if row["describe_images"]:
        vision = vision_settings.resolve_config(db_path, row["vision_backend"])

    db.update_status(db_path, doc_id, "converting")
    converter = _get_converter()

    pdf_path = next((uploads_dir / doc_id).glob("*.pdf"))
    doc_output_dir = output_dir / doc_id

    def progress(done: int, total: int, label: str) -> None:
        db.update_progress(db_path, doc_id, done, total, label)

    try:
        convert_pdf(
            pdf_path=pdf_path,
            converter=converter,
            output_dir=doc_output_dir,
            chunk_size=row["chunk_size"],
            keep_chunks=False,
            force=False,
            vision=vision,
            progress=progress,
            should_pause=lambda: db.pause_requested(db_path, doc_id),
        )
    except ConversionPaused:
        db.update_status(db_path, doc_id, "paused")
        print(f"Dokument {doc_id} pausiert (Zwischenstand bleibt erhalten).")
        return

    _apply_global_redactions(
        db_path, doc_output_dir / row["pdf_stem"], row["pdf_stem"], rewrite_manifest=not row["describe_images"]
    )

    db.update_status(db_path, doc_id, "done", finished_at=_now())


def _apply_global_redactions(db_path: Path, doc_dir: Path, pdf_stem: str, rewrite_manifest: bool = True) -> None:
    """Entfernt die global hinterlegten Begriffe (Namen, E-Mail-Adressen, ...)
    aus dem fertigen Markdown und schreibt bei Änderungen das Bild-Manifest
    neu (falls dadurch eine Bildreferenz weggefallen ist)."""
    terms = [row["term"] for row in db.list_redaction_terms(db_path)]
    if not terms:
        return

    md_path = doc_dir / f"{pdf_stem}.md"
    md_text = md_path.read_text(encoding="utf-8")
    redacted = apply_redactions(md_text, terms)
    if redacted == md_text:
        return

    md_path.write_text(redacted, encoding="utf-8")
    # Nach der Bildbeschreibung stehen keine Bildverknüpfungen mehr im Markdown;
    # das Manifest (Originalbilder) bleibt dann unverändert.
    if rewrite_manifest:
        write_image_manifest(doc_dir, pdf_stem, used_image_paths(redacted))


def start_worker(db_path: Path, uploads_dir: Path, output_dir: Path) -> None:
    """Startet den Hintergrund-Worker (einmalig) und reiht liegen gebliebene
    Jobs (z. B. nach einem Absturz/Neustart) erneut ein."""
    global _worker_started
    with _worker_lock:
        if _worker_started:
            return
        _worker_started = True
        thread = threading.Thread(
            target=_worker_loop, args=(db_path, uploads_dir, output_dir), daemon=True
        )
        thread.start()

    for row in db.list_pending(db_path):
        if row["pause_requested"]:
            db.update_status(db_path, row["id"], "paused")  # Pause war angefordert, bevor der Server beendet wurde
            continue
        if row["status"] == "converting":
            db.update_status(db_path, row["id"], "queued")
        _job_queue.put((row["id"], False, None, None))


def enqueue(doc_id: str, redescribe: bool = False, backend: str | None = None, page: int | None = None) -> None:
    if redescribe:
        _redescribing.add(doc_id)
    _job_queue.put((doc_id, redescribe, backend, page))
