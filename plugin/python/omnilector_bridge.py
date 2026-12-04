#!/usr/bin/env python
"""paper-reader / omnilector bridge.

Reads one JSON request on stdin, writes one JSON object on stdout.
Never writes anything else to stdout: all diagnostics go to stderr.

Request:
    {"path": "<abs path>", "file": "<original file name>",
     "languages": "zh", "layout": true, "maxPages": 60}

Response (ok):
    {"ok": true,
     "title": "...",
     "markdown": "...",
     "paragraphs": ["...", ...],
     "meta": {"kind": "pdf", "pages": 9, "methods": ["ocr"], "engines": ["rapidocr"],
              "warnings": [], "chars": 12345, "elapsedMs": 8123}}

Response (error):
    {"ok": false, "error": {"code": "FILE_NOT_FOUND", "message": "..."}}
"""
from __future__ import annotations

import json
import re
import sys
import time
import traceback
from pathlib import Path

MAX_PARAGRAPH_CHARS = 2000
TERMINATORS = ".!?。！？…:：;；"
CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
HEADING_LIKE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?\s+\S"
    r"|(?:abstract|introduction|related\s+work|background|method(?:s|ology)?|approach|"
    r"experiments?|evaluation|results?|discussion|conclusions?|references|"
    r"acknowledg(?:e)?ments?|appendix|摘要|引言|绪论|相关工作|方法|实验|结果|讨论|结论|参考文献)\b)",
    re.IGNORECASE,
)
PAGE_MARKER = re.compile(r"^#{1,6}\s*Page\s+\d+\s*$", re.IGNORECASE)


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    sys.stdout.flush()


def fail(code: str, message: str) -> None:
    emit({"ok": False, "error": {"code": code, "message": message}})
    sys.exit(2)


def split_blocks(markdown: str) -> list[str]:
    blocks: list[str] = []
    current: list[str] = []
    for line in markdown.splitlines():
        if line.strip() == "":
            if current:
                blocks.append("\n".join(current))
                current = []
            continue
        current.append(line.rstrip())
    if current:
        blocks.append("\n".join(current))
    return blocks


def classify(block: str) -> str:
    first = block.lstrip()
    if first.startswith("#"):
        return "heading"
    if first.startswith("|"):
        return "table"
    if first.startswith(("- ", "* ")) or re.match(r"^\d+[.)]\s", first):
        return "list"
    return "paragraph"


def join_text(left: str, right: str) -> str:
    if not left:
        return right
    if left.endswith("-") and not left.endswith("--"):
        return left[:-1] + right  # de-hyphenate a wrapped English word
    if CJK.match(left[-1]) and CJK.match(right[0]):
        return left + right  # no space between CJK fragments
    return left + " " + right


def dewrap(lines: list[str]) -> list[str]:
    """Turn visual lines (PDF wrapping, docx one-line paragraphs) into logical paragraphs."""
    paragraphs: list[str] = []
    buffer = ""
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if not buffer:
            buffer = line
            continue
        previous = buffer.rstrip()
        if HEADING_LIKE.match(line):
            paragraphs.append(buffer)
            buffer = line
        elif previous.endswith(tuple(TERMINATORS)) or HEADING_LIKE.match(previous):
            paragraphs.append(buffer)
            buffer = line
        else:
            buffer = join_text(buffer, line)
    if buffer:
        paragraphs.append(buffer)
    return paragraphs


def to_paragraphs(markdown: str) -> list[str]:
    result: list[str] = []
    for block in split_blocks(markdown):
        if PAGE_MARKER.match(block.strip()):
            continue  # page breaks stay in the Markdown, not in the paragraph list
        kind = classify(block)
        if kind in ("table", "list", "heading"):
            result.append(block.strip()[:MAX_PARAGRAPH_CHARS])
        else:
            result.extend(p[:MAX_PARAGRAPH_CHARS] for p in dewrap(block.splitlines()))
    # Drop leftovers that carry no text at all.
    return [p for p in result if p.strip()]


CONTINUATION_WORDS = {
    "to", "and", "or", "for", "with", "of", "in", "the", "a", "an", "by", "from",
    "on", "at", "as", "that", "is", "are", "we", "this", "its", "their", "our",
}


