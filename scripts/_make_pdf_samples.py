"""Build text-PDF and scanned-PDF samples, then test omnilector on them."""

import time
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

S = Path(__file__).resolve().parent.parent / "samples"
S.mkdir(parents=True, exist_ok=True)

BODY = """Abstract
The dominant sequence transduction models are based on complex recurrent or convolutional
neural networks that include an encoder and a decoder. We propose a new simple network
architecture, the Transformer, based solely on attention mechanisms.

1 Introduction
Recurrent neural networks have been firmly established as state of the art approaches in
sequence modeling. Self-attention allows the model to capture long-range dependencies
without recurrence.

2 Model Architecture
The Transformer uses stacked self-attention and point-wise fully connected layers for both
the encoder and the decoder. Each layer has two sub-layers.
"""

# --- text PDF -------------------------------------------------------------
pdf = pymupdf.open()
page = pdf.new_page()
rect = pymupdf.Rect(60, 60, 540, 780)
page.insert_textbox(rect, BODY, fontsize=10, fontname="helv")
pdf.save(S / "sample_paper_text.pdf")
pdf.close()
print("wrote sample_paper_text.pdf")

# --- scanned PDF (image only, no text layer) ------------------------------
font = None
for cand in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simsun.ttc", r"C:\Windows\Fonts\arial.ttf"):
    if Path(cand).exists():
        try:
            font = ImageFont.truetype(cand, 26)
            break
        except Exception:  # noqa: BLE001
            continue
if font is None:
    font = ImageFont.load_default()

img = Image.new("RGB", (1240, 1754), "white")  # A4 @150dpi
draw = ImageDraw.Draw(img)
y = 90
for line in BODY.splitlines():
    draw.text((100, y), line, fill="black", font=font)
    y += 46
img_path = S / "sample_paper_scan.png"
img.save(img_path)
print("wrote sample_paper_scan.png")

scan_pdf = pymupdf.open()
p = scan_pdf.new_page(width=595, height=842)
p.insert_image(pymupdf.Rect(0, 0, 595, 842), filename=str(img_path))
scan_pdf.save(S / "sample_paper_scan.pdf")
scan_pdf.close()
print("wrote sample_paper_scan.pdf")

# --- conversions ----------------------------------------------------------
import omnilector

for name in ("sample_paper_text.pdf", "sample_paper_scan.png", "sample_paper_scan.pdf"):
    path = S / name
    for kw in ({}, {"layout": True}):
        t = time.time()
        try:
            doc = omnilector.read(str(path), languages="zh", **kw)
            md = doc.to_markdown()
            el = time.time() - t
            heads = [ln for ln in md.splitlines() if ln.startswith("#")]
            print(f"{name} {kw or 'default'}: {el:.1f}s chars={len(md)} pages={len(doc.pages)} "
                  f"method={[pg.method for pg in doc.pages][:3]} heads={heads[:4]}")
            if kw:
                print("   sample:", " / ".join(md.splitlines()[:5])[:220])
        except Exception as exc:  # noqa: BLE001
            print(f"{name} {kw}: ERROR {type(exc).__name__}: {exc}")
