"""Local checks for the keyword search layer (no server, no model)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gui"))

import search as paper_search  # noqa: E402
from pipeline import Config, ingest  # noqa: E402

print("== highlight ==")
print(paper_search.highlight("Transformer 模型与 transformer 变体", "transformer"))

print("\n== snippet ==")
long_text = "A" * 200 + " 这里提到 Attention 机制。" + "B" * 200
print(paper_search.snippet(long_text, "attention")[:220])

print("\n== render (no hits) ==")
print(paper_search.render([], "xyz", 10)[:120])

print("\n== real document ==")
cfg = Config()
cfg.check()
doc = ingest(str(ROOT / "samples" / "sample_paper.docx"), cfg)
paragraphs = doc["paragraphs"]
print("paragraphs:", len(paragraphs))

for needle in ("Transformer", "attention", "不存在的词xyz"):
    hits = paper_search.search(paragraphs, needle)
    print(f"\nquery={needle!r} -> {len(hits)} hits")
    if hits:
        index, body = hits[0]
        print(f"  第 {index} 段: {body[:180]}")
    html_block = paper_search.render(hits, needle, len(paragraphs))
    assert "<mark" in html_block or "没有找到" in html_block
print("\nall assertions passed")
