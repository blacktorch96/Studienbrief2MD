"""Zeit- und Speichermessung für das Konvertierungs-Log (Hinweise auf Verlangsamung bei großen Dokumenten)."""

import os


def _gb(num_bytes: float) -> str:
    return f"{num_bytes / 1024**3:.1f}".replace(".", ",") + " GB"


def memory_text() -> str:
    """"Prozess 3,1 GB, System frei 4,2 GB"; leer, wenn psutil fehlt (Messung ist rein informativ)."""
    try:
        import psutil

        process = psutil.Process(os.getpid()).memory_info().rss
        free = psutil.virtual_memory().available
    except Exception:
        return ""
    return f"Prozess {_gb(process)}, System frei {_gb(free)}"


def took(seconds: float, minimum: float = 1.0) -> str:
    """" [12 s]" für das Log; Kurzes (z. B. Cache-Treffer) bleibt unerwähnt."""
    return f" [{seconds:.0f} s]" if seconds >= minimum else ""
