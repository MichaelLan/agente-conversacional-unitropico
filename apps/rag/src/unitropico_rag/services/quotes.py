r"""Literal quote matching between a model citation and its source chunk.

A quote is accepted only if, after a *canonical folding* applied identically to
the quote and to the chunk text, it is a **contiguous substring** of the chunk
and still carries at least ``MIN_QUOTE_CHARS`` visible characters. There is no
similarity score: every accepted quote is a real span of the chunk.

Canonical folding (per character, so every folded character maps back to its
position in the original text):

1. NFKD decomposition and ``casefold`` (ligatures, full-width forms, ``…`` →
   ``...``, non-breaking spaces → space; case-insensitive).
2. Combining marks are dropped (accent-insensitive: OCR often loses accents and
   models often restore them). Side effect, shared with the FTS5 tokenizer:
   ``ñ`` folds to ``n``.
3. Curly/typographic quotes become ``'`` or ``"``; every dash/hyphen/minus
   variant becomes ``-``.
4. Invisible format characters (soft hyphen, zero-width spaces/joiners, BOM),
   Markdown emphasis/code marks (``*``, `````) and backslashes (Markdown
   escapes left by the PDF extraction, e.g. ``1\.``) are dropped.
5. Markdown table pipes (``|``) count as whitespace; every whitespace run
   collapses to one space.
6. **Layout furniture** of the OCR Markdown counts as whitespace (``furniture``):
   HTML comments (``<!-- PageNumber="8" -->``, ``<!-- PageFooter=… -->``), HTML
   tags (``<figure>``, ``</figure>``, ``<td>``, ``<sup>``…; only the tag, never
   the text between tags) and whole lines that hold only a page marker
   (``Página 8 de 20``) or only a number of at most six digits (page numbers
   and stamps such as ``00137``). A quote may therefore run across a page break
   of the chunk (``…de esta entidad. d. Estar matriculados…`` over ``Página 8
   de 20 <figure></figure> 00137``). Every word of the quote must still appear,
   in order and contiguous, in the chunk; only furniture may be skipped.

Only the *quote* is then trimmed of leading/trailing whitespace, punctuation and
ellipses (``"...requisitos del apoyo."`` → ``requisitos del apoyo``); an
ellipsis in the middle still fails because the span must be contiguous.

``match_quote`` returns the **matching span of the chunk text** (whitespace
collapsed, invisible characters and layout furniture removed), not the model's
string: the citation
quote is shown to students as evidence, and after lenient matching the model's
spelling (accents, case, quote marks) may differ from the source. Returning the
source span keeps the contract "quote is literal text of the cited chunk".

``display_quote`` then cleans that span **for display only** (validation always
runs against the raw chunk text): Markdown backslash escapes (``1\.`` →
``1.``), emphasis/code marks and table separator rows are removed and table
pipes become `` · `` separators. The HTTP contract only needs ``quote`` as a
nonblank string, so the cleaned text is what ``/answer`` returns.
"""

import re
import unicodedata

# A quote must carry at least this many non-whitespace characters, so that
# trivially short strings ("de", "2026") cannot pass as literal evidence.
MIN_QUOTE_CHARS = 12

_SINGLE_QUOTES = "‘’‚‛′‵"
_DOUBLE_QUOTES = "“”„‟″‶«»"
_DASHES = "‐‑‒–—―−⁃﹘﹣－"
_REPLACE = (
    {ord(ch): "'" for ch in _SINGLE_QUOTES}
    | {ord(ch): '"' for ch in _DOUBLE_QUOTES}
    | {ord(ch): "-" for ch in _DASHES}
)
# Invisible format characters: removed from matching and from returned quotes.
_INVISIBLE = frozenset("­​‌‍⁠﻿")
# Markdown marks ignored when matching (kept in the returned source span).
_IGNORED = _INVISIBLE | frozenset("*`\\")
_SPACE_LIKE = frozenset("|")
# OCR layout furniture treated as whitespace (rule 6 of the module docstring).
_FURNITURE = re.compile(
    r"<!--.*?(?:-->|\Z)"  # HTML comment (an unterminated one runs to the end)
    r"|</?[A-Za-z][A-Za-z0-9]*(?:\s[^<>]*)?/?>"  # HTML tag, never its content
    r"|^[ \t]*(?:p[áa]g(?:ina|\.)?[ \t]*\d+(?:[ \t]+de[ \t]+\d+)?|\d{1,6})[ \t]*$",
    re.IGNORECASE | re.MULTILINE | re.DOTALL,
)
# Trimmed from the ends of the folded quote only.
_EDGE = " .,;:!?¡¿\"'()[]{}-"


