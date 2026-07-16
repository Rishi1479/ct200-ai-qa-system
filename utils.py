"""
utils.py — Shared utilities for the PDF parser pipeline.

Provides:
  - Text cleaning / normalisation helpers
  - Font-style classification (bold detection, size buckets)
  - Numbered-heading pattern matching
  - Bullet / numbered-list detection
  - Safe file-path helpers
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
#  Text cleaning
# ---------------------------------------------------------------------------

_MULTI_SPACE = re.compile(r"[ \t]+")
_MULTI_NEWLINE = re.compile(r"\n{3,}")


def clean_text(text: str) -> str:
    """Collapse excessive whitespace while keeping paragraph breaks."""
    text = _MULTI_SPACE.sub(" ", text)
    text = _MULTI_NEWLINE.sub("\n\n", text)
    return text.strip()


def normalise_whitespace(text: str) -> str:
    """Collapse all whitespace to single spaces (for inline comparisons)."""
    return " ".join(text.split())


# ---------------------------------------------------------------------------
#  Font / style helpers
# ---------------------------------------------------------------------------

def is_bold(font_name: str) -> bool:
    """
    Heuristic: a font is bold if its PostScript name contains
    common bold indicators (case-insensitive).
    """
    lower = font_name.lower()
    return any(tag in lower for tag in ("bold", "black", "heavy", "demi"))


def classify_font_size(size: float, *, base_size: float = 12.0) -> str:
    """
    Return a rough classification relative to the document's body size.

    Categories
    ----------
    'title'      : ≥ 1.8× base
    'heading'    : ≥ 1.3× base
    'subheading' : ≥ 1.1× base
    'body'       : everything else
    """
    ratio = size / base_size if base_size > 0 else 1.0
    if ratio >= 1.8:
        return "title"
    if ratio >= 1.3:
        return "heading"
    if ratio >= 1.1:
        return "subheading"
    return "body"


# ---------------------------------------------------------------------------
#  Heading-number patterns
# ---------------------------------------------------------------------------

# Matches patterns like "1", "1.2", "1.2.3", "10.3.1" etc. at the start
# of a line, optionally followed by a dot, then whitespace.
HEADING_NUMBER_RE = re.compile(
    r"^(\d+(?:\.\d+)*)\.?\s+"
)


def extract_heading_number(text: str) -> tuple[str | None, int]:
    """
    Return (number_string, depth) if *text* starts with a heading number,
    otherwise (None, 0).

    Examples
    --------
    >>> extract_heading_number("1.2.3 Foo")
    ('1.2.3', 3)
    >>> extract_heading_number("Hello world")
    (None, 0)
    """
    m = HEADING_NUMBER_RE.match(text.strip())
    if m:
        num = m.group(1)
        depth = num.count(".") + 1
        return num, depth
    return None, 0


def heading_depth(number_string: str) -> int:
    """Return the nesting depth of a dotted number (e.g. '1.2' → 2)."""
    return number_string.count(".") + 1


# ---------------------------------------------------------------------------
#  List detection
# ---------------------------------------------------------------------------

# Bullet markers: •, -, *, ◦, ▪, ▸, ►
BULLET_RE = re.compile(r"^\s*[•\-\*◦▪▸►]\s+")

# Numbered list items: "1.", "a)", "i.", "iv)", etc.
NUMBERED_LIST_RE = re.compile(
    r"^\s*(?:\d+[.\):]|[a-zA-Z][.\)]|[ivxlcdm]+[.\)])\s+",
    re.IGNORECASE,
)


def is_bullet_item(text: str) -> bool:
    """Return True if *text* looks like a bullet-list item."""
    return bool(BULLET_RE.match(text))


def is_numbered_list_item(text: str) -> bool:
    """Return True if *text* looks like a numbered-list item."""
    return bool(NUMBERED_LIST_RE.match(text))


def strip_bullet(text: str) -> str:
    """Remove the leading bullet marker from a list item."""
    return BULLET_RE.sub("", text, count=1).strip()


def strip_number(text: str) -> str:
    """Remove the leading number/letter marker from a list item."""
    return NUMBERED_LIST_RE.sub("", text, count=1).strip()


# ---------------------------------------------------------------------------
#  File-path helpers
# ---------------------------------------------------------------------------

def ensure_directory(path: Path) -> Path:
    """Create *path* (and parents) if it doesn't exist; return it."""
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve_output_path(
    input_pdf: Path,
    output_arg: str | Path | None,
) -> Path:
    """
    Determine the final output JSON path.

    Rules
    -----
    - If *output_arg* is an existing directory → use the PDF's stem + .json
    - If *output_arg* is None → default to ``output/<stem>.json``
    - Otherwise use *output_arg* as-is.
    """
    stem = input_pdf.stem
    if output_arg is None:
        out = Path("output") / f"{stem}.json"
    else:
        out = Path(output_arg)
        if out.is_dir():
            out = out / f"{stem}.json"
    ensure_directory(out.parent)
    return out


# ---------------------------------------------------------------------------
#  Misc
# ---------------------------------------------------------------------------

def truncate(text: str, max_len: int = 80) -> str:
    """Truncate for debug / logging display."""
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."
