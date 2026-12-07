import argparse
import re
import shutil
import time
from pathlib import Path

from docling.document_converter import DocumentConverter

from boilerplate import find_boilerplate, strip_boilerplate
from converter import (
    audit_page_text_coverage,
    build_docling_converter,
    convert_chunk_pdf_to_markdown,
    get_ocr_converter,
    load_chunk_positions,
    looks_scanned,
    page_missing_words,
)
from image_checks import find_ocr_model
from headings import fix_heading_levels, read_outline
from image_describe import VisionConfig, describe_images_in_markdown, print_summary
from markdown_utils import (
    PAGE_MARKER_RE,
    UNDECODED_FORMULA_MARKER,
    merge_split_tables,
    normalize_formulas,
    prefix_image_paths,
    sanitize_markdown,
    split_by_page_marker,
    used_image_paths,
    wrap_block,
)
from pause import ConversionPaused
from telemetry import memory_text
from pdf_chunks import split_pdf_into_chunks
from quality import add_image_results, build_quality, problems, write_quality

DEFAULT_OUTPUT_DIR = Path("data/cli/output")
DEFAULT_CHUNK_SIZE = 8  # Startwert für große/problematische PDFs

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".svg", ".webp"}
# Bewusst breiter als markdown_utils.IMAGE_LINE_RE (das nur eigenständige
# Bildzeilen matcht): Beim Löschen soll jede noch irgendwo referenzierte
# Bilddatei als "verwendet" gelten, auch wenn die Referenz z. B. beim
# manuellen Bearbeiten in eine Textzeile gerutscht ist.
IMAGE_REF_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
VECTOR_IMAGE_RE = re.compile(r"/vector_p\d+_\d+\.png")
DESCRIBED_IMAGE_RE = re.compile(r"Quelle: ([^\]\s]+)\]")


def image_links_path(md_path: Path) -> Path:
    """Sicherung des Markdowns mit Bildverknüpfungen (vor dem Ersetzen durch Beschreibungen)."""
    return md_path.with_name(f"{md_path.stem}.image_links.md")


def redescribe_images(md_path: Path, vision: VisionConfig, progress=None, cache_only: bool = False):
    """Beschreibt die Bilder eines Dokuments erneut: stellt das Markdown mit den
    Bildverknüpfungen aus der Sicherung wieder her und führt die Bildstufe noch einmal aus
    (der Cache beschleunigt unveränderte Bilder; Änderungen am Modell oder OCR-Modell
    führen zu neuen Beschreibungen). Manuelle Änderungen am Markdown gehen dabei verloren.
    Mit `cache_only` wird kein Modell aufgerufen (fehlt ein Bild im Cache: CacheMiss)."""
    backup = image_links_path(md_path)
    if not backup.exists():
        raise FileNotFoundError(
            "Keine Sicherung mit Bildverknüpfungen vorhanden (das Dokument wurde vor dieser Funktion "
            "konvertiert) - bitte das PDF einmal neu hochladen."
        )
    shutil.copyfile(backup, md_path)
    return describe_images_in_markdown(md_path, vision, progress=progress, cache_only=cache_only)


def _page_span(text: str, page: int) -> tuple[int, int] | None:
    """Anfang und Ende des Abschnitts einer Seite (von ihrem Marker bis zum nächsten)."""
    matches = list(PAGE_MARKER_RE.finditer(text))
    for idx, m in enumerate(matches):
        if int(m.group(1)) == page:
            return m.start(), matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
    return None


