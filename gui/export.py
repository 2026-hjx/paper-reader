"""Build a Markdown reading note from the current session and write it to disk."""

from __future__ import annotations

import re
import tempfile
import time
from pathlib import Path

MAX_EMBEDDED_MARKDOWN = 200_000  # 超过就不再内嵌原文，避免笔记变成几 MB


def _safe_filename(title: str) -> str:
    base = re.sub(r"[\\/:*?\"<>|\r\n]+", "_", (title or "paper").strip())
    base = re.sub(r"\s+", " ", base)[:60].strip() or "paper"
    return base


def build_note(
    title: str,
    summary: str,
    key_sentences: list[dict] | None = None,
    markdown: str = "",
    qa_history: list[dict] | None = None,
    meta: dict | None = None,
    audio_engine: str = "",
    audio_voice: str = "",
    outline: str = "",
) -> str:
    meta = meta or {}
    key_sentences = key_sentences or []
    qa_history = qa_history or []

    lines: list[str] = [f"# {title or '未命名论文'}", ""]

    facts = [
        f"- 页数：{meta.get('pages', '?')}",
        f"- 类型：{meta.get('kind', '?')}",
        f"- 字数：{meta.get('chars', 0):,}",
    ]
    if audio_engine:
        facts.append(f"- 朗读：{audio_engine}" + (f" / {audio_voice}" if audio_voice else ""))
    facts.append(f"- 导出时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
    lines += ["## 元信息", "", *facts, ""]

    lines += ["## 导览摘要", "", summary.strip() if summary else "（未生成）", ""]

    lines += ["## 结构大纲", ""]
    lines += [outline.strip() if outline else "（未生成）", ""]

    lines += ["## 关键句", ""]
    if key_sentences:
        for index, item in enumerate(key_sentences, start=1):
            lines.append(f"{index}. （第 {item.get('para_index', '?')} 段）{item.get('text', '').strip()}")
    else:
        lines.append("（未生成）")
    lines.append("")

    lines += ["## 问答记录", ""]
    if qa_history:
        for index, item in enumerate(qa_history, start=1):
            question = (item.get("question") or "").strip()
            answer = (item.get("answer") or "").strip()
            lines += [f"### Q{index}. {question}", "", answer, ""]
    else:
        lines += ["（本次没有提问）", ""]

    if markdown.strip():
        lines += ["## 原文 Markdown", ""]
        if len(markdown) <= MAX_EMBEDDED_MARKDOWN:
            lines += [markdown.strip(), ""]
        else:
            lines += [f"（原文约 {len(markdown):,} 字符，过长未内嵌；请回到 WebUI 查看）", ""]

    return "\n".join(lines).rstrip() + "\n"


def write_note(content: str, title: str = "", out_dir: str | None = None) -> str:
    directory = Path(out_dir) if out_dir else Path(tempfile.gettempdir()) / "paper-reader-notes"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = directory / f"{_safe_filename(title)}-{stamp}.md"
    path.write_text(content, encoding="utf-8")
    return str(path)
