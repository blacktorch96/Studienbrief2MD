import re

IMAGE_LINE_RE = re.compile(r"^!\[[^\]]*\]\(([^)]+)\)$")
NUMBERED_ITEM_RE = re.compile(r"^\d+[.)]\s+")
LETTERED_ITEM_RE = re.compile(r"^\s*-\s+([a-z])\)\s")
LETTERED_ITEM_INDENT = "    "
PAGE_MARKER_RE = re.compile(r"<!-- Seite (\d+) -->")
RAW_HTML_TAG_RE = re.compile(r"<(?=[A-Za-z/!?])")
COMMENT_LINE_RE = re.compile(r"^\s*<!--.*-->\s*$")


def escape_raw_html(md: str) -> str:
    """
    Escaped Tag-artige spitze Klammern ("<" direkt gefolgt von Buchstabe, "/",
    "!" oder "?") zu "&lt;". Studienbriefe zu Programmier-Themen enthalten
    Codebeispiele, die Docling als reinen Fließtext exportiert (ohne
    Code-Fences) - rohes HTML wie "<html> <head> ..." oder Platzhalter wie
    "<STDIN>"/"<tab>" würde von Markdown-Renderern sonst als echtes HTML
    interpretiert: Der Text verschwindet aus der Darstellung, und komplette
    HTML-Gerüste mitten im Dokument können das Rendering des gesamten
    Dokuments stören (beobachtet in MarkText: alle Bilder scheiterten mit
    "Load image failed"). Eigenständige Kommentarzeilen (unsere
    Seiten-/Block-Marker, Docling-Platzhalter) bleiben unangetastet.
    Idempotent, da "&lt;" selbst kein "<" mehr enthält.
    """
    return "\n".join(
        line if COMMENT_LINE_RE.match(line) else RAW_HTML_TAG_RE.sub("&lt;", line)
        for line in md.split("\n")
    )


def nest_lettered_sublists(md: str) -> str:
    """
    Docling exportiert gebuchstabte Unterpunkte ("- a) Text", "- b) Text", ...)
    immer als flache Aufzählungspunkte, auch wenn sie eigentlich Unterpunkte
    einer vorangehenden nummerierten Aufgabe ("2) ...") sind. Markdown kennt
    keine Buchstaben-Listensyntax, daher werden solche Läufe stattdessen
    eingerückt, damit sie als verschachtelte Unterliste des nummerierten
    Elternpunkts gerendert werden.

    Nur Buchstabenläufe, die direkt (ggf. durch Leerzeilen getrennt) auf
    einen nummerierten Punkt folgen und lückenlos bei "a)" beginnen, werden
    erkannt - freistehende Buchstabenlisten nach Fließtext (kein
    nummerierter Elternpunkt) bleiben unverändert, u. a. weil im Fließtext
    oft per Buchstabe auf einzelne Punkte verwiesen wird ("wie unter c)").
    """
    lines = md.split("\n")
    n = len(lines)
    i = 0
    while i < n:
        if NUMBERED_ITEM_RE.match(lines[i]):
            j = i + 1
            while j < n and lines[j].strip() == "":
                j += 1
            match = LETTERED_ITEM_RE.match(lines[j]) if j < n else None
            if match and match.group(1) == "a":
                expected = "a"
                k = j
                while k < n:
                    if lines[k].strip() == "":
                        k += 1
                        continue
                    match = LETTERED_ITEM_RE.match(lines[k])
                    if not match or match.group(1) != expected:
                        break
                    lines[k] = LETTERED_ITEM_INDENT + lines[k].lstrip()
                    expected = chr(ord(expected) + 1)
                    k += 1
                i = k
                continue
        i += 1
    return "\n".join(lines)


def sanitize_markdown(md: str) -> str:
    """
    Leichte Bereinigung:
    - Windows-Zeilenenden normalisieren
    - übermäßige Leerzeilen reduzieren
    - Backslashes in Bildpfaden (Windows) zu Markdown-tauglichen Slashes
    - "- 1) Text" / "- 1. Text" zu "1) Text" / "1. Text", damit Markdown es als
      echte nummerierte Liste erkennt statt als Aufzählungspunkt mit der
      Nummer als reinem Text
    - Buchstaben-Unterpunkte ("- a)", "- b)", ...), die direkt auf einen
      nummerierten Punkt folgen, werden als dessen Unterliste eingerückt
    - Tag-artiges "<" (rohe HTML-/Code-Beispiele) zu "&lt;" (siehe
      escape_raw_html)
    """
    md = md.replace("\r\n", "\n").replace("\r", "\n")
    md = escape_raw_html(md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    md = re.sub(r"(!\[[^\]]*\]\()([^)]+)(\))", lambda m: m.group(1) + m.group(2).replace("\\", "/") + m.group(3), md)
    md = re.sub(r"^(\s*)-\s+(\d+[.)]\s+)", r"\1\2", md, flags=re.MULTILINE)
    md = nest_lettered_sublists(md)
    return md.strip() + "\n"


def prefix_image_paths(md: str, prefix: str) -> str:
    """
    Stellt allen lokalen Bildpfaden ein Präfix voran (z. B. "chunks_md/"),
    damit sie auch aus einem übergeordneten Ordner heraus noch auf die
    Bilddateien zeigen, die relativ zum ursprünglichen Block abgelegt wurden.
    """
    return re.sub(
        r"(!\[[^\]]*\]\()([^)]+)(\))",
        lambda m: m.group(1) + prefix + m.group(2) + m.group(3),
        md,
    )


def used_image_paths(md: str) -> list[str]:
    """Liefert alle im Markdown referenzierten (relativen) Bildpfade."""
    paths = []
    for line in md.splitlines():
        match = IMAGE_LINE_RE.match(line.strip())
        if match:
            paths.append(match.group(1))
    return paths


def split_by_page_marker(md: str) -> list[tuple[int, str]]:
    """Liefert (Seitenzahl, Text) je `<!-- Seite N -->`-Marker im Markdown."""
    matches = list(PAGE_MARKER_RE.finditer(md))
    pages = []
    for idx, match in enumerate(matches):
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(md)
        pages.append((int(match.group(1)), md[start:end]))
    return pages


def wrap_block(chunk_md: str, start_page: int, end_page: int) -> str:
    return (
        f"\n\n<!-- BLOCK START: Seiten {start_page}-{end_page} -->\n\n"
        f"{chunk_md}\n"
        f"\n<!-- BLOCK ENDE: Seiten {start_page}-{end_page} -->\n"
    )
