"""
heading_detector.py — Detect and classify headings from raw text spans.

Strategy (layered, highest-priority first):
  1. Numbered-heading pattern  (e.g. "1.2.3 Section Title")
  2. Font size + bold compared to the dominant body font
  3. ALL-CAPS short lines (treated as headings)
  4. Lines that are bold *and* short (< ~80 chars)

Each text span coming from PyMuPDF carries ``(text, font_name, font_size)``
metadata; this module turns those raw spans into ``HeadingCandidate`` objects
so downstream modules can build the hierarchy.
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from typing import Sequence

from utils import (
    clean_text,
    extract_heading_number,
    is_bold,
    normalise_whitespace,
)


# ---------------------------------------------------------------------------
#  Data classes
# ---------------------------------------------------------------------------

@dataclass
class TextSpan:
    """A contiguous run of text sharing the same font/size on one page."""
    text: str
    font_name: str
    font_size: float
    page_number: int
    # Bounding-box coordinates (x0, y0, x1, y1) — optional but useful
    bbox: tuple[float, float, float, float] | None = None


@dataclass
class HeadingCandidate:
    """A detected heading with its hierarchical depth."""
    text: str
    level: int                      # 1 = top-level, 2 = sub, …
    number: str | None = None       # e.g. "1.2.3"
    page_number: int = 0
    font_size: float = 0.0
    is_bold: bool = False


@dataclass
class ContentBlock:
    """
    A unit of document content (paragraph, list item, heading, etc.).

    ``block_type`` ∈ {"heading", "paragraph", "bullet_list", "numbered_list",
                       "table", "image_placeholder"}
    """
    block_type: str
    text: str = ""
    level: int = 0
    number: str | None = None
    page_number: int = 0
    items: list[str] = field(default_factory=list)
    table_data: list[list[str]] = field(default_factory=list)
    font_size: float = 0.0
    is_bold_flag: bool = False


# ---------------------------------------------------------------------------
#  Heading detector
# ---------------------------------------------------------------------------

class HeadingDetector:
    """
    Analyses a full document's text spans to learn font statistics
    (dominant body size) and then classifies each line as heading or body.
    """

    # Short lines that are ALL-CAPS are often headings
    _ALLCAPS_RE = re.compile(r"^[A-Z][A-Z0-9 \-&:,/]{2,}$")
    _MAX_HEADING_LEN = 120   # headings rarely exceed this length

    def __init__(self, spans: Sequence[TextSpan]) -> None:
        self._spans = list(spans)
        self._body_size: float = self._estimate_body_size()
        self._size_levels: dict[float, int] = {}

    # ------------------------------------------------------------------
    #  Public API
    # ------------------------------------------------------------------

    def detect(self) -> list[ContentBlock]:
        """
        Walk through all spans in reading order and return a list of
        ``ContentBlock`` objects (headings + paragraphs).
        """
        blocks: list[ContentBlock] = []
        current_paragraph_lines: list[str] = []
        current_page: int = 0

        for span in self._spans:
            line = clean_text(span.text)
            if not line:
                # Blank span → flush any accumulated paragraph
                if current_paragraph_lines:
                    blocks.append(self._make_paragraph(
                        current_paragraph_lines, current_page
                    ))
                    current_paragraph_lines = []
                continue

            current_page = span.page_number

            if self._is_heading(span):
                # Flush pending paragraph first
                if current_paragraph_lines:
                    blocks.append(self._make_paragraph(
                        current_paragraph_lines, current_page
                    ))
                    current_paragraph_lines = []

                heading = self._make_heading(span, line)
                blocks.append(heading)
            else:
                current_paragraph_lines.append(line)

        # Flush trailing paragraph
        if current_paragraph_lines:
            blocks.append(self._make_paragraph(
                current_paragraph_lines, current_page
            ))

        return blocks

    @property
    def body_size(self) -> float:
        """The estimated dominant body font size."""
        return self._body_size

    # ------------------------------------------------------------------
    #  Private helpers
    # ------------------------------------------------------------------

    def _estimate_body_size(self) -> float:
        """
        The most-frequent font size (by character count) is assumed to be
        the body text size.
        """
        size_counts: dict[float, int] = {}
        for span in self._spans:
            rounded = round(span.font_size, 1)
            size_counts[rounded] = size_counts.get(rounded, 0) + len(span.text)

        if not size_counts:
            return 12.0  # sensible default

        # Return the size that accounts for the most characters
        return max(size_counts, key=size_counts.get)  # type: ignore[arg-type]

    def _is_heading(self, span: TextSpan) -> bool:
        """Classify a single span as heading or not."""
        text = normalise_whitespace(span.text)
        if not text or len(text) > self._MAX_HEADING_LEN:
            return False

        # 1. Numbered heading pattern  (highest confidence)
        #    Requires the text after the number to start with an
        #    uppercase letter — avoids false positives like
        #    "200 stores up to..." (mid-sentence fragment).
        num, _ = extract_heading_number(text)
        if num is not None:
            # Verify the word following the number is capitalised
            remainder = text[text.index(num) + len(num):].lstrip(". ")
            if remainder and remainder[0].isupper():
                return True

        # 2. Significantly larger font + short → heading
        if span.font_size > self._body_size * 1.15 and len(text) < 80:
            return True

        # 3. Bold + noticeably larger
        if is_bold(span.font_name) and span.font_size >= self._body_size * 1.05:
            return True

        # 4. ALL-CAPS short line
        if self._ALLCAPS_RE.match(text) and len(text) < 60:
            return True

        # 5. Bold + short (often section sub-headings in manuals)
        if is_bold(span.font_name) and len(text) < 60:
            return True

        return False

    def _heading_level(self, span: TextSpan, text: str) -> int:
        """
        Assign a heading level (1 = most important).

        Priority:
          - numbered heading depth  (1 → level 1, 1.2 → level 2, …)
          - font-size buckets relative to body size
        """
        num, depth = extract_heading_number(text)
        if num is not None:
            return depth

        ratio = span.font_size / self._body_size if self._body_size else 1.0
        if ratio >= 1.8:
            return 1
        if ratio >= 1.4:
            return 2
        if ratio >= 1.15:
            return 3
        return 4  # bold-only / ALLCAPS fallback

    def _make_heading(self, span: TextSpan, text: str) -> ContentBlock:
        num, _ = extract_heading_number(text)
        # Apply same validation as _is_heading
        if num is not None:
            remainder = text[text.index(num) + len(num):].lstrip(". ")
            if not (remainder and remainder[0].isupper()):
                num = None
        level = self._heading_level(span, text)
        return ContentBlock(
            block_type="heading",
            text=normalise_whitespace(text),
            level=level,
            number=num,
            page_number=span.page_number,
            font_size=span.font_size,
            is_bold_flag=is_bold(span.font_name),
        )

    @staticmethod
    def _make_paragraph(lines: list[str], page: int) -> ContentBlock:
        return ContentBlock(
            block_type="paragraph",
            text="\n".join(lines),
            page_number=page,
        )
