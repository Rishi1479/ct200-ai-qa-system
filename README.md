# PDF Structure Parser

A modular Python pipeline that converts PDF documents into structured JSON while preserving the full document hierarchy — headings, subheadings, paragraphs, bullet/numbered lists, tables, and reading order.

## Features

- **Hierarchical parsing** — Reconstructs nested heading structure (1 → 1.1 → 1.1.1 …)
- **Font-aware heading detection** — Uses font size, bold flags, numbering patterns, and ALL-CAPS heuristics
- **Table extraction** — Extracts tables into structured rows/columns via pdfplumber
- **OCR fallback** — Automatically falls back to pytesseract for image-only pages
- **Bullet & numbered lists** — Detects and preserves list structure
- **Page tracking** — Every block records the page it came from
- **Clean JSON output** — Ready for downstream NLP, search, or display

## Project Structure

```
project/
├── input/                  # Place PDF files here
├── output/                 # JSON output is written here
├── main.py                 # CLI entry point
├── parser.py               # Main parsing engine (orchestrates the pipeline)
├── heading_detector.py     # Heading detection & classification
├── table_extractor.py      # Table extraction via pdfplumber
├── hierarchy_builder.py    # Builds the nested section tree
├── utils.py                # Shared utilities (text cleaning, patterns, etc.)
├── requirements.txt        # Python dependencies
└── README.md               # This file
```

## Requirements

- Python 3.11+
- Tesseract OCR (only needed if your PDF has image-only pages)

## Installation

```bash
# 1. Clone / navigate to the project directory
cd qa_assignment

# 2. (Recommended) Create a virtual environment
python -m venv .venv
source .venv/bin/activate   # macOS / Linux
# .venv\Scripts\activate    # Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. (Optional) Install Tesseract for OCR support
# macOS:
brew install tesseract
# Ubuntu:
# sudo apt-get install tesseract-ocr
```

## Usage

```bash
# Basic usage — output defaults to output/<filename>.json
python main.py input/document.pdf

# Specify output path
python main.py input/document.pdf output/output.json

# Disable OCR (faster if you know all pages have text)
python main.py input/document.pdf --no-ocr

# Verbose logging
python main.py input/document.pdf -v
```

## Output Format

```json
{
  "title": "CT200 User Manual",
  "sections": [
    {
      "heading": "1 Device Overview",
      "page": 2,
      "content": [
        {
          "type": "paragraph",
          "text": "The CT200 is a precision instrument...",
          "page": 2
        }
      ],
      "children": [
        {
          "heading": "1.1 Intended Use",
          "page": 3,
          "content": [
            {
              "type": "paragraph",
              "text": "This device is intended for...",
              "page": 3
            },
            {
              "type": "bullet_list",
              "items": [
                "Clinical diagnostics",
                "Laboratory analysis",
                "Quality control"
              ]
            }
          ]
        },
        {
          "heading": "1.2 Specifications",
          "page": 4,
          "content": [
            {
              "type": "table",
              "data": [
                ["Parameter", "Value"],
                ["Weight", "12 kg"],
                ["Voltage", "220V"]
              ],
              "page": 4
            }
          ]
        }
      ]
    }
  ],
  "metadata": {
    "source": "document.pdf",
    "total_pages": 25,
    "ocr_enabled": true
  }
}
```
API Endpoints
Ingestion
POST /ingest: Upload and parse a PDF document.
Browsing and Versioning
GET /documents/{document_id}/sections: List top-level sections of a document.
GET /nodes/{node_id}: Retrieve a specific node and its children.
GET /documents/{document_id}/search: Search across node headings and body text.
GET /nodes/{node_id}/diff: View changes for a specific node across versions.
GET /documents/{document_id}/versions/{old_v}/diff/{new_v}: Compare two full document versions.
Selections
POST /selections: Create a named selection of document nodes.
GET /selections/{selection_id}: Retrieve a selection with node staleness status.
Generation
POST /selections/{selection_id}/generate: Generate QA test cases for a selection.
GET /selections/{selection_id}/generations: List all generations for a selection.
GET /generations/{generation_id}: Retrieve a specific generation with staleness status.

## Content Block Types

| Type | Description |
|---|---|
| `paragraph` | Plain text paragraph |
| `bullet_list` | Unordered list with `items` array |
| `numbered_list` | Ordered list with `items` array |
| `table` | Table with `data` (list of row lists) |

## Module Reference

### `main.py`
CLI entry point. Parses arguments, configures logging, invokes the parser, writes JSON, and prints a tree summary to stdout.

### `parser.py`
The orchestrator. Opens the PDF with PyMuPDF, extracts font-level text spans, detects whether each page needs OCR, merges table blocks into the reading-order stream, and delegates to the heading detector and hierarchy builder.

### `heading_detector.py`
Classifies text spans as headings or body text using layered heuristics:
1. **Numbered patterns** (`1.2.3 Title`) — highest confidence
2. **Font size** — significantly larger than the estimated body size
3. **Bold + larger** — bold font with slightly larger size
4. **ALL-CAPS** — short uppercase lines
5. **Bold + short** — bold lines under ~60 characters

Automatically learns the document's body font size from character-count statistics.

### `table_extractor.py`
Uses pdfplumber's line-intersection algorithm to find and extract tables. Falls back to a text-based strategy when no ruled lines are detected. Provides bounding boxes so the main parser can exclude table regions from paragraph text.

### `hierarchy_builder.py`
Takes the flat `ContentBlock` list and builds a nested `SectionNode` tree using a stack-based algorithm. Handles inline bullet/numbered list detection within paragraphs.

### `utils.py`
Shared utilities: text normalisation, bold detection, heading-number regex, bullet/numbered-list patterns, and file-path helpers.

## Extending

- **Custom heading rules**: Subclass `HeadingDetector` and override `_is_heading()` / `_heading_level()`.
- **New content types**: Add a new `block_type` to `ContentBlock` and handle it in `HierarchyBuilder._append_*`.
- **Different output formats**: The `SectionNode.to_dict()` method can be customised, or write a new serialiser.

## License

MIT
