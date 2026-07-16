"""
parser.py — Main PDF parsing engine.

Orchestrates the full pipeline:
  1. Open the PDF with PyMuPDF.
  2. Per-page: detect selectable text → extract with fitz; else OCR.
  3. Collect font-level spans for heading detection.
  4. Extract tables (via pdfplumber).
  5. Merge text blocks and table blocks in reading order.
  6. Run heading detection → flat ContentBlock list.
  7. Build the hierarchical tree and serialise to JSON.

The parser deliberately separates *extraction* (this file) from
*classification* (heading_detector) and *structuring* (hierarchy_builder)
so each layer can be tested and extended independently.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF

from heading_detector import ContentBlock, HeadingDetector, TextSpan
from hierarchy_builder import HierarchyBuilder
from table_extractor import ExtractedTable, TableExtractor
from utils import clean_text, ensure_directory

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
#  OCR helper (lazy import — only if needed)
# ---------------------------------------------------------------------------

def _ocr_page(page: fitz.Page, page_number: int) -> list[TextSpan]:
    """
    Render the page to an image and run pytesseract.

    Returns a single ``TextSpan`` per page (OCR cannot provide font metadata).
    """
    try:
        from PIL import Image
        import pytesseract
    except ImportError as exc:
        logger.warning(
            "OCR requested but pytesseract/Pillow not installed: %s", exc
        )
        return []

    try:
        pix = page.get_pixmap(dpi=300)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        text = pytesseract.image_to_string(img)
        if text.strip():
            return [
                TextSpan(
                    text=text.strip(),
                    font_name="OCR",
                    font_size=12.0,       # assume body size
                    page_number=page_number,
                )
            ]
    except Exception:
        logger.exception("OCR failed on page %d", page_number)

    return []


# ---------------------------------------------------------------------------
#  PDF Parser
# ---------------------------------------------------------------------------

class PDFParser:
    """
    End-to-end PDF → structured-JSON parser.

    Parameters
    ----------
    pdf_path : str | Path
        Path to the input PDF file.
    ocr_enabled : bool
        If True, pages without selectable text are OCR'd.
    min_text_chars : int
        Minimum characters on a page to consider it "has text"
        (avoids treating header-only pages as image-only).
    """

    def __init__(
        self,
        pdf_path: str | Path,
        *,
        ocr_enabled: bool = True,
        min_text_chars: int = 30,
    ) -> None:
        self._pdf_path = Path(pdf_path)
        self._ocr_enabled = ocr_enabled
        self._min_text_chars = min_text_chars

        if not self._pdf_path.is_file():
            raise FileNotFoundError(f"PDF not found: {self._pdf_path}")

    # ------------------------------------------------------------------
    #  Public API
    # ------------------------------------------------------------------

    def parse(self) -> dict[str, Any]:
        """
        Parse the PDF and return the structured document dict.

        Returns
        -------
        dict with keys ``"title"``, ``"sections"``, ``"metadata"``.
        """
        logger.info("Opening PDF: %s", self._pdf_path)

        # Step 1 — Extract text spans from PyMuPDF
        spans, title = self._extract_spans()
        logger.info(
            "Extracted %d text spans; detected title: %r",
            len(spans), title,
        )

        # Step 2 — Detect headings and produce flat ContentBlocks
        detector = HeadingDetector(spans)
        blocks = detector.detect()
        logger.info(
            "Heading detection complete — body size=%.1f, %d blocks",
            detector.body_size, len(blocks),
        )

        # Step 2b — Remove heading blocks that are fragments of the title
        #           (title spans are already captured as the document title)
        if title:
            blocks = [
                b for b in blocks
                if not (
                    b.block_type == "heading"
                    and b.text in title
                    and b.page_number == 1
                )
            ]

        # Step 3 — Extract tables and inject as ContentBlocks
        table_extractor = TableExtractor(str(self._pdf_path))
        tables = table_extractor.extract_all()
        blocks = self._merge_tables(blocks, tables)

        # Step 4 — Build hierarchy
        builder = HierarchyBuilder(blocks, document_title=title)
        doc = builder.build_dict()

        # Step 5 — Add metadata
        doc["metadata"] = self._build_metadata(spans)

        return doc

    def parse_to_json(self, output_path: str | Path | None = None) -> Path:
        """
        Parse the PDF and write the result to a JSON file.

        Returns the path to the written JSON file.
        """
        doc = self.parse()

        if output_path is None:
            out_dir = self._pdf_path.parent / "output"
            ensure_directory(out_dir)
            output = out_dir / f"{self._pdf_path.stem}.json"
        else:
            output = Path(output_path)
            ensure_directory(output.parent)

        with open(output, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2, ensure_ascii=False)

        logger.info("JSON written to %s", output)
        return output

    # ------------------------------------------------------------------
    #  Span extraction
    # ------------------------------------------------------------------

    def _extract_spans(self) -> tuple[list[TextSpan], str]:
        """
        Walk every page and return (all_spans, detected_title).

        For pages without selectable text and ocr_enabled=True,
        fall back to pytesseract.
        """
        all_spans: list[TextSpan] = []
        title = ""

        doc = fitz.open(str(self._pdf_path))
        try:
            for page_idx in range(len(doc)):
                page = doc[page_idx]
                page_number = page_idx + 1

                # Check whether the page has selectable text
                raw_text = page.get_text("text")
                if len(raw_text.strip()) >= self._min_text_chars:
                    page_spans = self._extract_page_spans(page, page_number)
                else:
                    # Image-only page → OCR if enabled
                    if self._ocr_enabled:
                        logger.info(
                            "Page %d has no selectable text — running OCR",
                            page_number,
                        )
                        page_spans = _ocr_page(page, page_number)
                    else:
                        logger.info(
                            "Page %d skipped (no text, OCR disabled)",
                            page_number,
                        )
                        page_spans = []

                all_spans.extend(page_spans)

                # Detect title from the first page's largest span
                if page_number == 1 and page_spans and not title:
                    title = self._detect_title(page_spans)
        finally:
            doc.close()

        return all_spans, title

    def _extract_page_spans(
        self,
        page: fitz.Page,
        page_number: int,
    ) -> list[TextSpan]:
        """
        Use PyMuPDF's ``get_text("dict")`` to get per-span font metadata.

        Each *span* in fitz carries: text, font name, font size, bbox.
        We merge consecutive spans on the same line that share font
        properties to reduce noise.
        """
        spans: list[TextSpan] = []
        try:
            blocks = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)["blocks"]
        except Exception:
            logger.exception("Failed to extract dict text on page %d", page_number)
            return spans

        for block in blocks:
            if block.get("type") != 0:
                # type 0 = text, type 1 = image
                continue

            for line in block.get("lines", []):
                # Merge spans within the same line that share font props
                merged = self._merge_line_spans(line.get("spans", []))
                for sp in merged:
                    text = sp["text"]
                    if not text.strip():
                        continue
                    spans.append(TextSpan(
                        text=text,
                        font_name=sp["font"],
                        font_size=round(sp["size"], 2),
                        page_number=page_number,
                        bbox=tuple(sp["bbox"]),  # type: ignore[arg-type]
                    ))

        return spans

    # ------------------------------------------------------------------

    @staticmethod
    def _merge_line_spans(spans: list[dict]) -> list[dict]:
        """
        Merge consecutive spans on the same line that share font name
        and size into a single span.  This prevents a heading from being
        split into character-level spans.
        """
        if not spans:
            return []

        merged: list[dict] = []
        current = dict(spans[0])  # shallow copy

        for sp in spans[1:]:
            same_font = (
                sp["font"] == current["font"]
                and abs(sp["size"] - current["size"]) < 0.3
            )
            if same_font:
                current["text"] += sp["text"]
                # Extend bbox
                current["bbox"] = (
                    min(current["bbox"][0], sp["bbox"][0]),
                    min(current["bbox"][1], sp["bbox"][1]),
                    max(current["bbox"][2], sp["bbox"][2]),
                    max(current["bbox"][3], sp["bbox"][3]),
                )
            else:
                merged.append(current)
                current = dict(sp)

        merged.append(current)
        return merged

    # ------------------------------------------------------------------

    @staticmethod
    def _detect_title(spans: list[TextSpan]) -> str:
        """
        Heuristic title detection from page-1 spans:
        merge all leading spans whose font size matches the largest
        on the page into a single title string.

        This handles multi-line titles like:
          "CardioTrack CT-200 Home Blood"
          "Pressure Monitor — Technical &"
          "User Manual"
        """
        if not spans:
            return ""

        max_size = max(s.font_size for s in spans)
        title_parts: list[str] = []

        for s in spans:
            text = clean_text(s.text)
            if s.font_size >= max_size - 0.5 and len(text) > 2:
                title_parts.append(text)
            elif title_parts:
                # Stop once we encounter a non-title span after collecting
                # at least one title span.
                break

        return " ".join(title_parts) if title_parts else ""

    # ------------------------------------------------------------------
    #  Table merging
    # ------------------------------------------------------------------

    @staticmethod
    def _merge_tables(
        blocks: list[ContentBlock],
        tables: list[ExtractedTable],
    ) -> list[ContentBlock]:
        """
        Insert extracted tables into the block list at the correct
        reading-order position (by page number).

        Tables are inserted *after* the last block on the same page so
        that the hierarchy builder sees them in roughly the right place.
        """
        if not tables:
            return blocks

        # Group tables by page
        tables_by_page: dict[int, list[ExtractedTable]] = {}
        for t in tables:
            tables_by_page.setdefault(t.page_number, []).append(t)

        result: list[ContentBlock] = []
        last_page = 0

        for block in blocks:
            # When we cross to a new page, inject any tables from the
            # page we just left.
            if block.page_number != last_page and last_page in tables_by_page:
                for t in tables_by_page.pop(last_page):
                    result.append(ContentBlock(
                        block_type="table",
                        page_number=t.page_number,
                        table_data=t.rows,
                    ))
            last_page = block.page_number
            result.append(block)

        # Flush any remaining tables
        for page_num in sorted(tables_by_page):
            for t in tables_by_page[page_num]:
                result.append(ContentBlock(
                    block_type="table",
                    page_number=t.page_number,
                    table_data=t.rows,
                ))

        return result

    # ------------------------------------------------------------------
    #  Metadata
    # ------------------------------------------------------------------

    def _build_metadata(self, spans: list[TextSpan]) -> dict[str, Any]:
        """Return document-level metadata."""
        pages = set(s.page_number for s in spans) if spans else set()
        return {
            "source": str(self._pdf_path.name),
            "total_pages": max(pages) if pages else 0,
            "ocr_enabled": self._ocr_enabled,
        }
