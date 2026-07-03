# studienbrief2md

Konvertiert Studienbrief-PDFs (Vorlesungsskripte, Foliensätze, Studienhefte) in
Markdown-Dateien – inklusive Tabellen, Bildern/Grafiken und (soweit erkennbar)
Formeln als LaTeX. Nutzt [Docling](https://github.com/docling-project/docling)
zur Analyse und verarbeitet PDFs blockweise, damit auch große/umfangreiche
Dokumente speicherschonend konvertiert werden können.

## Voraussetzungen

- Python 3.13+
- [uv](https://docs.astral.sh/uv/) als Paketmanager

## Installation

```bash
uv sync
```

## Verwendung

```bash
# Einzelne PDF konvertieren
uv run studienbrief2md.py data/BK_Bufue_WS202526.pdf

# Alle PDFs in einem Ordner konvertieren (nicht rekursiv)
uv run studienbrief2md.py data/
```

### Optionen

| Option | Standard | Beschreibung |
|---|---|---|
| `input` | – | PDF-Datei oder Ordner mit PDF-Dateien |
| `-o`, `--output-dir` | `output_docling` | Ausgabeordner |
| `-c`, `--chunk-size` | `8` | Seiten pro Block (kleiner = speicherschonender, aber langsamer) |
| `--delete-chunk-pdfs` | aus | Temporäre Block-PDFs nach der Konvertierung löschen |
| `--force` | aus | Bereits konvertierte Blöcke erneut verarbeiten statt sie wiederzuverwenden |

## Ausgabestruktur

Pro PDF entsteht ein eigener Unterordner unter `output_dir`:

```
output_docling/
  <pdf-name>/
    chunks_pdf/                        # temporäre Block-PDFs
    chunks_md/
      <pdf-name>_pages_0001_0008.md    # Markdown pro Block
      <pdf-name>_pages_0001_0008_artifacts/   # extrahierte Bilder des Blocks
      <pdf-name>.merged.md             # zusammengeführtes Gesamtdokument
    <pdf-name>.failed_chunks.txt       # nur bei Fehlern
```

## Hinweise

- **Resume**: Ein erneuter Lauf überspringt bereits konvertierte Blöcke
  (erkennbar an vorhandenen `.md`-Dateien in `chunks_md/`). Nützlich bei
  langen Läufen, die abgebrochen wurden. Mit `--force` erzwingt man eine
  komplette Neukonvertierung.
- **Bilder**: Werden als PNG-Dateien neben der jeweiligen Markdown-Datei
  abgelegt und relativ referenziert – sowohl aus den Block-`.md`-Dateien als
  auch aus der zusammengeführten `.merged.md` heraus aufrufbar.
- **Formeln**: Docling erkennt eingebettete Formelgrafiken und wandelt sie in
  LaTeX um. Ist im Quelldokument reiner Text statt einer Formelgrafik
  vorhanden, bleibt dieser unverändert als Text erhalten.
- **Erster Lauf**: Docling lädt beim ersten Aufruf benötigte Modelle
  (Layout-, Tabellen- und Formelerkennung) von Hugging Face herunter und
  cached sie lokal. Das kann etwas dauern.
- `data/` und `output_docling/` sind in `.gitignore` ausgeschlossen, da
  Studienbriefe in der Regel urheberrechtlich geschützt sind.

## Weitere Skripte

`hello.py`, `hello_so.py` und `kitest.py` sind frühe Experimente
(einfache Docling-Konvertierung ohne Blockbildung bzw. Test einer lokalen
LLM-Anbindung über LM Studio) und nicht Teil des eigentlichen Tools.
