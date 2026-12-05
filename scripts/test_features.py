"""Unit checks for export + selection assist (no browser)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gui"))

import assist  # noqa: E402
import export as note_export  # noqa: E402

# ---- JS syntax check -------------------------------------------------------
js = None
sys.path.insert(0, str(ROOT / "gui"))
import app  # noqa: E402

js = app.SELECTION_JS
js_path = ROOT / "scripts" / "_selection.js"
js_path.write_text(f"const fn = {js};\n", encoding="utf-8")
print("js dumped:", js_path, len(js), "chars")

# ---- export ---------------------------------------------------------------
note = note_export.build_note(
    title="Attention Is All You Need",
    summary="本文提出 Transformer……" * 5,
    key_sentences=[
        {"text": "We propose the Transformer.", "para_index": 13},
        {"text": "Self-attention connects all positions.", "para_index": 70},
    ],
    markdown="# Abstract\n\nSome body text.",
    qa_history=[
        {"question": "用了什么优化器？", "answer": "Adam（第 83 段）。"},
        {"question": "有什么局限？", "answer": "计算资源需求高。"},
    ],
    meta={"pages": 15, "kind": "pdf", "chars": 40364},
    audio_engine="sapi",
    audio_voice="Microsoft Huihui",
)
path = note_export.write_note(note, "Attention Is All You Need")
print("\nnote bytes:", len(note), "->", path)
print("head:\n" + "\n".join(note.splitlines()[:12]))
assert "## 导览摘要" in note and "## 关键句" in note and "## 问答记录" in note
assert "Q2. 有什么局限？" in note

# ---- assist (real model) ---------------------------------------------------
from pipeline import Config  # noqa: E402

cfg = Config()
cfg.check()

sample = (
    "Multi-head attention allows the model to jointly attend to information "
    "from different representation subspaces at different positions."
)
tr = assist.translate(sample, cfg)
print("\n[translate]", tr["text"][:200], "| tokens:", tr["prompt_tokens"])
ex = assist.explain(sample, cfg)
print("[explain]", ex["text"][:200], "| tokens:", ex["prompt_tokens"])
assert tr["prompt_tokens"] <= 2000 and ex["prompt_tokens"] <= 2000

# ---- handlers in-process ---------------------------------------------------
translate_handler = app.make_selection_handler(cfg, "translate")
print("\n[handler]", translate_handler(sample)[:120].replace("\n", " "))

state = {
    "title": "Attention Is All You Need",
    "summary": "摘要内容",
    "key_sentences": [{"text": "key one", "para_index": 3}],
    "markdown": "# md",
    "meta": {"pages": 15, "kind": "pdf", "chars": 40364},
    "audio_engine": "sapi",
    "audio_voice": "Huihui",
}
export_handler = app.make_export_handler()
update, status = export_handler(state, [{"question": "q1", "answer": "a1"}])
print("[export handler]", status)

print("\nRESULT: PASS")
