"""Qualitäts-Zusammenfassung pro Dokument (`<name>.quality.json`).

Sammelt die Kennzahlen, die bei der Konvertierung ohnehin anfallen (Seiten ohne Text, Tabellen,
Bilder, Audit-Funde, fehlgeschlagene Blöcke/Bilder, OCR), damit die Web-Oberfläche sie neben dem
Dokument anzeigen kann und man nicht erst die Einzeldateien (`.page_audit.txt` usw.) öffnen muss.
"""

import json
import re
from pathlib import Path

from markdown_utils import IMAGE_LINE_RE, PAGE_MARKER_RE, TABLE_ROW_RE, split_by_page_marker

MIN_PAGE_TEXT_CHARS = 20  # weniger Zeichen echter Text auf einer Seite gilt als "ohne Text"
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_BARE_NUMBER_RE = re.compile(r"^\d+$")


def quality_path(doc_dir: Path, stem: str) -> Path:
    return doc_dir / f"{stem}.quality.json"


def pages_without_text(md: str) -> list[int]:
    """Seitenzahlen, auf denen (außer Bildern, Kommentaren und einer bloßen Seitenzahl) kaum Text steht."""
    result = []
    for page_no, text in split_by_page_marker(md):
        lines = []
        for line in _COMMENT_RE.sub("", text).splitlines():
            s = line.strip()
            if s and not IMAGE_LINE_RE.match(s) and not _BARE_NUMBER_RE.match(s):
                lines.append(s)
        if len("".join(lines)) < MIN_PAGE_TEXT_CHARS:
            result.append(page_no)
    return result


def count_tables(md: str) -> int:
    """Anzahl Markdown-Tabellen (zusammenhängende Zeilenblöcke mit Trennzeile)."""
    count, block = 0, []
    for line in md.splitlines() + [""]:
        if TABLE_ROW_RE.match(line.strip()):
            block.append(line.strip())
            continue
        if len(block) >= 2 and re.match(r"^\|[\s:|\-]+\|$", block[1]):
            count += 1
        block = []
    return count


def build_quality(
    md: str,
    *,
    chunks_total: int,
    failed_chunks: int,
    ocr_chunks: int,
    table_merges: int,
    undecoded_formulas: int,
    audit_findings: int,
    audit_running_titles: int,
    audit_in_image: int,
    images: int,
    heading_summary: str = "",
    vector_regions: int = 0,
) -> dict:
    page_numbers = [p for p, _ in split_by_page_marker(md)]
    return {
        "pages": len(page_numbers),
        "pages_without_text": pages_without_text(md),
        "tables": count_tables(md),
        "images": images,
        "chunks": chunks_total,
        "failed_chunks": failed_chunks,
        "ocr_chunks": ocr_chunks,
        "vector_regions": vector_regions,
        "table_merges": table_merges,
        "undecoded_formulas": undecoded_formulas,
        "audit_findings": audit_findings,
        "audit_running_titles": audit_running_titles,
        "audit_in_image": audit_in_image,
        "failed_images": 0,
        "images_described": False,
        "headings": heading_summary,
    }


MAX_UNCERTAIN_STORED = 40
MAX_UNCERTAIN_SHOWN = 5


def add_image_results(quality: dict, failed: int, described: bool, uncertain: list | None = None) -> None:
    quality["failed_images"] = failed
    quality["images_described"] = described
    quality["uncertain_images"] = [
        {"page": page, "file": name, "reason": reason} for page, name, reason in (uncertain or [])[:MAX_UNCERTAIN_STORED]
    ]
    quality["uncertain_total"] = len(uncertain or [])


def merge_page_image_results(quality: dict, page: int, failed: int, uncertain: list) -> None:
    """Nach dem erneuten Beschreiben einer einzelnen Seite: nur deren Prüfhinweise ersetzen."""
    kept = [u for u in quality.get("uncertain_images") or [] if u.get("page") != page]
    removed = len(quality.get("uncertain_images") or []) - len(kept)
    quality["uncertain_images"] = (
        kept + [{"page": p, "file": name, "reason": reason} for p, name, reason in uncertain]
    )[:MAX_UNCERTAIN_STORED]
    quality["uncertain_total"] = max(0, quality.get("uncertain_total", 0) - removed) + len(uncertain)
    quality["failed_images"] = quality.get("failed_images", 0) + failed
    quality["images_described"] = True


def write_quality(doc_dir: Path, stem: str, quality: dict) -> Path:
    path = quality_path(doc_dir, stem)
    path.write_text(json.dumps(quality, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def load_quality(doc_dir: Path, stem: str) -> dict | None:
    path = quality_path(doc_dir, stem)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _pages(numbers: list[int], limit: int = 12) -> str:
    shown = ", ".join(str(n) for n in numbers[:limit])
    return shown + (f" … (+{len(numbers) - limit})" if len(numbers) > limit else "")


def problems(q: dict) -> list[str]:
    """Auffälligkeiten, die eine manuelle Prüfung nahelegen (leer = nichts Auffälliges)."""
    result = []
    if q.get("failed_chunks"):
        result.append(f"{q['failed_chunks']} Block/Blöcke nicht konvertiert")
    if q.get("failed_images"):
        result.append(f"{q['failed_images']} Bild(er) ohne Beschreibung (Fehler)")
    uncertain = q.get("uncertain_images") or []
    if uncertain:
        for item in uncertain[:MAX_UNCERTAIN_SHOWN]:
            where = f"Seite {item['page']}" if item.get("page") is not None else item.get("file", "Bild")
            result.append(f"Bildbeschreibung prüfen ({where}): {item['reason']}")
        rest = q.get("uncertain_total", len(uncertain)) - MAX_UNCERTAIN_SHOWN
        if rest > 0:
            result.append(f"… und {rest} weitere Bilder mit unsicherer Beschreibung")
    if q.get("pages_without_text"):
        result.append(f"Seiten ohne Text: {_pages(q['pages_without_text'])}")
    if q.get("audit_findings"):
        result.append(f"{q['audit_findings']} Seite(n) mit evtl. fehlenden Wörtern (page_audit.txt)")
    if q.get("undecoded_formulas"):
        result.append(f"{q['undecoded_formulas']} Formel(n) nicht erkannt")
    return result


def facts(q: dict) -> list[str]:
    """Neutrale Kennzahlen für die Anzeige."""
    result = [f"{q.get('pages', 0)} Seiten", f"{q.get('tables', 0)} Tabellen", f"{q.get('images', 0)} Bilder"]
    if q.get("ocr_chunks"):
        result.append(f"OCR ({q['ocr_chunks']} Block/Blöcke, Scan erkannt)")
    if q.get("vector_regions"):
        result.append(f"{q['vector_regions']} Grafikbereich(e) ohne Text als Bild übernommen (z. B. Vektortabellen)")
    if q.get("table_merges"):
        result.append(f"{q['table_merges']} Tabelle(n) seitenübergreifend verbunden")
    if q.get("audit_in_image") or q.get("audit_running_titles"):
        result.append(
            f"Audit-Hinweise niedriger Priorität: {q.get('audit_running_titles', 0)} laufende Titel, "
            f"{q.get('audit_in_image', 0)} Text im Bild"
        )
    return result
