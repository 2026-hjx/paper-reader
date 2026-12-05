"""End-to-end check with gradio_client: summarize, then search, then ask a question.

gradio_client keeps one session per Client instance, so the server-side gr.State
written by /summarize stays visible to /search and /qa.
"""

import sys
from pathlib import Path

from gradio_client import Client, handle_file

PORT = sys.argv[1] if len(sys.argv) > 1 else "7871"
ROOT = Path(__file__).resolve().parent.parent
sample = ROOT / "samples" / "sample_paper_text.pdf"

client = Client(f"http://127.0.0.1:{PORT}/", verbose=False)
print("endpoints:", sorted(client.view_api(return_format="dict")["named_endpoints"]))

print("\n[1] summarize (SAPI Huihui) ...")
result = client.predict(handle_file(str(sample)), "sapi:huihui", api_name="/summarize")
print("status:", result[0], "| summary chars:", len(result[2] or ""))
print("outline lines:", len((result[3] or "").splitlines()))
print("audio_info:", str(result[7])[:150])

print("\n[2] search 'Transformer' ...")
html = str(client.predict("Transformer", api_name="/search"))
print("has <mark>:", "<mark" in html, "| length:", len(html))

print("\n[3] ask a question ...")
_, answer_md = client.predict("这篇论文提出了什么模型？", api_name="/qa")
text = str(answer_md)
print("answer:", text.split("\n")[0][:120])
print("mentions citation:", "第" in text and "段" in text)
print("refused:", "无法回答" in text)

print("\n[4] export note ...")
download, status = client.predict(api_name="/export_note")
print("status:", str(status)[:140])
print("download:", str(download)[:120])

assert "<mark" in html, "search returned no highlight"
assert "无法回答" not in text, "answerable question was refused"
assert "已生成" in str(status), "export did not produce a note"
print("\nRESULT: PASS")
