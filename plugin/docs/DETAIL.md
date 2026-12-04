# paper-reader

Reads exactly one paper at a time, entirely on this machine.

> 状态 / Status: **v1.0 冻结** — all four tools are implemented and verified end to end, including a full offline drill (44.9 s, all steps PASS). See `README.md` and `AUDIT.md` in the project root.

## What it does

| Tool | Purpose | Runs on |
|---|---|---|
| `ingest_document` | Word `.docx`, text PDF, scanned PDF, `.jpg`/`.png` → structured Markdown + paragraphs | local Python + omnilector |
| `explain_term` | explain a paper term in Chinese, with optional surrounding context | local Ollama `qwen2.5:7b` |
| `translate_to_zh` | translate one English paragraph into Chinese | local Ollama `qwen2.5:7b` |
| `summarize_for_reading` | 300–500 character reading guide + 3–5 key sentences, then spoken as a `.wav` | local Ollama + Piper |

## Usage

1. `ingest_document` with the absolute path of the paper. It returns a `docId`, the Markdown, and the paragraph list.
2. `summarize_for_reading` with that `docId` (or the Markdown) to get the reading guide and an audio file.
3. `explain_term` / `translate_to_zh` for anything unclear while reading.

## Scope and limits

- One document per session; no retrieval index, no vector store, no cross-document search.
- Text-to-speech covers only the reading-guide summary, not the full paper, and there is no word-level highlight alignment.
- Scanned pages are OCRed on CPU: allow several seconds per page, and set `maxPages` (default 80) for long documents.
- Paragraph boundaries are reconstructed from text flow, not from the publisher's layout; multi-column papers keep reading order from the OCR engine.
- Every model call is capped at roughly 2000 prompt tokens, so long sections are processed in windows.

## Offline guarantees

- The only network endpoint in the code is `http://127.0.0.1:11434/v1` (Ollama).
- No search, crawl, or fetch tool is registered.
- Document parsing and speech never leave the machine: `omnilector` runs in a local Python process, Piper is a local executable.

## Configuration

`cordis.patch.yml` carries the interpreter path, OCR language, model endpoint, and Piper paths. Adjust them there; the values are read at activation.
