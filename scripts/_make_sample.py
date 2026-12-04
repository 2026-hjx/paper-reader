"""Build a small sample .docx (Chinese + English, heading, table) for pipeline tests."""

from pathlib import Path

from docx import Document
from docx.shared import Pt

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
SAMPLES.mkdir(parents=True, exist_ok=True)

doc = Document()
doc.add_heading("Attention Is All You Need — 阅读样例", level=1)

doc.add_paragraph(
    "Abstract: The dominant sequence transduction models are based on complex recurrent or "
    "convolutional neural networks that include an encoder and a decoder. We propose a new "
    "simple network architecture, the Transformer, based solely on attention mechanisms."
)

doc.add_heading("1 Introduction", level=2)
doc.add_paragraph(
    "Recurrent neural networks, long short-term memory and gated recurrent neural networks in "
    "particular, have been firmly established as state of the art approaches in sequence modeling."
)
doc.add_paragraph("自注意力机制允许模型在不依赖循环结构的情况下建模长距离依赖，这一点是本论文的核心贡献。")

doc.add_heading("2 Model Architecture", level=2)
doc.add_paragraph(
    "The Transformer follows this overall architecture using stacked self-attention and "
    "point-wise, fully connected layers for both the encoder and decoder."
)

table = doc.add_table(rows=3, cols=3)
table.style = "Table Grid"
hdr = table.rows[0].cells
hdr[0].text, hdr[1].text, hdr[2].text = "Layer", "Complexity", "Sequential ops"
for i, row in enumerate(
    [
        ("Self-attention", "O(n^2 d)", "O(1)"),
        ("Recurrent", "O(n d^2)", "O(n)"),
    ],
    start=1,
):
    cells = table.rows[i].cells
    for j, val in enumerate(row):
        cells[j].text = val

p = doc.add_paragraph("关键词：Transformer；自注意力；机器翻译。")
p.runs[0].font.size = Pt(10)

doc.save(str(SAMPLES / "sample_paper.docx"))
print("saved sample_paper.docx")
