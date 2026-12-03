# Verbesserungsideen: Datenextraktion aus den PDFs

Status: `[x]` umgesetzt, `[ ]` offen.

## Inhalt, der verloren geht oder schlecht ankommt

- [x] **1. Text in Diagrammen per OCR holen.** Bilder werden (optional) durch ein
  OCR-Modell (z. B. `glm-ocr` in Ollama) gelesen; der erkannte Text und
  Tabellen (als Markdown) gehen als Hinweis an das Vision-Modell, damit
  `TEXT_IM_BILD` und `DATEN` wortgetreu werden. Siehe README, Abschnitt
  „Bilder als Text".
- [ ] **2. Tabellen aus Bildern** (eingescannt oder als Grafik) per Vision-/OCR-Modell
  nach Markdown umwandeln. Teilweise durch Punkt 1 abgedeckt (Tabellen im
  Bild landen in `DATEN`); noch offen: echte Markdown-Tabelle statt
  Beschreibungsblock.
- [ ] **3. Formeln als LaTeX** über Doclings Formel-Erkennung, plus KaTeX in der
  Web-Vorschau. Relevant für BWL und Rechnungswesen.
- [ ] **4. Tabellen über mehrere Seiten zusammenführen.** Aktuell werden sie pro
  Block getrennt ausgegeben.

## Struktur

- [x] **5. Überschriftenebenen korrigieren** (Lesezeichen, Nummerierung,
  Kontext). Befund: Die PDF-Lesezeichen der Studienbriefe sind meist
  Folien-Titel („Slide 12", „Folie 5") und taugen nicht als Gliederung; die
  Lesezeichen werden nur genutzt, wenn sie eine echte Gliederung enthalten.
  Hauptsignal ist die Nummerierung der Überschriften („2.1 Titel"); nicht
  nummerierte Folientitel werden unter die letzte nummerierte Überschrift
  eingeordnet.
- [x] **6. Symbole als Typ-Marker statt Wegwerf-Bilder.** Symbole wie „Q" in einer
  Sprechblase oder ein Hantel-Icon werden vom Vision-Modell als Frage, Übung,
  Merke, Hinweis usw. erkannt und als `**Frage:**` vor den folgenden Absatz
  gesetzt, statt das Bild zu entfernen.
- [ ] **7. Bildunterschriften und Abbildungsnummern** direkt aus Doclings
  Caption-Elementen verknüpfen (robuster als die Textsuche in den
  Nachbarzeilen).

## Kontrolle und Nachvollziehbarkeit

- [ ] **8. Seitenweiser Vergleich** in der Web-Oberfläche: links die PDF-Seite,
  rechts das Markdown.
- [ ] **9. Qualitäts-Zusammenfassung pro Dokument**: Seiten ohne Text, Anzahl
  Tabellen und Bilder, Audit-Funde, fehlgeschlagene Bilder. Sichtbar in der
  Bibliothek.
- [ ] **10. Fortschrittsanzeige** „Block 3/17" in der Web-Oberfläche.

## Robustheit

- [ ] **11. Scan-Erkennung:** Hat eine PDF kaum auswählbaren Text, automatisch auf
  OCR umschalten statt ein leeres Ergebnis zu liefern.
- [ ] **12. Regressionstests** mit kleinen Ausschnitten aus den echten PDFs
  (Boilerplate, Audit, Bildrelevanz, Überschriften). Es gibt aktuell keine
  automatischen Tests.