def rebuild_page(md_path: Path, page: int, vision: VisionConfig, progress=None, cache_only: bool = False):
    """Beschreibt nur die Bilder einer Seite erneut: Der Abschnitt dieser Seite wird aus der
    Sicherung mit Bildverknüpfungen neu aufgebaut und ersetzt den Abschnitt im aktuellen Markdown.
    Alle anderen Seiten (auch von Hand bearbeitete) bleiben unverändert."""
    backup = image_links_path(md_path)
    if not backup.exists():
        raise FileNotFoundError("Keine Sicherung mit Bildverknüpfungen vorhanden - bitte das PDF neu hochladen.")
    backup_text = backup.read_text(encoding="utf-8")
    source = _page_span(backup_text, page)
    current = md_path.read_text(encoding="utf-8")
    target = _page_span(current, page)
    if source is None or target is None:
        raise ValueError(f"Seite {page} wurde im Markdown nicht gefunden.")

    # Die letzte Überschrift vor der Seite als Kontext für die Beschreibung mitgeben (wird danach wieder entfernt)
    heading = ""
    for line in backup_text[: source[0]].splitlines():
        if re.match(r"#{1,6}\s", line):
            heading = line
    section = backup_text[source[0] : source[1]]
    tmp = md_path.with_name(f"{md_path.stem}.page_tmp.md")
    tmp.write_text((heading + "\n\n" if heading else "") + section, encoding="utf-8")
    try:
        result = describe_images_in_markdown(
            tmp, vision, progress=progress, cache_only=cache_only, cache_stem=md_path.stem
        )
        new_section = tmp.read_text(encoding="utf-8")
    finally:
        tmp.unlink(missing_ok=True)
    if heading and new_section.startswith(heading):
        new_section = new_section[len(heading):].lstrip("\n")
    new_section = new_section.rstrip("\n") + "\n\n"
    rebuilt = current[: target[0]] + new_section + current[target[1]:]
    md_path.write_text(re.sub(r"\n{3,}", "\n\n", rebuilt), encoding="utf-8")
    return result


def collect_pdf_paths(input_path: Path) -> list[Path]:
    """
    Liefert die zu verarbeitenden PDF-Pfade: entweder die Datei selbst
    oder (bei einem Ordner) alle direkt darin liegenden *.pdf-Dateien.
    """
    if input_path.is_dir():
        return sorted(input_path.glob("*.pdf"))
    return [input_path]


def cleanup_chunks(pdf_output_dir: Path, chunk_md_dir: Path, used_images: set[Path]) -> None:
    """
    Entfernt alle Block-Zwischendateien (PDFs, Markdown, Positions-JSON), die
    nach einem erfolgreichen Lauf nicht mehr benötigt werden, sowie Bilder,
    die im Gesamtdokument nicht (mehr) referenziert werden (z. B. als
    Kopf-/Fußzeile entfernte Logos). Nur die tatsächlich verwendeten Bilder
    bleiben erhalten.
    """
    shutil.rmtree(pdf_output_dir / "chunks_pdf", ignore_errors=True)

    for path in chunk_md_dir.glob("*.md"):
        path.unlink(missing_ok=True)
    for path in chunk_md_dir.glob("*.positions.json"):
        path.unlink(missing_ok=True)

    for artifacts_dir in chunk_md_dir.glob("*_artifacts"):
        if not artifacts_dir.is_dir():
            continue
        for image_path in artifacts_dir.iterdir():
            if image_path.resolve() not in used_images:
                image_path.unlink(missing_ok=True)
        if not any(artifacts_dir.iterdir()):
            artifacts_dir.rmdir()


def write_image_manifest(pdf_output_dir: Path, pdf_stem: str, image_paths: list[str]) -> Path:
    """
    Schreibt eine CSV-Manifest-Datei mit allen im Gesamtdokument referenzierten
    Bildern und ob die jeweilige Datei tatsächlich existiert - zur Kontrolle,
    ob alle Bildverweise gültig sind (z. B. nach dem Aufräumen).
    """
    manifest_path = pdf_output_dir / f"{pdf_stem}.manifest.csv"
    lines = ["nr;markdown_pfad;existiert"]
    for idx, image_path in enumerate(image_paths, start=1):
        exists = (pdf_output_dir / image_path).exists()
        lines.append(f"{idx};{image_path};{exists}")
    manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest_path


