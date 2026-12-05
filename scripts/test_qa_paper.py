"""Real-paper QA check (15 pages). Uses the desktop PDF if present."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gui"))

import qa  # noqa: E402
from pipeline import Config, ingest  # noqa: E402

cfg = Config()
cfg.check()

candidates = [Path.home() / "Desktop" / "1706.03762v7.pdf"]
paper = next((p for p in candidates if p.is_file()), None)
if paper is None:
    print("desktop PDF not found, falling back to samples")
    paper = ROOT / "samples" / "sample_paper_text.pdf"

print("paper:", paper)
doc = ingest(str(paper), cfg)
paragraphs = doc["paragraphs"]
print(f"paragraphs: {len(paragraphs)}  chars: {doc['meta']['chars']}")

questions = [
    "Transformer 相比循环网络有什么优势？",
    "这篇论文用了什么优化器？",
    "作者的午饭吃了什么？",
]

for question in questions:
    ranked = qa.rank(paragraphs, question)
    print(f"\nQ: {question}")
    print("   top hits:", [(i, s) for i, s in ranked[:5]])
    result = qa.answer(question, paragraphs, cfg)
    print("   answer:", result["answer"][:300])
    print("   citations:", result["citations"], "| used:", result["used_paragraphs"], "| tokens:", result["prompt_tokens"])
    assert result["prompt_tokens"] <= 2000, result["prompt_tokens"]

print("\nRESULT: PASS")
