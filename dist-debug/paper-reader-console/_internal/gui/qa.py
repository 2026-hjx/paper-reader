"""Question answering over one parsed paper.

Pipeline: rank paragraphs by keyword overlap -> pack the best ones into a
2000-token prompt -> one local chat call -> answer plus cited paragraph numbers.

No embeddings, no vector store: this is a single-document reader, and the
paragraph list is already small enough to rank with plain string matching.
"""

from __future__ import annotations

import re
import time

from pipeline import Config, chat, clip_to_tokens, estimate_tokens

TOP_K = 6
MAX_ANSWER_CHARS = 600

QUESTION_MARKERS = (
    "？",
    "?",
    "为什么",
    "为何",
    "怎么",
    "如何",
    "哪些",
    "哪个",
    "是否",
    "有没有",
    "能否",
    "是什么",
    "多少",
    "区别",
    "吗",
)

# 纯虚词，不作为检索词；"方法/论文/研究" 这类实词要保留
STOPWORDS = {
    "的", "了", "是", "在", "和", "与", "及", "或", "有", "这", "那", "它",
    "什么", "怎么", "如何", "为什么", "哪些", "哪个", "是否", "请问", "吗",
    "呢", "吧", "啊", "我", "你", "他", "她", "们", "一下", "可以", "能够",
}

SYSTEM = (
    "你是论文阅读助手。用户会给你若干【论文段落】和一个问题。"
    "严格规则：\n"
    "1. 只能依据给出的段落回答，不得使用段落之外的知识；\n"
    "2. 每条结论后面用（第 N 段）标注依据的段号；\n"
    "3. 如果段落里找不到答案，只输出：根据提供的段落无法回答该问题。不得编造、不得猜测、不得用常识补充；\n"
    "4. 用中文回答，先给结论再给依据，总长度不超过 200 字。"
)


# 提问常用词 → 论文里可能出现的说法（中文提问、英文正文时尤其有用）
SYNONYMS = {
    "方法": ["method", "methods", "approach", "architecture", "model"],
    "局限": ["limitation", "limitations", "缺点", "不足", "限制"],
    "贡献": ["contribution", "contributions", "novelty", "创新"],
    "结果": ["result", "results", "performance", "性能"],
    "实验": ["experiment", "experiments", "evaluation", "评估"],
    "数据": ["dataset", "datasets", "data", "corpus"],
    "结论": ["conclusion", "conclusions"],
    "优点": ["advantage", "advantages", "优势"],
    "原理": ["mechanism", "机制"],
    "训练": ["training", "train"],
    "效果": ["performance", "effect", "表现"],
    "模型": ["model", "models", "architecture"],
    "架构": ["architecture", "network"],
    "注意力": ["attention", "self-attention"],
    "翻译": ["translation", "translate"],
    "优化器": ["optimizer", "adam", "adagrad"],
    "优化": ["optimization", "optimizer"],
    "学习率": ["learning rate", "warmup"],
    "超参数": ["hyperparameter", "hyperparameters"],
    "正则": ["regularization", "dropout"],
    "过拟合": ["overfitting", "regularization"],
    "数据集": ["dataset", "corpus", "data set"],
    "指标": ["metric", "bleu", "accuracy"],
    "编码器": ["encoder"],
    "解码器": ["decoder"],
    "位置编码": ["positional encoding", "position"],
    "损失": ["loss"],
    "梯度": ["gradient"],
    "并行": ["parallel", "parallelization"],
    "复杂度": ["complexity"],
    "参数量": ["parameters", "parameter count"],
}


def looks_like_question(text: str) -> bool:
    clean = (text or "").strip()
    if not clean:
        return False
    if clean.endswith(("？", "?")):
        return True
    if any(marker in clean for marker in QUESTION_MARKERS):
        return True
    return False


def _terms(question: str) -> list[str]:
    """Latin words plus CJK 2/3-grams, minus pure function words, plus synonyms."""
    terms: set[str] = set()
    for word in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", question):
        terms.add(word.lower())
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", question):
        if len(run) <= 6:
            terms.add(run)
        for index in range(len(run) - 1):
            terms.add(run[index : index + 2])
        for index in range(len(run) - 2):
            terms.add(run[index : index + 3])

    lowered = question.casefold()
    for key, values in SYNONYMS.items():
        if key in lowered:
            terms.update(value.casefold() for value in values)

    return [term for term in terms if term not in STOPWORDS and len(term) >= 2][:60]


