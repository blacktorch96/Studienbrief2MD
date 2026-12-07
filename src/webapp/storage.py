"""Speicherverbrauch des Datenverzeichnisses und der einzelnen Dokumente (Anzeige in der Bibliothek)."""

import os
import shutil
import time
from pathlib import Path

CACHE_SECONDS = 30  # Verzeichnisse mit tausenden Bildern: nicht bei jedem Seitenaufruf neu zählen
_cache: dict[str, tuple[float, int]] = {}


def dir_size(path: Path) -> int:
    """Summe der Dateigrößen unter `path` in Bytes (fehlendes Verzeichnis = 0, Symlinks werden nicht verfolgt)."""
    total = 0
    stack = [str(path)]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def cached_dir_size(path: Path) -> int:
    key = str(path)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    size = dir_size(path)
    _cache[key] = (time.monotonic(), size)
    return size


def invalidate() -> None:
    """Nach Löschen/Aufräumen sofort neu zählen."""
    _cache.clear()


def format_size(num_bytes: int) -> str:
    """Menschenlesbar mit Dezimalkomma ("1,4 GB")."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            text = f"{size:.0f}" if unit == "B" or size >= 100 else f"{size:.1f}".replace(".", ",")
            return f"{text} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def document_usage(uploads_dir: Path, output_dir: Path, doc_id: str, pdf_stem: str) -> dict[str, int]:
    """Aufteilung eines Dokuments: hochgeladene PDF, Bilder und Zwischenstand (chunks_md), Ergebnis
    (Markdown, Sicherungen, Cache) und Summe."""
    doc_dir = output_dir / doc_id
    pdf = cached_dir_size(uploads_dir / doc_id)
    chunks = cached_dir_size(doc_dir / pdf_stem / "chunks_md")
    rest = max(cached_dir_size(doc_dir) - chunks, 0)
    return {"pdf": pdf, "chunks": chunks, "rest": rest, "total": pdf + chunks + rest}


def overview(data_dir: Path) -> dict[str, int]:
    """Gesamtverbrauch des Datenverzeichnisses und freier Platz auf dem Laufwerk."""
    usage = shutil.disk_usage(data_dir)
    return {"used": cached_dir_size(data_dir), "free": usage.free, "disk_total": usage.total}
