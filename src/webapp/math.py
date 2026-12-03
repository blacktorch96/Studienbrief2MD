"""LaTeX-Formeln (`$$...$$`, `$...$`) für die Vorschau als MathML rendern.

Python-Markdown würde LaTeX zerstören (`_` als Kursivschrift, `\\` als Escape). Die Formeln werden
deshalb vor der Konvertierung durch Platzhalter ersetzt und danach als MathML eingesetzt - serverseitig
mit `latex2mathml` (rein Python, ohne JavaScript/CDN). Moderne Browser stellen MathML selbst dar.
Formeln, die sich nicht umwandeln lassen, erscheinen als Code.
"""

import html
import re

from latex2mathml.converter import convert

from markdown_utils import FORMULA_BLOCK_RE, FORMULA_INLINE_RE

_CODE_RE = re.compile(r"(```.*?```|`[^`\n]*`)", re.DOTALL)
_LATEX_HINT_RE = re.compile(r"[\\^_{}]")


def _render(latex: str, display: bool) -> str:
    latex = latex.strip()
    try:
        return convert(latex, display="block" if display else "inline")
    except Exception:
        return f'<code class="math-error" title="Formel nicht darstellbar">{html.escape(latex)}</code>'


def protect_math(md: str) -> tuple[str, dict[str, tuple[str, bool]]]:
    """Ersetzt Formeln durch Platzhalter. Liefert (Markdown, {Platzhalter: (MathML, Anzeige-Formel)})."""
    store: dict[str, tuple[str, bool]] = {}

    def make(latex: str, display: bool) -> str:
        token = f"MATHTOKEN{len(store)}END"
        store[token] = (_render(latex, display), display)
        return token

    parts = _CODE_RE.split(md)
    for i in range(0, len(parts), 2):  # ungerade Teile sind Code und bleiben unangetastet
        text = FORMULA_BLOCK_RE.sub(lambda m: "\n\n" + make(m.group(1), True) + "\n\n", parts[i])
        text = FORMULA_INLINE_RE.sub(
            lambda m: make(m.group(1), False) if _LATEX_HINT_RE.search(m.group(1)) else m.group(0), text
        )
        parts[i] = text
    return "".join(parts), store


def restore_math(html_text: str, store: dict[str, tuple[str, bool]]) -> str:
    for token, (mathml, display) in store.items():
        if display:
            html_text = html_text.replace(f"<p>{token}</p>", f'<div class="math-block">{mathml}</div>')
        html_text = html_text.replace(token, mathml)
    return html_text
