"""
table_extractor.py — Extract tables from PDF pages into structured data.

Uses *pdfplumber* for precise table extraction with its built-in
line-intersection algorithm.  Falls back gracefully when a page contains
no tables.

Each extracted table is returned as a list of rows, where each row is
a list of cell strings.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import pdfplumber

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
#  Data class
# ---------------------------------------------------------------------------

@dataclass
class ExtractedTable:
    """One table extracted from a PDF page."""
    page_number: int
    rows: list[list[str]] = field(default_factory=list)
    header: list[str] = field(default_factory=list)
    bbox: tuple[float, float, float, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialise for JSON output."""
        result: dict[str, Any] = {
            "page": self.page_number,
            "rows": self.rows,
        }
        if self.header:
            result["header"] = self.header
        return result


# ---------------------------------------------------------------------------
#  Extractor class
# ---------------------------------------------------------------------------

class TableExtractor:
    """
    Extracts all tables from a PDF using *pdfplumber*.

    Usage
    -----
    >>> extractor = TableExtractor("input/document.pdf")
    >>> tables = extractor.extract_all()
    >>> for t in tables:
    ...     print(t.page_number, len(t.rows))
    """

    # pdfplumber table-finding settings — tweak for edge-cases
    _TABLE_SETTINGS: dict[str, Any] = {
        "vertical_strategy": "lines",
        "horizontal_strategy": "lines",
        "snap_tolerance": 5,
        "join_tolerance": 5,
        "min_words_vertical": 2,
        "min_words_horizontal": 2,
    }

    def __init__(self, pdf_path: str) -> None:
        self._pdf_path = pdf_path

    # ------------------------------------------------------------------
    #  Public API
    # ------------------------------------------------------------------

    def extract_all(self) -> list[ExtractedTable]:
        """Return every table found across all pages."""
        tables: list[ExtractedTable] = []

        try:
            with pdfplumber.open(self._pdf_path) as pdf:
                for page_idx, page in enumerate(pdf.pages):
                    page_num = page_idx + 1
                    page_tables = self._extract_from_page(page, page_num)
                    tables.extend(page_tables)
        except Exception:
            logger.exception("Failed to open PDF for table extraction")

        logger.info("Extracted %d table(s) from %s", len(tables), self._pdf_path)
        return tables

    def extract_page(self, page_number: int) -> list[ExtractedTable]:
        """Extract tables from a single page (1-indexed)."""
        try:
            with pdfplumber.open(self._pdf_path) as pdf:
                if page_number < 1 or page_number > len(pdf.pages):
                    logger.warning("Page %d out of range", page_number)
                    return []
                page = pdf.pages[page_number - 1]
                return self._extract_from_page(page, page_number)
        except Exception:
            logger.exception("Table extraction failed on page %d", page_number)
            return []

    def get_table_bboxes(self, page_number: int) -> list[tuple[float, float, float, float]]:
        """
        Return bounding boxes of tables on *page_number* so that the
        main parser can exclude table regions from paragraph text.
        """
        try:
            with pdfplumber.open(self._pdf_path) as pdf:
                if page_number < 1 or page_number > len(pdf.pages):
                    return []
                page = pdf.pages[page_number - 1]
                found = page.find_tables(self._TABLE_SETTINGS)
                return [t.bbox for t in found if t.bbox]
        except Exception:
            return []

    # ------------------------------------------------------------------
    #  Private helpers
    # ------------------------------------------------------------------

    def _extract_from_page(
        self,
        page: pdfplumber.page.Page,
        page_number: int,
    ) -> list[ExtractedTable]:
        """Extract tables using line-based strategy only (high precision)."""
        results: list[ExtractedTable] = []

        # Only use line-based strategy — text-based produces too many
        # false positives on pages with body text and no ruled tables.
        raw_tables = page.find_tables(self._TABLE_SETTINGS)

        for raw in raw_tables:
            rows = raw.extract()
            if not rows:
                continue

            cleaned = self._clean_rows(rows)
            if not cleaned:
                continue

            # Quality gate: reject false-positive detections
            if not self._is_real_table(cleaned):
                logger.debug(
                    "Rejected false-positive table on page %d (%d rows, %d cols)",
                    page_number, len(cleaned),
                    len(cleaned[0]) if cleaned else 0,
                )
                continue

            table = ExtractedTable(
                page_number=page_number,
                bbox=raw.bbox,
            )

            # Treat the first row as a header if it looks like one
            if self._looks_like_header(cleaned[0]):
                table.header = cleaned[0]
                table.rows = cleaned[1:]
            else:
                table.rows = cleaned

            results.append(table)

        return results

    # ------------------------------------------------------------------

    @staticmethod
    def _clean_rows(rows: list[list[str | None]]) -> list[list[str]]:
        """
        Normalise cells: replace None → "", strip whitespace,
        drop completely empty rows.
        """
        cleaned: list[list[str]] = []
        for row in rows:
            cells = [(c or "").strip() for c in row]
            if any(cells):          # keep row only if it has content
                cleaned.append(cells)
        return cleaned

    @staticmethod
    def _is_real_table(rows: list[list[str]]) -> bool:
        """
        Quality gate to reject false-positive table detections.

        Heuristics:
          - Must have at least 2 rows (header + data).
          - Must have at least 2 columns.
          - Fewer than 60% of total cells may be empty
            (fragmented body text often produces mostly-empty grids).
        """
        if len(rows) < 2:
            return False

        num_cols = len(rows[0]) if rows else 0
        if num_cols < 2:
            return False

        total_cells = sum(len(row) for row in rows)
        empty_cells = sum(1 for row in rows for cell in row if not cell.strip())

        if total_cells > 0 and empty_cells / total_cells > 0.60:
            return False

        return True

    @staticmethod
    def _looks_like_header(row: list[str]) -> bool:
        """
        Heuristic: a header row usually has short, non-numeric labels
        in most cells.
        """
        if not row:
            return False
        non_empty = [c for c in row if c]
        if not non_empty:
            return False
        # If the majority of cells are short text → likely a header
        short_text = sum(1 for c in non_empty if len(c) < 40 and not c.replace(".", "").isdigit())
        return short_text / len(non_empty) > 0.5
