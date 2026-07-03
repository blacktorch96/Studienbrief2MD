import re

IMAGE_LINE_RE = re.compile(r"^!\[[^\]]*\]\(([^)]+)\)$")


def sanitize_markdown(md: str) -> str:
    """
    Leichte Bereinigung:
    - Windows-Zeilenenden normalisieren
    - übermäßige Leerzeilen reduzieren
    - Backslashes in Bildpfaden (Windows) zu Markdown-tauglichen Slashes
    - "- 1) Text" / "- 1. Text" zu "1) Text" / "1. Text", damit Markdown es als
      echte nummerierte Liste erkennt statt als Aufzählungspunkt mit der
      Nummer als reinem Text
    """
    md = md.replace("\r\n", "\n").replace("\r", "\n")
    md = re.sub(r"\n{3,}", "\n\n", md)
    md = re.sub(r"(!\[[^\]]*\]\()([^)]+)(\))", lambda m: m.group(1) + m.group(2).replace("\\", "/") + m.group(3), md)
    md = re.sub(r"^(\s*)-\s+(\d+[.)]\s+)", r"\1\2", md, flags=re.MULTILINE)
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


def wrap_block(chunk_md: str, start_page: int, end_page: int) -> str:
    return (
        f"\n\n<!-- BLOCK START: Seiten {start_page}-{end_page} -->\n\n"
        f"{chunk_md}\n"
        f"\n<!-- BLOCK ENDE: Seiten {start_page}-{end_page} -->\n"
    )