def _fold_char(char: str) -> str:
    """Fold one character to its canonical form (possibly empty or several)."""
    folded = unicodedata.normalize(
        "NFKD", unicodedata.normalize("NFKD", char).casefold()
    )
    return "".join(
        c for c in folded if not unicodedata.combining(c) and c not in _IGNORED
    ).translate(_REPLACE)


def furniture(text: str) -> list[tuple[int, int]]:
    """Return the ``(start, end)`` ranges of layout furniture in ``text``."""
    return [match.span() for match in _FURNITURE.finditer(text) if match.group()]


def _blank(text: str, ranges: list[tuple[int, int]]) -> str:
    """Replace each range by spaces of the same length (indices are kept)."""
    if not ranges:
        return text
    chars = list(text)
    for start, end in ranges:
        chars[start:end] = " " * (end - start)
    return "".join(chars)


def canonicalize(text: str) -> tuple[str, list[int]]:
    """Return the folded text and, per folded character, its source index."""
    out: list[str] = []
    origin: list[int] = []
    pending_space = False
    for index, char in enumerate(_blank(text, furniture(text))):
        for folded in _fold_char(char):
            if folded.isspace() or folded in _SPACE_LIKE:
                pending_space = bool(out)
                continue
            if pending_space:
                out.append(" ")
                origin.append(index)
                pending_space = False
            out.append(folded)
            origin.append(index)
    return "".join(out), origin


def _clean_span(span: str) -> str:
    """Collapse whitespace and drop invisible characters of a source span."""
    return " ".join("".join(c for c in span if c not in _INVISIBLE).split())


def match_quote(quote: str, text: str) -> str | None:
    """Return the chunk span matching ``quote``, or None if it is not literal.

    None when the folded quote has fewer than ``MIN_QUOTE_CHARS`` visible
    characters or is not a contiguous substring of the folded chunk text.
    """
    if not isinstance(quote, str) or not isinstance(text, str):
        return None
    needle = canonicalize(quote)[0].strip(_EDGE)
    if len(needle.replace(" ", "")) < MIN_QUOTE_CHARS:
        return None
    haystack, origin = canonicalize(text)
    position = haystack.find(needle)
    if position < 0:
        return None
    start = origin[position]
    end = origin[position + len(needle) - 1] + 1
    return _clean_span(_blank(text, furniture(text))[start:end]) or None


def quote_matches(quote: str, text: str) -> bool:
    """Return whether ``quote`` is accepted as literal evidence from ``text``."""
    return match_quote(quote, text) is not None


# Markdown backslash escape of an ASCII punctuation character.
_ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")
# Markdown table separator cells such as ``---``, ``:---:`` between pipes.
_TABLE_RULE = re.compile(r"(?<![^\s|]):?-{3,}:?(?![^\s|])")
DISPLAY_SEPARATOR = " · "


def display_quote(span: str) -> str:
    """Return a verified quote cleaned for students; never empty if ``span`` is not.

    Removes Markdown backslash escapes, ``*``/`````/``__`` marks and table
    rule cells, and joins table cells with ``DISPLAY_SEPARATOR``. Wording,
    digits and punctuation of the source are kept.
    """
    if not isinstance(span, str):
        raise TypeError("span must be str")
    text = _ESCAPE.sub(r"\1", span)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = _TABLE_RULE.sub(" ", text)
    cells = [" ".join(cell.split()) for cell in text.split("|")]
    cleaned = DISPLAY_SEPARATOR.join(cell for cell in cells if cell)
    return cleaned or " ".join(span.split())