def write_page_audit(
    pdf_output_dir: Path,
    pdf_stem: str,
    page_warnings: list[tuple[int, list[str]]],
    running_titles: list[tuple[str, list[int]]],
    likely_in_image: list[tuple[int, list[str]]],
) -> Path | None:
    """
    Schreibt eine Warnliste für Seiten, auf denen auffällig viel Text im
    Vergleich zur PDF-Rohextraktion zu fehlen scheint (siehe
    converter.audit_page_text_coverage) - kein automatischer Fix, nur ein
    Hinweis zur manuellen Prüfung. Drei Abschnitte nach Priorität: Einzelfunde
    (hoch), vermutlich laufende Abschnittstitel (niedrig, zu einer Notiz pro
    Cluster zusammengefasst) und vermutlich als Bild/Diagramm sichtbarer Text
    (niedrig). Schreibt nichts, wenn es keine Auffälligkeiten gibt.
    """
    if not page_warnings and not running_titles and not likely_in_image:
        return None
    audit_path = pdf_output_dir / f"{pdf_stem}.page_audit.txt"
    lines = []
    if page_warnings:
        lines.append("## Einzelfunde")
        lines.append("")
        for page_no, missing_words in sorted(page_warnings):
            lines.append(f"Seite {page_no}: {len(missing_words)} Wörter evtl. fehlend - {', '.join(missing_words)}")
        lines.append("")
    if running_titles:
        lines.append("## Vermutlich laufende Abschnittstitel (niedrige Priorität)")
        lines.append("")
        for word, pages in running_titles:
            page_range = f"{pages[0]}-{pages[-1]}" if len(pages) > 1 else str(pages[0])
            lines.append(f"Seiten {page_range}: \"{word}\" auf {len(pages)} Seiten evtl. fehlend")
        lines.append("")
    if likely_in_image:
        lines.append("## Vermutlich als Bild/Diagramm sichtbar, nicht als Text (niedrige Priorität)")
        lines.append("")
        for page_no, missing_words in sorted(likely_in_image):
            lines.append(f"Seite {page_no}: {len(missing_words)} Wörter evtl. fehlend - {', '.join(missing_words)}")
    audit_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return audit_path


def resolve_prune_target(input_path: Path) -> Path:
    """
    Ermittelt die Markdown-Datei für --prune-images: entweder direkt eine
    .md-Datei oder ein Dokument-Ausgabeordner, der `<ordnername>.md` enthält.
    """
    if input_path.is_file() and input_path.suffix.lower() == ".md":
        return input_path
    if input_path.is_dir():
        candidate = input_path / f"{input_path.name}.md"
        if candidate.exists():
            return candidate
        raise FileNotFoundError(
            f"Kein {candidate.name} in {input_path} gefunden - bitte die Markdown-Datei direkt angeben."
        )
    raise FileNotFoundError(
        f"--prune-images erwartet eine Markdown-Datei oder einen Dokument-Ausgabeordner, nicht: {input_path}"
    )


def unused_images(md_path: Path) -> list[Path]:
    """Bilddateien unterhalb von `chunks_md/`, die im Markdown weder verlinkt noch in einer
    Kopfzeile `Quelle: <Dateiname>` genannt sind (z. B. als dekorativ entfernte Bilder).
    Geprüft wird per aufgelöstem Pfad; nur Dateien mit Bild-Endung, nie etwas außerhalb von `chunks_md/`."""
    md_dir = md_path.parent
    chunk_md_dir = md_dir / "chunks_md"
    if not chunk_md_dir.is_dir():
        return []
    md = md_path.read_text(encoding="utf-8")
    referenced = {(md_dir / p.replace("\\", "/")).resolve() for p in IMAGE_REF_RE.findall(md)}
    described_names = set(DESCRIBED_IMAGE_RE.findall(md))
    chunk_root = chunk_md_dir.resolve()
    result = []
    for image_path in sorted(chunk_md_dir.rglob("*")):
        if not image_path.is_file() or image_path.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        resolved = image_path.resolve()
        if chunk_root not in resolved.parents:
            continue  # z. B. Symlink nach außen - sicherheitshalber nie anfassen
        if resolved not in referenced and image_path.name not in described_names:
            result.append(image_path)
    return result


