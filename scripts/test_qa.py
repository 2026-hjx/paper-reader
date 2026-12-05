"""Checks for gui/qa.py: routing heuristic, ranking, and the grounded answer."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gui"))

import qa  # noqa: E402
from pipeline import Config, ingest  # noqa: E402

print("== routing ==")
for text in ("Transformer", "attention 机制", "这篇论文的方法有什么局限性？", "作者为什么这样设计", "BLEU"):
    print(f"  {text!r:32} -> question={qa.looks_like_question(text)}")

cfg = Config()
cfg.check()
doc = ingest(str(ROOT / "samples" / "sample_paper.docx"), cfg)
paragraphs = doc["paragraphs"]
print(f"\nparagraphs: {len(paragraphs)}")

print("\n== ranking ==")
for index, score in qa.rank(paragraphs, "这篇论文的方法有什么局限性？"):
    print(f"  第 {index} 段  score={score}  {paragraphs[index][:60]}")

print("\n== answer: in-scope question ==")
result = qa.answer("这篇论文的方法有什么局限性？", paragraphs, cfg)
print("answer:", result["answer"])
print("citations:", result["citations"], "used:", result["used_paragraphs"], "tokens:", result["prompt_tokens"])

print("\n== answer: out-of-scope question (must refuse) ==")
result2 = qa.answer("作者午饭吃了什么？", paragraphs, cfg)
print("answer:", result2["answer"])
print("matched:", result2["matched"], "used:", result2["used_paragraphs"])

print("\n== answer: answerable question ==")
result3 = qa.answer("这篇论文提出了什么模型？", paragraphs, cfg)
print("answer:", result3["answer"])
print("citations:", result3["citations"], "used:", result3["used_paragraphs"], "tokens:", result3["prompt_tokens"])

assert result["prompt_tokens"] <= 2000, result["prompt_tokens"]
assert result3["prompt_tokens"] <= 2000, result3["prompt_tokens"]
assert "无法回答" not in result3["answer"], "answerable question was refused"
print("\nRESULT: PASS")
