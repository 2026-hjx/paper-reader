"""Keyword search over the paragraphs of the parsed paper.

Pure string work, no model, no network. Runs on the paragraph list that
`run_pipeline` already produced, so searching costs milliseconds.
"""

from __future__ import annotations

import html
import re

MAX_HITS = 30
SNIPPET_BEFORE = 80
SNIPPET_AFTER = 160


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


def highlight(text: str, query: str) -> str:
    """Escape the text and wrap every case-insensitive occurrence of query in <mark>."""
    pattern = re.compile(re.escape(query), re.IGNORECASE)
    parts: list[str] = []
    position = 0
    for match in pattern.finditer(text):
        parts.append(_escape(text[position : match.start()]))
        parts.append(
            '<mark style="background:#f6d365;color:#111;padding:0 2px;border-radius:3px;">'
            + _escape(match.group(0))
            + "</mark>"
        )
        position = match.end()
    parts.append(_escape(text[position:]))
    return "".join(parts)


def snippet(text: str, query: str) -> str:
    """A window around the first occurrence, so long paragraphs stay readable."""
    match = re.search(re.escape(query), text, re.IGNORECASE)
    if not match:
        return highlight(text[: SNIPPET_BEFORE + SNIPPET_AFTER], query)
    start = max(0, match.start() - SNIPPET_BEFORE)
    end = min(len(text), match.end() + SNIPPET_AFTER)
    body = highlight(text[start:end], query)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{body}{suffix}"


def search(paragraphs: list[str], query: str, limit: int = MAX_HITS) -> list[tuple[int, str]]:
    """Return [(paragraph_index, html_snippet)] for paragraphs containing query."""
    needle = query.casefold()
    if not needle:
        return []
    hits: list[tuple[int, str]] = []
    for index, text in enumerate(paragraphs):
        if text and needle in text.casefold():
            hits.append((index, snippet(text, query)))
            if len(hits) >= limit:
                break
    return hits


def render(hits: list[tuple[int, str]], query: str, total_paragraphs: int) -> str:
    if not hits:
        return (
            '<div style="padding:12px;color:#c0392b;">'
            f"没有找到包含「{_escape(query)}」的段落（全文 {total_paragraphs} 段）"
            "</div>"
        )

    rows = []
    for index, body in hits:
        rows.append(
            '<div style="padding:8px 10px;border-bottom:1px solid rgba(128,128,128,.25);">'
            f'<div style="font-size:12px;opacity:.65;margin-bottom:2px;">第 {index} 段</div>'
            f'<div style="line-height:1.65;">{body}</div>'
            "</div>"
        )
    more = (
        f'<div style="padding:8px 10px;font-size:12px;opacity:.65;">'
        f"只显示前 {len(hits)} 条，缩小关键词可看到更精确的结果</div>"
        if len(hits) >= MAX_HITS
        else ""
    )
    header = (
        f'<div style="padding:8px 10px;font-size:13px;opacity:.8;">'
        f"找到 <b>{len(hits)}</b> 段包含「{_escape(query)}」（全文 {total_paragraphs} 段）</div>"
    )
    return (
        '<div style="max-height:340px;overflow:auto;border:1px solid rgba(128,128,128,.25);'
        'border-radius:8px;background:rgba(0,0,0,.06);">'
        + header
        + "".join(rows)
        + more
        + "</div>"
    )
