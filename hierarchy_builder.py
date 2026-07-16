"""
hierarchy_builder.py — Build a nested document tree from flat content blocks.

Takes the flat list of ``ContentBlock`` objects produced by
``HeadingDetector.detect()`` and turns it into a nested tree of
``SectionNode`` objects, which can then be serialised to JSON.

Algorithm
---------
We maintain a *stack* of open sections.  When a new heading arrives:
  1. Pop the stack until the top has a level **strictly lower** than the
     new heading (i.e. is a "bigger" heading).
  2. Push the new heading as a child of the current top.
Non-heading blocks (paragraphs, lists, tables) are appended as content
to whichever section is currently on top of the stack.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from heading_detector import ContentBlock
from utils import is_bullet_item, is_numbered_list_item, strip_bullet, strip_number

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
#  Tree node
# ---------------------------------------------------------------------------

@dataclass
class SectionNode:
    """
    One node in the document tree.

    ``content``  — ordered list of paragraphs / list items / tables
                    that belong *directly* under this heading.
    ``children`` — nested subsections.
    """
    heading: str = ""
    level: int = 0
    number: str | None = None
    page_number: int = 0
    content: list[dict[str, Any]] = field(default_factory=list)
    children: list[SectionNode] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Recursively convert to a plain dict for JSON serialisation."""
        node: dict[str, Any] = {}
        if self.heading:
            node["heading"] = self.heading
        if self.page_number:
            node["page"] = self.page_number
        if self.content:
            node["content"] = self.content
        if self.children:
            node["children"] = [c.to_dict() for c in self.children]
        return node


# ---------------------------------------------------------------------------
#  Builder
# ---------------------------------------------------------------------------

class HierarchyBuilder:
    """
    Converts a flat list of ``ContentBlock`` objects into a rooted
    ``SectionNode`` tree.

    Usage
    -----
    >>> builder = HierarchyBuilder(blocks)
    >>> root = builder.build()
    >>> doc_dict = root.to_dict()
    """

    def __init__(
        self,
        blocks: list[ContentBlock],
        *,
        document_title: str = "",
    ) -> None:
        self._blocks = blocks
        self._document_title = document_title

    # ------------------------------------------------------------------
    #  Public API
    # ------------------------------------------------------------------

    def build(self) -> SectionNode:
        """
        Return the root ``SectionNode`` representing the whole document.

        The root's ``heading`` is the document title (may be empty).
        Top-level headings become its direct ``children``.
        """
        root = SectionNode(heading=self._document_title, level=0)

        # Stack of (SectionNode, level).  The root is always at the bottom.
        stack: list[tuple[SectionNode, int]] = [(root, 0)]

        for block in self._blocks:
            if block.block_type == "heading":
                self._push_heading(stack, block)
            elif block.block_type == "table":
                self._append_table(stack, block)
            elif block.block_type in ("paragraph",):
                self._append_paragraph(stack, block)
            else:
                # Future block types (image placeholders, etc.)
                self._append_generic(stack, block)

        return root

    def build_dict(self) -> dict[str, Any]:
        """Convenience: build and immediately return a dict."""
        root = self.build()
        result = root.to_dict()
        # Rename top-level key for clarity
        if "heading" in result:
            result["title"] = result.pop("heading")
        if "children" in result:
            result["sections"] = result.pop("children")
        return result

    # ------------------------------------------------------------------
    #  Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _current(stack: list[tuple[SectionNode, int]]) -> SectionNode:
        """Return the section at the top of the stack."""
        return stack[-1][0]

    def _push_heading(
        self,
        stack: list[tuple[SectionNode, int]],
        block: ContentBlock,
    ) -> None:
        """
        Pop back to the correct parent and push a new child section.
        """
        new_level = block.level

        # Pop until top-of-stack has a *lower* level (= bigger heading)
        while len(stack) > 1 and stack[-1][1] >= new_level:
            stack.pop()

        node = SectionNode(
            heading=block.text,
            level=new_level,
            number=block.number,
            page_number=block.page_number,
        )
        self._current(stack).children.append(node)
        stack.append((node, new_level))

    def _append_paragraph(
        self,
        stack: list[tuple[SectionNode, int]],
        block: ContentBlock,
    ) -> None:
        """
        Parse the paragraph text for embedded bullet / numbered lists,
        then attach to the current section.
        """
        lines = block.text.split("\n")
        buffer_bullets: list[str] = []
        buffer_numbered: list[str] = []
        plain_lines: list[str] = []

        for line in lines:
            stripped = line.strip()
            if not stripped:
                # Flush
                self._flush_list(stack, buffer_bullets, "bullet_list")
                self._flush_list(stack, buffer_numbered, "numbered_list")
                if plain_lines:
                    self._current(stack).content.append({
                        "type": "paragraph",
                        "text": " ".join(plain_lines),
                        "page": block.page_number,
                    })
                    plain_lines = []
                continue

            if is_bullet_item(stripped):
                # Flush any pending plain text first
                if plain_lines:
                    self._current(stack).content.append({
                        "type": "paragraph",
                        "text": " ".join(plain_lines),
                        "page": block.page_number,
                    })
                    plain_lines = []
                self._flush_list(stack, buffer_numbered, "numbered_list")
                buffer_bullets.append(strip_bullet(stripped))

            elif is_numbered_list_item(stripped):
                if plain_lines:
                    self._current(stack).content.append({
                        "type": "paragraph",
                        "text": " ".join(plain_lines),
                        "page": block.page_number,
                    })
                    plain_lines = []
                self._flush_list(stack, buffer_bullets, "bullet_list")
                buffer_numbered.append(strip_number(stripped))

            else:
                self._flush_list(stack, buffer_bullets, "bullet_list")
                self._flush_list(stack, buffer_numbered, "numbered_list")
                plain_lines.append(stripped)

        # Flush remaining
        self._flush_list(stack, buffer_bullets, "bullet_list")
        self._flush_list(stack, buffer_numbered, "numbered_list")
        if plain_lines:
            self._current(stack).content.append({
                "type": "paragraph",
                "text": " ".join(plain_lines),
                "page": block.page_number,
            })

    def _flush_list(
        self,
        stack: list[tuple[SectionNode, int]],
        buffer: list[str],
        list_type: str,
    ) -> None:
        """Flush accumulated list items to the current section."""
        if buffer:
            self._current(stack).content.append({
                "type": list_type,
                "items": list(buffer),
            })
            buffer.clear()

    def _append_table(
        self,
        stack: list[tuple[SectionNode, int]],
        block: ContentBlock,
    ) -> None:
        """Attach a table block to the current section."""
        self._current(stack).content.append({
            "type": "table",
            "data": block.table_data,
            "page": block.page_number,
        })

    def _append_generic(
        self,
        stack: list[tuple[SectionNode, int]],
        block: ContentBlock,
    ) -> None:
        """Fallback: attach any other block type."""
        self._current(stack).content.append({
            "type": block.block_type,
            "text": block.text,
            "page": block.page_number,
        })