def rank(paragraphs: list[str], question: str, top_k: int = TOP_K) -> list[tuple[int, int]]:
    """Return [(paragraph_index, score)] sorted by score desc."""
    terms = _terms(question)
    scored: list[tuple[int, int]] = []
    for index, text in enumerate(paragraphs):
        if not text or not text.strip():
            continue
        haystack = text.casefold()
        score = 0
        for term in terms:
            hits = haystack.count(term)
            if hits:
                # 长词更值钱；单段命中次数封顶 3，避免长段落靠体量取胜
                score += min(hits, 3) * len(term)
        if score:
            scored.append((index, score))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return scored[:top_k]


def build_context(paragraphs: list[str], selection: list[int], budget: int) -> tuple[str, list[int]]:
    """Pack selected paragraphs into a budgeted, index-labelled block."""
    blocks: list[str] = []
    used: list[int] = []
    spent = 0
    for index in selection:
        text = paragraphs[index].strip()
        block = f"[第 {index} 段] {text}"
        cost = estimate_tokens(block) + 4
        if spent + cost > budget:
            continue
        blocks.append(block)
        used.append(index)
        spent += cost
    return "\n\n".join(blocks), used


def _abstract_candidates(paragraphs: list[str]) -> list[int]:
    """Title/abstract area: nearly every 'what does this paper propose' answer lives there."""
    for index, text in enumerate(paragraphs[:25]):
        head = re.sub(r"^#{1,6}\s*", "", text.strip())
        if re.match(r"^(abstract|摘要)\b", head, re.I):
            return [index] + ([index + 1] if index + 1 < len(paragraphs) else [])
    return [1] if len(paragraphs) > 1 else []


def answer(
    question: str,
    paragraphs: list[str],
    cfg: Config,
    on_progress=None,
) -> dict:
    started = time.time()
    report = on_progress or (lambda _message: None)

    if not paragraphs:
        raise RuntimeError("还没有解析好的论文，请先上传并点「一键总结」")

    question = question.strip()
    report("检索相关段落…")
    ranked = rank(paragraphs, question)

    if ranked:
        selection = [index for index, _score in ranked]
        matched = True
    else:
        # 没有任何词命中时，退回标题/摘要/引言，让模型有机会说"无法回答"
        selection = list(range(min(3, len(paragraphs))))
        matched = False

    # 摘要几乎总能回答"这篇论文做了什么"，补进上下文（不重复、预算允许时）
    for index in _abstract_candidates(paragraphs):
        if index not in selection:
            selection.append(index)

    fixed = estimate_tokens(SYSTEM) + estimate_tokens(question) + 24
    budget = max(200, cfg.max_prompt_tokens - fixed)
    context, used = build_context(paragraphs, selection, budget)
    prompt_tokens = estimate_tokens(SYSTEM) + estimate_tokens(context) + estimate_tokens(question) + 16

    if not used:
        return {
            "answer": "根据提供的段落无法回答该问题。",
            "citations": [],
            "matched": matched,
            "used_paragraphs": [],
            "prompt_tokens": prompt_tokens,
            "elapsed": time.time() - started,
        }

    report(f"命中 {len(used)} 段，模型作答中…")
    user = (
        f"【论文段落】（只依据这些内容回答）\n{context}\n\n"
        f"问题：{question}"
    )

    reply = chat(
        cfg,
        [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user},
        ],
        max_tokens=420,
    )

    text = reply["content"].strip()
    if len(text) > MAX_ANSWER_CHARS:
        cut = text[:MAX_ANSWER_CHARS]
        stop = max(cut.rfind("。"), cut.rfind("\n"))
        text = cut[: stop + 1] if stop > 200 else cut

    citations = sorted({int(n) for n in re.findall(r"第\s*(\d+)\s*段", text)})
    return {
        "answer": text,
        "citations": citations,
        "matched": matched,
        "used_paragraphs": used,
        "prompt_tokens": prompt_tokens,
        "elapsed": reply["elapsed"],
    }


def render(result: dict, question: str) -> str:
    """Markdown block for the UI: answer first, then provenance."""
    lines = [result["answer"], ""]
    details: list[str] = []
    if result["citations"]:
        details.append("引用：" + "、".join(f"第 {n} 段" for n in result["citations"]))
    if result["used_paragraphs"]:
        details.append(
            "检索段落：" + "、".join(str(n) for n in result["used_paragraphs"])
        )
    details.append(f"约 {result['prompt_tokens']} token 提示 · {result['elapsed']:.1f} s")
    lines.append("<sub>" + " ｜ ".join(details) + "</sub>")
    if not result["matched"]:
        lines.append(
            "\n<sub>⚠️ 问题里的词没有命中任何段落，本次只把摘要/引言交给了模型。</sub>"
        )
    return "\n".join(lines)
