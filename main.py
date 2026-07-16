#!/usr/bin/env python3
"""
main.py — CLI entry point for the PDF structure parser.

Usage
-----
    python main.py input/document.pdf output/output.json
    python main.py input/document.pdf                     # auto output path
    python main.py input/document.pdf --no-ocr            # skip OCR

Exit codes
----------
    0  success
    1  input file not found
    2  parsing error
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from parser import PDFParser
from utils import resolve_output_path


def _configure_logging(verbose: bool) -> None:
    """Set up root logger with a clean format."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
        datefmt="%H:%M:%S",
    )


def _build_argparser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Parse a PDF document into a structured JSON hierarchy.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python main.py input/document.pdf output/output.json\n"
            "  python main.py input/document.pdf --no-ocr\n"
            "  python main.py input/document.pdf -v\n"
        ),
    )
    ap.add_argument(
        "input_pdf",
        type=Path,
        help="Path to the input PDF file.",
    )
    ap.add_argument(
        "output_json",
        type=Path,
        nargs="?",
        default=None,
        help=(
            "Path for the output JSON file.  "
            "Defaults to output/<pdf_stem>.json."
        ),
    )
    ap.add_argument(
        "--no-ocr",
        action="store_true",
        default=False,
        help="Disable OCR for image-only pages.",
    )
    ap.add_argument(
        "-v", "--verbose",
        action="store_true",
        default=False,
        help="Enable debug-level logging.",
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    """Parse CLI args, run the pipeline, and write JSON output."""
    args = _build_argparser().parse_args(argv)
    _configure_logging(args.verbose)

    logger = logging.getLogger("main")

    # Resolve paths
    input_pdf: Path = args.input_pdf
    if not input_pdf.is_file():
        logger.error("Input file not found: %s", input_pdf)
        return 1

    output_json = resolve_output_path(input_pdf, args.output_json)

    logger.info("Input  : %s", input_pdf)
    logger.info("Output : %s", output_json)
    logger.info("OCR    : %s", "enabled" if not args.no_ocr else "disabled")

    # Run the parser
    try:
        parser = PDFParser(
            input_pdf,
            ocr_enabled=not args.no_ocr,
        )
        result = parser.parse()
    except FileNotFoundError as exc:
        logger.error("%s", exc)
        return 1
    except Exception:
        logger.exception("Parsing failed")
        return 2

    # Write JSON
    try:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        with open(output_json, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2, ensure_ascii=False)
        logger.info("✅  JSON written to %s", output_json)
    except Exception:
        logger.exception("Failed to write output")
        return 2

    # Print a short summary
    sections = result.get("sections", [])
    print(f"\n{'='*60}")
    print(f"  Title    : {result.get('title', '(none)')}")
    print(f"  Sections : {len(sections)}")
    print(f"  Output   : {output_json}")
    print(f"{'='*60}\n")

    _print_tree(sections)

    return 0


def _print_tree(sections: list[dict], indent: int = 0) -> None:
    """Pretty-print a nested section tree to stdout."""
    for sec in sections:
        prefix = "  " * indent + ("├── " if indent else "")
        heading = sec.get("heading", "(untitled)")
        content_count = len(sec.get("content", []))
        children_count = len(sec.get("children", []))
        print(f"{prefix}{heading}  [{content_count} block(s), {children_count} child(ren)]")
        if "children" in sec:
            _print_tree(sec["children"], indent + 1)


if __name__ == "__main__":
    sys.exit(main())
