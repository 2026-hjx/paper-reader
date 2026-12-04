"""Inspect how a document is split into paragraphs (uses the repo's own bridge).

    python inspect_paragraphs.py <paper.pdf> [count]
    python inspect_paragraphs.py                 # falls back to samples/sample_paper.docx
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "plugin" / "python" / "omnilector_bridge.py"

if len(sys.argv) > 1:
    DOCUMENT = Path(sys.argv[1])
else:
    DOCUMENT = ROOT / "samples" / "sample_paper.docx"
COUNT = int(sys.argv[2]) if len(sys.argv) > 2 else 9

if not DOCUMENT.is_file():
    print(f"找不到文件：{DOCUMENT}", file=sys.stderr)
    raise SystemExit(1)

request = json.dumps({"path": str(DOCUMENT), "languages": "zh"})
result = subprocess.run(
    [sys.executable, "-X", "utf8", str(BRIDGE)],
    input=request,
    capture_output=True,
    text=True,
    encoding="utf-8",
)
if result.returncode != 0 and not result.stdout.strip():
    print("STDERR:", result.stderr[-2000:], file=sys.stderr)
    raise SystemExit(1)

data = json.loads(result.stdout)
paragraphs = data["paragraphs"]
print("TITLE:", data["title"], "| paragraphs:", len(paragraphs), "| chars:", data["meta"]["chars"])
for index in range(min(COUNT, len(paragraphs))):
    text = paragraphs[index].replace("\n", " ⏎ ")
    print(f"[{index}] ({len(paragraphs[index])} 字) {text[:500]}")
