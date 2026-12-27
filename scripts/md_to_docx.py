#!/usr/bin/env python3
"""Convert a Markdown file to DOCX.

This is a small converter for the project's session logs and reports.
It supports headings, bullets, numbered lists, code fences, and plain
paragraphs. Install the dependency first:

    python3 -m pip install python-docx
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

try:
    from docx import Document
except ImportError as error:  # pragma: no cover
    raise SystemExit(
        "python-docx is not installed. Run: python3 -m pip install python-docx"
    ) from error


INLINE = re.compile(r"(\*\*|__|`|\[|\]|\(|\))")
LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def clean(text: str) -> str:
    text = LINK.sub(r"\1 (\2)", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    return text.strip()


def convert(source: Path, target: Path) -> None:
    document = Document()
    in_code = False
    for raw in source.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        if line.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            paragraph = document.add_paragraph(line)
            paragraph.style = "No Spacing"
            continue
        if not line.strip():
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            level = len(heading.group(1))
            document.add_heading(clean(heading.group(2)), level=min(level, 4))
            continue
        if line.lstrip().startswith(("- ", "* ")):
            document.add_paragraph(clean(line.lstrip()[2:]), style="List Bullet")
            continue
        numbered = re.match(r"^\s*\d+\.\s+(.*)$", line)
        if numbered:
            document.add_paragraph(clean(numbered.group(1)), style="List Number")
            continue
        document.add_paragraph(clean(line))
    target.parent.mkdir(parents=True, exist_ok=True)
    document.save(target)
    print(f"Wrote {target}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Markdown file")
    parser.add_argument(
        "--output",
        type=Path,
        help="Output DOCX path (default: same name with .docx)",
    )
    args = parser.parse_args()
    target = args.output or args.source.with_suffix(".docx")
    convert(args.source, target)


if __name__ == "__main__":
    main()