def looks_like_title(line: str) -> bool:
    text = line.strip()
    if not 8 <= len(text) <= 120:
        return False
    if any(mark in text for mark in ("@", "∗", "†", "‡", "http")):
        return False
    if text.endswith((".", "。", "?", "!", ":", "；", ";")):
        return False
    words = text.split()
    if not 2 <= len(words) <= 14:
        return False
    # A line that stops on a function word is a wrapped sentence, not a title.
    if words[-1].lower().strip(",;:") in CONTINUATION_WORDS:
        return False
    capitalized = sum(1 for word in words if word[:1].isupper() or CJK.match(word[:1]))
    return capitalized >= max(2, int(len(words) * 0.6))


def derive_title(blocks: list[str], file_name: str) -> tuple[list[str], str]:
    """Recover the paper title from a leading heading or the first title-looking line."""
    if blocks:
        first = blocks[0].lstrip()
        if first.startswith("# ") and first[2:].strip().lower() == file_name.strip().lower():
            blocks = blocks[1:]

    for block in blocks[:40]:
        stripped = block.strip()
        if not stripped.startswith("#") or PAGE_MARKER.match(stripped):
            continue
        text = stripped.lstrip("#").strip()
        # "Abstract" or "1 Introduction" name a section, not the paper.
        if text and not HEADING_LIKE.match(text):
            return blocks, text

    # PDF text often arrives as one block per page, so the title is a middle line.
    for block in blocks[:8]:
        for line in block.splitlines()[:14]:
            candidate = line.strip()
            if not candidate or candidate.startswith(("#", "|", "- ", "* ")):
                continue
            if HEADING_LIKE.match(candidate):
                continue
            if looks_like_title(candidate):
                return blocks, candidate

    return blocks, Path(file_name).stem


def main() -> None:
    started = time.time()
    raw = sys.stdin.read()
    try:
        request = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        fail("BAD_REQUEST", f"request is not valid JSON: {exc}")

    target = Path(str(request.get("path") or "")).expanduser()
    if not target.is_file():
        fail("FILE_NOT_FOUND", f"no such file: {target}")

    try:
        import omnilector
    except Exception as exc:  # noqa: BLE001
        fail("OMNILECTOR_MISSING", f"cannot import omnilector: {exc}. Run the install script first.")

    options: dict[str, object] = {}
    languages = request.get("languages") or "zh"
    options["languages"] = languages
    if request.get("layout") is not None:
        options["layout"] = bool(request["layout"])
    max_pages = request.get("maxPages")
    if isinstance(max_pages, int) and max_pages > 0:
        options["max_pages"] = max_pages

    try:
        document = omnilector.read(str(target), **options)
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        code = "UNSUPPORTED_FORMAT" if "Unsupported" in name else "CONVERSION_FAILED"
        fail(code, f"{name}: {exc}")

    if getattr(document, "error", None) is not None:
        err = document.error
        fail("CONVERSION_FAILED", f"{type(err).__name__}: {err}")

    markdown = document.to_markdown() or ""
    blocks = split_blocks(markdown)
    blocks, title = derive_title(blocks, target.name)
    markdown = "\n\n".join(blocks).strip() + "\n"
    paragraphs = to_paragraphs(markdown)

    methods = []
    for page in getattr(document, "pages", []) or []:
        method = getattr(page, "method", None)
        if method and method not in methods:
            methods.append(method)

    engines = list(getattr(document, "engines", []) or [])
    warnings = list(getattr(document, "warnings", []) or [])

    emit(
        {
            "ok": True,
            "title": title,
            "markdown": markdown,
            "paragraphs": paragraphs,
            "meta": {
                "kind": getattr(document, "kind", "unknown"),
                "pages": len(getattr(document, "pages", []) or []),
                "methods": methods,
                "engines": engines,
                "warnings": warnings[:20],
                "chars": len(markdown),
                "elapsedMs": int((time.time() - started) * 1000),
            },
        }
    )


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        traceback.print_exc(file=sys.stderr)
        fail("INTERNAL", traceback.format_exc(limit=3).splitlines()[-1][:400])
