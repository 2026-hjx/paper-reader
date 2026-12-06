"""Selection-level help: translate or explain whatever the user highlighted.

Same prompt style as the DSH plugin's translate_to_zh / explain_term tools, but
running inside the GUI process against the same local Ollama endpoint.
"""

from __future__ import annotations

import re

from pipeline import Config, chat, clip_to_tokens, estimate_tokens

MAX_SELECTION_CHARS = 3000

TRANSLATE_SYSTEM = (
    "你是学术翻译，把用户给出的英文论文片段译成规范的学术中文。"
    "模型名、方法名（如 Transformer）保留英文；专业术语首次出现时在中文之后用括号标注英文原词。"
    "保留公式、符号与引用编号。不要添加解释、总结或英文原文，只输出中文译文。"
)

EXPLAIN_SYSTEM = (
    "你是论文精读助手。用户会给出论文中的一段文字，请用中文解释它的含义："
    "先用一句话说明这段在讲什么，再解释其中的关键术语与它在这篇论文里的作用。"
    "只解释给出的文字，不要编造论文里没有的结论，控制在 200 字以内。"
)


def _clean_selection(text: str) -> str:
    text = (text or "").strip()
    text = re.sub(r"\s+", " ", text)
    return text


def _fit(text: str, cfg: Config, system: str) -> str:
    fixed = estimate_tokens(system) + 24
    budget = max(160, cfg.max_prompt_tokens - fixed)
    return clip_to_tokens(text, budget)


def _call(cfg: Config, system: str, body: str, lead: str) -> dict:
    content = f"{lead}\n{body}"
    reply = chat(
        cfg,
        [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ],
        max_tokens=500,
    )
    return {
        "text": reply["content"].strip(),
        "prompt_tokens": estimate_tokens(system) + estimate_tokens(content) + 8,
        "elapsed": reply["elapsed"],
    }


def translate(selection: str, cfg: Config) -> dict:
    text = _clean_selection(selection)
    if not text:
        raise RuntimeError("没有选中文字")
    if len(text) > MAX_SELECTION_CHARS:
        text = text[:MAX_SELECTION_CHARS]
    result = _call(cfg, TRANSLATE_SYSTEM, _fit(text, cfg, TRANSLATE_SYSTEM), "把下面这段译成学术中文：")
    result["kind"] = "translate"
    return result


def explain(selection: str, cfg: Config) -> dict:
    text = _clean_selection(selection)
    if not text:
        raise RuntimeError("没有选中文字")
    if len(text) > MAX_SELECTION_CHARS:
        text = text[:MAX_SELECTION_CHARS]
    result = _call(cfg, EXPLAIN_SYSTEM, _fit(text, cfg, EXPLAIN_SYSTEM), "解释这一段：")
    result["kind"] = "explain"
    return result


def render(selection: str, result: dict) -> str:
    title = "🌐 翻译" if result["kind"] == "translate" else "💡 解释"
    excerpt = _clean_selection(selection)
    if len(excerpt) > 80:
        excerpt = excerpt[:80] + "…"
    return (
        f"### {title}\n\n"
        f"> {excerpt}\n\n"
        f"{result['text']}\n\n"
        f"<sub>约 {result['prompt_tokens']} token 提示 · {result['elapsed']:.1f} s</sub>"
    )
