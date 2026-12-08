"""Als irrelevant geleerte Seiten: Der entfernte Text wird zwischengespeichert, damit er sich wiederherstellen lässt."""

import json
from pathlib import Path

SUFFIX = ".irrelevant_pages.json"


def _path(doc_dir: Path, stem: str) -> Path:
    return doc_dir / f"{stem}{SUFFIX}"


def load(doc_dir: Path, stem: str) -> dict[int, str]:
    """Seitenzahl -> zwischengespeicherter Text der als irrelevant geleerten Seiten."""
    try:
        data = json.loads(_path(doc_dir, stem).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {int(page): text for page, text in data.items() if isinstance(text, str)}


def _write(doc_dir: Path, stem: str, pages: dict[int, str]) -> None:
    path = _path(doc_dir, stem)
    if pages:
        path.write_text(json.dumps({str(p): t for p, t in sorted(pages.items())}, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        path.unlink(missing_ok=True)


def mark(doc_dir: Path, stem: str, page: int, text: str) -> None:
    """Vermerkt die Seite als irrelevant. Ein bereits gesicherter Text bleibt erhalten, wenn die Seite
    inzwischen leer ist (sonst ginge er beim erneuten Markieren verloren)."""
    pages = load(doc_dir, stem)
    if text.strip() or page not in pages:
        pages[page] = text
    _write(doc_dir, stem, pages)


def clear(doc_dir: Path, stem: str, page: int) -> str | None:
    """Entfernt den Vermerk (Seite wurde wiederhergestellt oder neu befüllt); liefert den gesicherten Text."""
    pages = load(doc_dir, stem)
    text = pages.pop(page, None)
    if text is not None:
        _write(doc_dir, stem, pages)
    return text