def prune_unused_images(md_path: Path) -> int:
    """
    Löscht die Bilddateien, die `unused_images` findet - für den Workflow, nach der
    Konvertierung Texte und Bildreferenzen aus dem Markdown zu entfernen und anschließend
    die verwaisten Dateien loszuwerden (oder dekorativ entfernte Bilder). Die Verknüpfungen
    in der Sicherung `<name>.image_links.md` werden ebenfalls entfernt, damit sich das
    Dokument weiter neu aufbauen lässt. Leer gewordene Unterordner werden entfernt und das
    Bild-Manifest neu geschrieben. Liefert die Zahl der gelöschten Dateien.
    """
    md_dir = md_path.parent
    chunk_md_dir = md_dir / "chunks_md"
    if not chunk_md_dir.is_dir():
        raise FileNotFoundError(f"Kein chunks_md-Ordner neben {md_path} - nichts zu löschen.")

    unused = unused_images(md_path)
    for image_path in unused:
        print(f"Lösche: {image_path.relative_to(md_dir)}")
        image_path.resolve().unlink()

    backup = image_links_path(md_path)
    if unused and backup.exists():
        gone = {p.resolve() for p in unused}
        kept = [
            line
            for line in backup.read_text(encoding="utf-8").splitlines()
            if not any((md_dir / ref.replace("\\", "/")).resolve() in gone for ref in IMAGE_REF_RE.findall(line))
        ]
        backup.write_text(chr(10).join(kept) + chr(10), encoding="utf-8")

    for directory in sorted((d for d in chunk_md_dir.rglob("*") if d.is_dir()), reverse=True):
        if not any(directory.iterdir()):
            directory.rmdir()

    md = md_path.read_text(encoding="utf-8")
    linked = {(md_dir / r.replace("\\", "/")).resolve() for r in IMAGE_REF_RE.findall(md)}
    described_names = set(DESCRIBED_IMAGE_RE.findall(md))
    described_paths = [
        p.relative_to(md_dir).as_posix()
        for p in sorted(chunk_md_dir.rglob("*"))
        if p.is_file() and p.name in described_names and p.resolve() not in linked
    ]
    manifest_path = write_image_manifest(md_dir, md_path.stem, used_image_paths(md) + described_paths)
    print(f"{len(unused)} nicht mehr referenzierte(s) Bild(er) gelöscht.")
    print(f"Bild-Manifest aktualisiert: {manifest_path.resolve()}")
    return len(unused)


