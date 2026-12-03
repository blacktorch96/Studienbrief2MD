from boilerplate import find_boilerplate, strip_boilerplate

LOGO = (0.1, 0.9, 0.2, 0.95)
CONTENT = (0.3, 0.4, 0.8, 0.7)


def _chunk(n: int) -> tuple[str, list]:
    md = f"WS 2025/26\n\nInhalt von Block {n}\n\n![Image](logo{n}.png)\n\n![Image](diagram{n}.png)\n"
    return md, [LOGO, CONTENT if n == 1 else (0.5, 0.5, 0.6, 0.6)]


def test_wiederkehrende_zeile_und_logo_werden_erkannt():
    chunks = [_chunk(i) for i in range(1, 6)]
    positions, lines = find_boilerplate(chunks)
    assert LOGO in positions
    assert "WS 2025/26" in lines
    assert CONTENT not in positions  # Inhaltsbild nur in einem Block


def test_strip_entfernt_logo_und_kopfzeile_behaelt_inhalt():
    chunks = [_chunk(i) for i in range(1, 6)]
    positions, lines = find_boilerplate(chunks)
    md, image_positions = chunks[0]
    out = strip_boilerplate(md, image_positions, positions, lines)
    assert "logo1.png" not in out
    assert "WS 2025/26" not in out
    assert "diagram1.png" in out and "Inhalt von Block 1" in out


def test_bei_abweichender_bildanzahl_werden_keine_bilder_entfernt():
    md = "![Image](a.png)\n\n![Image](b.png)\n"
    out = strip_boilerplate(md, [LOGO], {LOGO}, set())  # nur 1 Position für 2 Bilder
    assert "a.png" in out and "b.png" in out


def test_seitenzahlen_und_ueberschriften_sind_keine_kopfzeilen():
    chunks = [("# Titel\n\n12\n\nText", []) for _ in range(5)]
    _, lines = find_boilerplate(chunks)
    assert "# Titel" not in lines and "12" not in lines
