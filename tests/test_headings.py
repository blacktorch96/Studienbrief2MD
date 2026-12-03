from headings import fix_heading_levels, normalize_title


def _levels(md: str) -> list[str]:
    return [line.split(" ")[0] for line in md.splitlines() if line.startswith("#")]


def test_nummerierung_bestimmt_die_ebene_und_folientitel_haengen_darunter():
    md = "# Dok\n\n## 1 Einleitung\n\n## 1.1 Ziele\n\n## Folientitel\n\n## 2 Hauptteil\n\n## Noch ein Titel\n"
    fixed, stats = fix_heading_levels(md)
    assert _levels(fixed) == ["#", "##", "###", "####", "##", "###"]
    assert stats.changed > 0


def test_dokument_ohne_nummerierung_bleibt_unveraendert():
    md = "# Dok\n\n## Alpha\n\n## Beta\n"
    fixed, stats = fix_heading_levels(md)
    assert fixed == md and stats.changed == 0


def test_marker_ueberschriften_werden_nicht_angefasst():
    md = "# Dok\n\n## 1 Kapitel\n\n#### <!-- Seite 7 -->\n\ntext\n"
    fixed, _ = fix_heading_levels(md)
    assert "#### <!-- Seite 7 -->" in fixed


def test_inhaltsverzeichnis_lauf_zaehlt_nicht_als_kapitel():
    toc = "\n\n".join(f"## {n} Titel {n}" for n in (1, 2, 3, 4))
    md = f"# Dok\n\n{toc}\n\n## Vorwort\n\n## 5 Echtes Kapitel\n\n## Folie\n"
    fixed, _ = fix_heading_levels(md)
    levels = _levels(fixed)
    assert levels[1:6] == ["##"] * 5  # Verzeichnis und Vorwort: kein Anker, bleiben auf Ebene 2
    assert levels[-2:] == ["##", "###"]  # Folie hängt unter dem echten Kapitel


def test_normalize_title():
    assert normalize_title("  2.1   Ziele  ") == normalize_title("2.1 ziele")