def convert_pdf(
    pdf_path: Path,
    converter: DocumentConverter,
    output_dir: Path,
    chunk_size: int,
    keep_chunks: bool,
    force: bool,
    vision: VisionConfig | None = None,
    review_descriptions: bool = False,
    fix_headings: bool = True,
    progress=None,
    auto_ocr: bool = True,
    vector_regions: bool = True,
    should_pause=None,
) -> dict:
    """
    Konvertiert eine einzelne PDF blockweise nach Markdown und führt die
    Blöcke zu einer Gesamt-Markdown-Datei zusammen. Bereits vorhandene
    Block-Markdown-Dateien werden wiederverwendet (Resume), außer force=True.
    Blöcke ohne auswählbaren Text (Scans) werden automatisch mit OCR konvertiert
    (auto_ocr). `progress(fertig, gesamt, text)` meldet den Fortschritt (z. B. für die
    Web-Oberfläche). `should_pause()` wird vor jedem Block und jedem Bild abgefragt; bei True
    hält die Konvertierung mit `ConversionPaused` an. Liefert die Qualitäts-Kennzahlen (siehe quality.py).
    """
    def report(done: int, total: int, label: str) -> None:
        if progress:
            progress(done, total, label)

    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF nicht gefunden: {pdf_path}")

    pdf_output_dir = output_dir / pdf_path.stem
    chunk_md_dir = pdf_output_dir / "chunks_md"
    chunk_md_dir.mkdir(parents=True, exist_ok=True)

    print(f"Starte Verarbeitung: {pdf_path}")
    print(f"Ausgabeordner: {pdf_output_dir.resolve()}")
    print(f"Blockgröße: {chunk_size} Seiten")

    chunks = split_pdf_into_chunks(pdf_path, pdf_output_dir, chunk_size)
    print(f"PDF in {len(chunks)} Blöcke aufgeteilt.")

    # (start_page, end_page, chunk_pdf_path, chunk_md_path, roh-markdown, bildpositionen, bild-boxen je seite)
    chunk_records = []
    failed_chunks = []
    all_page_missing_words = []
    ocr_chunks = 0

    for idx, (start_page, end_page, chunk_pdf_path) in enumerate(chunks, start=1):
        if should_pause and should_pause():
            # Vor dem nächsten Block anhalten: fertige Blöcke bleiben liegen, die Fortsetzung macht hier weiter
            raise ConversionPaused()
        chunk_md_path = chunk_md_dir / f"{pdf_path.stem}_pages_{start_page:04d}_{end_page:04d}.md"

        report(idx - 1, len(chunks), f"Block {idx}/{len(chunks)}")
        if not force and chunk_md_path.exists():
            print(f"[{idx}/{len(chunks)}] Seiten {start_page}-{end_page}: bereits vorhanden, überspringe.")
            raw_md = chunk_md_path.read_text(encoding="utf-8")
            image_positions, picture_boxes = load_chunk_positions(chunk_md_path)
            chunk_records.append(
                (start_page, end_page, chunk_pdf_path, chunk_md_path, raw_md, image_positions, picture_boxes)
            )
            continue

        print(f"[{idx}/{len(chunks)}] Verarbeite Seiten {start_page}-{end_page}: {chunk_pdf_path.name}")

        chunk_converter = converter
        if auto_ocr and looks_scanned(chunk_pdf_path):
            print("  Kaum auswählbarer Text - vermutlich ein Scan, verwende OCR.")
            try:
                chunk_converter = get_ocr_converter()
                ocr_chunks += 1
            except Exception as e:
                print(f"  Warnung: OCR nicht verfügbar ({e}) - konvertiere ohne OCR.")

        chunk_started = time.perf_counter()
        try:
            chunk_md, image_positions, picture_boxes = convert_chunk_pdf_to_markdown(
                chunk_converter, chunk_pdf_path, chunk_md_path, start_page, detect_vector=vector_regions
            )
            chunk_records.append(
                (start_page, end_page, chunk_pdf_path, chunk_md_path, chunk_md, image_positions, picture_boxes)
            )
            # Zeit und Speicher je Block: Hinweis, ob große Dokumente zum Ende hin langsamer werden
            print(f"  Block {idx}/{len(chunks)} fertig in {time.perf_counter() - chunk_started:.0f} s"
                  + (f" ({memory})" if (memory := memory_text()) else ""))

        except Exception as e:
            failed_chunks.append((start_page, end_page, str(e)))
            print(f"FEHLER bei Seiten {start_page}-{end_page}: {e}")

    report(len(chunks), len(chunks), "Nachbearbeitung")
    # Über alle Blöcke hinweg wiederkehrende Kopf-/Fußzeilen-Elemente (Logo,
    # Kursname, Semesterangabe) erkennen und aus jedem Block entfernen.
    # Seitenzahlen bleiben erhalten, da sie sich pro Seite unterscheiden.
    boilerplate_positions, boilerplate_lines = find_boilerplate(
        [(raw_md, positions) for *_, raw_md, positions, _boxes in chunk_records]
    )
    if boilerplate_positions or boilerplate_lines:
        print(
            f"Entferne wiederkehrende Kopf-/Fußzeilen-Elemente: "
            f"{len(boilerplate_positions)} Bildposition(en), {len(boilerplate_lines)} Textzeile(n)."
        )

    merged_parts = []
    for start_page, end_page, chunk_pdf_path, chunk_md_path, raw_md, image_positions, picture_boxes in chunk_records:
        # Wichtig: Die Bereinigung passiert nur im Speicher - die Block-Datei
        # auf der Platte bleibt der rohe Docling-Export. Die Positions-Sidecar-
        # Liste ist 1:1 zu dessen Bildzeilen ausgerichtet; würde der bereinigte
        # Stand zurückgeschrieben, wäre die Zuordnung bei einem späteren
        # Resume verschoben und es würden falsche (Inhalts-)Bilder entfernt.
        clean_md = sanitize_markdown(
            strip_boilerplate(raw_md, image_positions, boilerplate_positions, boilerplate_lines)
        )
        # Abgleich mit der PDF-Rohextraktion erst nach der Bereinigung, damit
        # absichtlich entfernte Wiederholungen (Kopf-/Fußzeile) nicht als
        # fehlend gemeldet werden. Filterung wiederkehrender Muster erst
        # später, über alle Seiten des Dokuments hinweg (siehe
        # audit_page_text_coverage).
        if chunk_pdf_path.exists():
            all_page_missing_words.extend(
                page_missing_words(chunk_pdf_path, split_by_page_marker(clean_md), picture_boxes)
            )
        # Für das Gesamtdokument (eine Ebene über chunks_md/) müssen die
        # Bildpfade der Blöcke um "chunks_md/" ergänzt werden.
        merged_parts.append(wrap_block(prefix_image_paths(clean_md, f"{chunk_md_dir.name}/"), start_page, end_page))

    # Gesamtdokument direkt im Ausgabeordner der PDF ablegen
    merged_md_path = pdf_output_dir / f"{pdf_path.stem}.md"

    header = [
        f"# {pdf_path.stem}",
        "",
        f"Quelle: `{pdf_path.name}`",
        f"Blockgröße: {chunk_size} Seiten",
        "",
    ]

    if failed_chunks:
        header.append("## Nicht erfolgreich verarbeitete Blöcke")
        header.append("")
        for start_page, end_page, err in failed_chunks:
            header.append(f"- Seiten {start_page}-{end_page}: `{err}`")
        header.append("")

    merged_content = "\n".join(header) + "\n".join(merged_parts)
    merged_content = sanitize_markdown(merged_content)
    merged_content, table_merges = merge_split_tables(merged_content)
    if table_merges:
        print(f"Seitenübergreifende Tabellen zusammengeführt: {table_merges}")
    merged_content, formula_fixes = normalize_formulas(merged_content)
    undecoded_formulas = merged_content.count(UNDECODED_FORMULA_MARKER)
    if undecoded_formulas:
        print(
            f"Achtung: {undecoded_formulas} Formel(n) konnten nicht erkannt werden "
            f"(Markierung `{UNDECODED_FORMULA_MARKER}` im Markdown) - bitte im Original prüfen."
        )
    heading_summary = ""
    if fix_headings:
        merged_content, heading_stats = fix_heading_levels(merged_content, read_outline(pdf_path))
        heading_summary = heading_stats.summary()
        print(f"Überschriftenebenen: {heading_summary}")
    merged_md_path.write_text(merged_content, encoding="utf-8")

    # Fehlerprotokoll separat
    if failed_chunks:
        failed_log_path = pdf_output_dir / f"{pdf_path.stem}.failed_chunks.txt"
        with failed_log_path.open("w", encoding="utf-8") as f:
            for start_page, end_page, err in failed_chunks:
                f.write(f"Seiten {start_page}-{end_page}: {err}\n")

    image_paths = used_image_paths(merged_content)

    # Block-Zwischendateien (PDFs, Markdown, Positions-JSON) und nicht
    # verwendete Bilder aufräumen, sofern nicht ausdrücklich zu Testzwecken
    # gewünscht (--keep-chunks). Nur die im Gesamtdokument tatsächlich
    # referenzierten Bilder bleiben dabei erhalten.
    if not keep_chunks:
        used_images = {(pdf_output_dir / p).resolve() for p in image_paths}
        cleanup_chunks(pdf_output_dir, chunk_md_dir, used_images)

    # Manifest erst nach dem Aufräumen schreiben, damit "existiert" den
    # tatsächlichen Endzustand widerspiegelt.
    manifest_path = write_image_manifest(pdf_output_dir, pdf_path.stem, image_paths)

    # Bilder als Text (nach dem Aufräumen: die Bilddateien bleiben als
    # Rückverweis liegen, auch wenn die Verknüpfungen im Markdown ersetzt werden).
    described = None
    if vision is not None:
        # Das Markdown verliert dabei seine Bildverknüpfungen: Sicherung für "Bilder neu beschreiben"
        shutil.copyfile(merged_md_path, image_links_path(merged_md_path))
        described = describe_images_in_markdown(
            merged_md_path, vision, review_only=review_descriptions,
            progress=lambda done, total, label: report(done, total, label),
            should_pause=should_pause,
        )
        print_summary(described)
    # Wörter, die Teil einer bereits erkannten Kopf-/Fußzeile sind, werden
    # ausgeblendet. Wörter, die auf mehreren benachbarten Seiten fehlen (ein
    # lokaler laufender Abschnittstitel wie "Güterverkehr"), werden zu einer
    # Notiz pro Cluster zusammengefasst statt pro Seite einzeln aufzutauchen.
    # Nur zufällig wiederkehrende Einzelfunde (z. B. ein "Übung"-Label auf
    # nicht benachbarten Seiten) bleiben jedes Mal einzeln erhalten (siehe
    # audit_page_text_coverage).
    page_warnings, running_titles, likely_in_image = audit_page_text_coverage(all_page_missing_words, boilerplate_lines)
    audit_path = write_page_audit(pdf_output_dir, pdf_path.stem, page_warnings, running_titles, likely_in_image)

    quality = build_quality(
        merged_content,
        chunks_total=len(chunks),
        failed_chunks=len(failed_chunks),
        ocr_chunks=ocr_chunks,
        table_merges=table_merges,
        undecoded_formulas=undecoded_formulas,
        audit_findings=len(page_warnings),
        audit_running_titles=len(running_titles),
        audit_in_image=len(likely_in_image),
        images=len(image_paths),
        heading_summary=heading_summary,
        vector_regions=len(VECTOR_IMAGE_RE.findall(merged_content)),
    )
    if described is not None:
        add_image_results(quality, len(described.failed), True, described.uncertain)
    write_quality(pdf_output_dir, pdf_path.stem, quality)

    print("Fertig.")
    print(f"Zusammengeführte Markdown-Datei: {merged_md_path.resolve()}")
    print(f"Bild-Manifest: {manifest_path.resolve()}")
    if audit_path:
        print(
            f"Achtung: {len(page_warnings)} Einzelfund(e), {len(running_titles)} vermutlich laufende(r) "
            f"Abschnittstitel, {len(likely_in_image)} vermutlich als Bild sichtbar - siehe {audit_path.resolve()}"
        )
    if failed_chunks:
        print(f"Es gab {len(failed_chunks)} fehlgeschlagene Blöcke. Siehe Fehlerprotokoll im Ausgabeordner.")
    for text in problems(quality):
        print(f"Qualität: {text}")
    print()
    return quality


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Konvertiert Studienbrief-PDFs blockweise mit Docling nach Markdown."
    )
    parser.add_argument(
        "input",
        type=Path,
        help=(
            "PDF-Datei oder Ordner mit PDF-Dateien (nicht rekursiv); "
            "bei --prune-images stattdessen die Markdown-Datei oder deren Ausgabeordner"
        ),
    )
    parser.add_argument(
        "-o", "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Ausgabeordner (Standard: {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "-c", "--chunk-size",
        type=int,
        default=DEFAULT_CHUNK_SIZE,
        help=f"Seiten pro Block (Standard: {DEFAULT_CHUNK_SIZE})",
    )
    parser.add_argument(
        "--keep-chunks",
        action="store_true",
        help=(
            "Block-Zwischendateien (PDFs, Markdown, Positions-JSON) und nicht "
            "verwendete Bilder zu Testzwecken behalten (Standard: nach Abschluss löschen)"
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Bereits vorhandene Block-Markdown-Dateien erneut konvertieren, statt sie wiederzuverwenden",
    )
    parser.add_argument(
        "--prune-images",
        action="store_true",
        help=(
            "Statt zu konvertieren: alle Bilder unterhalb von chunks_md/ löschen, die in der "
            "angegebenen Markdown-Datei nicht mehr referenziert werden (z. B. nach manuellem "
            "Entfernen von Bildreferenzen); input ist dabei die .md-Datei oder ihr Ausgabeordner"
        ),
    )
    parser.add_argument(
        "--describe-images",
        action="store_true",
        help=(
            "Bildverknüpfungen durch Textbeschreibungen (Vision-Modell) ersetzen, siehe README. Nach "
            "der Konvertierung, oder allein auf einem bereits konvertierten Markdown/Ausgabeordner"
        ),
    )
    parser.add_argument(
        "--review-descriptions",
        action="store_true",
        help="Beschreibungen nur in <name>.image_descriptions.md sammeln, das Markdown nicht verändern (impliziert --describe-images)",
    )
    parser.add_argument("--vision-model", help="Vision-Modell (Standard: $VISION_MODEL oder gemma4:12b)")
    parser.add_argument(
        "--vision-base-url",
        help="OpenAI-kompatible API (Standard: $VISION_BASE_URL oder lokales Ollama http://localhost:11434/v1)",
    )
    parser.add_argument("--vision-api-key", help="API-Key (Standard: $VISION_API_KEY)")
    parser.add_argument(
        "--ocr-model",
        help=(
            "Optionales OCR-Modell (z. B. glm-ocr), dessen Text als Hinweis an das Vision-Modell geht "
            "(Standard: $OCR_MODEL; nur mit --describe-images; läuft über dieselbe Ollama-Adresse)"
        ),
    )
    parser.add_argument(
        "--no-ocr",
        action="store_true",
        help="Kein OCR-Modell für die Bildbeschreibung nutzen (Standard: automatisch ein installiertes Ollama-Modell mit 'ocr' im Namen)",
    )
    parser.add_argument(
        "--no-image-tables",
        action="store_true",
        help="Bilder vom Typ Tabelle als Beschreibungsblock lassen statt sie als Markdown-Tabelle zu übernehmen",
    )
    parser.add_argument(
        "--no-tiles",
        action="store_true",
        help=(
            "Unsichere Beschreibungen großer Bilder nicht in Kacheln wiederholen "
            "(Standard: ein zweiter Versuch mit überlappenden Bildausschnitten)"
        ),
    )
    parser.add_argument(
        "--no-auto-ocr",
        action="store_true",
        help="Scans nicht automatisch mit OCR konvertieren (Standard: Blöcke ohne auswählbaren Text bekommen OCR)",
    )
    parser.add_argument(
        "--no-vector-regions",
        action="store_true",
        help="Grafikbereiche ohne Text und ohne Bild (Vektortabellen u. Ä.) nicht als Bild übernehmen",
    )
    parser.add_argument(
        "--keep-heading-levels",
        action="store_true",
        help="Überschriftenebenen so lassen, wie Docling sie liefert (Standard: anhand von Gliederung korrigieren)",
    )
    parser.add_argument(
        "--fix-headings",
        action="store_true",
        help=(
            "Statt zu konvertieren: Überschriftenebenen einer bereits konvertierten Markdown-Datei "
            "(oder ihres Ausgabeordners) korrigieren (Nummerierung und Kontext; ohne PDF-Lesezeichen)"
        ),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if not args.input.exists():
        raise FileNotFoundError(f"Eingabepfad nicht gefunden: {args.input}")

    if args.prune_images:
        prune_unused_images(resolve_prune_target(args.input))
        return

    if args.fix_headings:
        md_path = resolve_prune_target(args.input)
        fixed, stats = fix_heading_levels(md_path.read_text(encoding="utf-8"))
        md_path.write_text(fixed, encoding="utf-8")
        print(f"Überschriftenebenen: {stats.summary()}")
        return

    vision = None
    if args.describe_images or args.review_descriptions:
        vision = VisionConfig.from_env(
            args.vision_model, args.vision_base_url, args.vision_api_key, ocr_model=args.ocr_model
        )
        vision.tables_as_markdown = not args.no_image_tables
        vision.tile_retry = not args.no_tiles
        if not vision.ocr_model and not args.no_ocr:
            # Kein OCR-Modell angegeben: ein in Ollama installiertes (Name enthält "ocr") automatisch nutzen
            vision.ocr_model = find_ocr_model(vision.ocr_base_url)
        print(f"Bildbeschreibung mit Modell {vision.model} über {vision.base_url}")
        if vision.ocr_model:
            print(f"OCR-Hinweise mit Modell {vision.ocr_model}")
        if args.input.suffix.lower() == ".md" or (args.input.is_dir() and not list(args.input.glob("*.pdf"))):
            # Eigenständiger Modus: bereits konvertiertes Markdown nachträglich bearbeiten
            md_path = resolve_prune_target(args.input)
            print_summary(describe_images_in_markdown(md_path, vision, review_only=args.review_descriptions))
            return

    pdf_paths = collect_pdf_paths(args.input)
    if not pdf_paths:
        raise FileNotFoundError(f"Keine PDF-Dateien gefunden in: {args.input}")

    converter = build_docling_converter()

    for pdf_path in pdf_paths:
        convert_pdf(
            pdf_path=pdf_path,
            converter=converter,
            output_dir=args.output_dir,
            chunk_size=args.chunk_size,
            keep_chunks=args.keep_chunks,
            force=args.force,
            vision=vision,
            review_descriptions=args.review_descriptions,
            fix_headings=not args.keep_heading_levels,
            auto_ocr=not args.no_auto_ocr,
            vector_regions=not args.no_vector_regions,
        )
