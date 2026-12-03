"""
Korrigiert die Überschriftenebenen im fertigen Markdown.

Docling liefert die Ebenen unzuverlässig (meist alles als `##`, einzelne
nummerierte Kapitel als `#`). Drei Signale, in dieser Reihenfolge:

1. PDF-Lesezeichen (Outline) - nur, wenn sie eine echte Gliederung enthalten.
   Die Lesezeichen der Studienbriefe sind oft nur Folien-Titel ("Slide 12",
   "Folie 5: ...") und werden dann ignoriert.
2. Nummerierung in der Überschrift: "2.1 Titel" -> Tiefe 2 -> `###`.
3. Kontext: eine nicht nummerierte Überschrift (typisch: Folientitel) wird eine
   Ebene unter die letzte nummerierte bzw. per Lesezeichen eingeordnete
   Überschrift gesetzt.

Ebene 1 bleibt dem Dokumenttitel (`# <name>`, erste Zeile) vorbehalten.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from markdown_utils import PAGE_MARKER_RE

HEADING_LINE_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
# Nummer ("2", "2.1", "3.1.") gefolgt von Leerzeichen und einem Buchstaben
NUMBER_RE = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+(?=[^\W\d_])")
SLIDE_TITLE_RE = re.compile(r"^(slide|folie|seite|page)\s*\d+\s*(:.*)?$", re.IGNORECASE)
MAX_NUMBER_DEPTH = 5
OUTLINE_PAGE_TOLERANCE = 3
MIN_OUTLINE_ENTRIES = 3
TOC_RUN_LENGTH = 3  # so viele nummerierte Überschriften direkt hintereinander = Inhaltsverzeichnis


@dataclass
class HeadingStats:
    outline: int = 0
    numbering: int = 0
    context: int = 0
    unchanged: int = 0
    total: int = 0

    @property
    def changed(self) -> int:
        return self.outline + self.numbering + self.context

    def summary(self) -> str:
        return (
            f"{self.changed} von {self.total} Überschriften angepasst "
            f"(Lesezeichen {self.outline}, Nummerierung {self.numbering}, Kontext {self.context})"
        )


@dataclass
class OutlineEntry:
    level: int  # 1 = oberste Ebene
    page: int  # 1-basiert
    title: str


def read_outline(pdf_path: Path) -> list[OutlineEntry]:
    """Liest die PDF-Lesezeichen; Folien-Titel ("Slide 12") werden verworfen.
    Gibt eine leere Liste zurück, wenn keine echte Gliederung übrig bleibt."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(pdf_path))
        entries: list[OutlineEntry] = []

        def walk(nodes, depth: int) -> None:
            for node in nodes:
                if isinstance(node, list):
                    walk(node, depth + 1)
                    continue
                try:
                    page = reader.get_destination_page_number(node) + 1
                except Exception:
                    continue
                entries.append(OutlineEntry(depth, page, str(node.title or "").strip()))

        walk(reader.outline, 1)
    except Exception:
        return []

    entries = [e for e in entries if e.title and not SLIDE_TITLE_RE.match(e.title)]
    return entries if len(entries) >= MIN_OUTLINE_ENTRIES else []


def normalize_title(title: str) -> str:
    """Vergleichsform: ohne führende Nummerierung, Groß-/Kleinschreibung und Sonderzeichen."""
    title = NUMBER_RE.sub("", title.strip())
    return re.sub(r"[\W_]+", "", title.casefold())


def _match_outline(title: str, page: int | None, index: dict[str, list[OutlineEntry]]) -> OutlineEntry | None:
    candidates = index.get(normalize_title(title))
    if not candidates:
        return None
    if page is None:
        return candidates[0]
    best = min(candidates, key=lambda e: abs(e.page - page))
    return best if abs(best.page - page) <= OUTLINE_PAGE_TOLERANCE else None


def _toc_like_headings(md: str) -> set[int]:
    """Ordnungszahlen (ab 1, ohne Dokumenttitel) nummerierter Überschriften, die in einem
    Lauf von mindestens TOC_RUN_LENGTH nummerierten Überschriften direkt hintereinander stehen.
    Das ist typisch für ein als Überschriften gerendertes Inhaltsverzeichnis; solche Einträge
    dürfen nicht als Kapitel-Anker für die folgenden Folientitel dienen."""
    flags: list[bool] = []
    in_code = False
    seen_title = False
    for line in md.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        if in_code:
            continue
        m = HEADING_LINE_RE.match(line)
        if not m:
            continue
        if not seen_title:
            seen_title = True
            continue
        if m.group(2).startswith("<!--"):
            continue
        flags.append(NUMBER_RE.match(m.group(2)) is not None)

    toc: set[int] = set()
    run: list[int] = []
    for i, numbered in enumerate(flags + [False], start=1):
        if numbered:
            run.append(i)
            continue
        if len(run) >= TOC_RUN_LENGTH:
            toc.update(run)
        run = []
    return toc


def fix_heading_levels(md: str, outline: list[OutlineEntry] | None = None) -> tuple[str, HeadingStats]:
    index: dict[str, list[OutlineEntry]] = {}
    for entry in outline or []:
        index.setdefault(normalize_title(entry.title), []).append(entry)

    stats = HeadingStats()
    toc_like = _toc_like_headings(md)
    out: list[str] = []
    page: int | None = None
    anchor: int | None = None  # Ebene der letzten "echten" (nummerierten/Lesezeichen-)Überschrift
    in_code = False
    seen_title = False

    for line in md.split("\n"):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
        if in_code:
            out.append(line)
            continue
        marker = PAGE_MARKER_RE.search(stripped)
        if marker:
            page = int(marker.group(1))

        m = HEADING_LINE_RE.match(line.rstrip("\r"))
        if not m:
            out.append(line)
            continue
        if not seen_title:  # Dokumenttitel bleibt unangetastet
            seen_title = True
            out.append(line)
            continue
        if m.group(2).startswith("<!--"):  # Docling-Artefakt: Seitenmarker als "Überschrift"
            out.append(line)
            continue

        stats.total += 1
        is_toc = stats.total in toc_like
        old_level, text = len(m.group(1)), m.group(2)
        new_level, how = None, ""

        entry = _match_outline(text, page, index)
        number = NUMBER_RE.match(text)
        if entry is not None:
            new_level, how = min(6, entry.level + 1), "outline"
            if not is_toc:
                anchor = new_level
        elif number is not None:
            depth = min(MAX_NUMBER_DEPTH, number.group(1).count(".") + 1)
            new_level, how = depth + 1, "numbering"
            if not is_toc:
                anchor = new_level
        elif anchor is not None:
            new_level, how = min(6, anchor + 1), "context"
        else:
            new_level, how = max(2, old_level), "context"

        if new_level == old_level:
            stats.unchanged += 1
        else:
            setattr(stats, how, getattr(stats, how) + 1)
        out.append("#" * new_level + " " + text + ("\r" if line.endswith("\r") else ""))

    return "\n".join(out), stats
