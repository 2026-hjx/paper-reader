#!/usr/bin/env python
"""Phase 0 probe: is omnilector installed and offline-ready?

Usage:
    python check_omnilector.py                 # environment only
    python check_omnilector.py D:\\path\\a.pdf  # also run a real conversion

Exit code 0 = ready, 1 = not ready.
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

OK, BAD, WARN = "[ OK ]", "[FAIL]", "[WARN]"
failed = False


def say(tag: str, msg: str) -> None:
    global failed
    if tag is BAD:
        failed = True
    print(f"{tag} {msg}")


print("== Python ==")
say(OK, f"interpreter: {sys.executable}")
say(OK, f"version: {sys.version.split()[0]} ({sys.platform})")
if sys.version_info < (3, 10):
    say(BAD, "omnilector requires Python >= 3.10")
if sys.version_info >= (3, 14):
    say(WARN, "Python 3.14: some optional wheels (rapid-layout/rapid-table) may lack cp314 builds")

print("\n== omnilector import ==")
try:
    mod = importlib.import_module("omnilector")
except Exception as exc:  # noqa: BLE001
    say(BAD, f"import omnilector failed: {exc.__class__.__name__}: {exc}")
    mod = None
else:
    ver = getattr(mod, "__version__", None) or "unknown"
    say(OK, f"omnilector {ver} at {Path(mod.__file__).parent}")
    public = sorted(n for n in dir(mod) if not n.startswith("_"))
    say(OK, f"public API: {', '.join(public[:12])}{' ...' if len(public) > 12 else ''}")

print("\n== optional backend packages ==")
for name in ("docx", "openpyxl", "pptx", "fitz", "rapidocr", "onnxruntime", "rapid_layout", "rapid_table", "PIL"):
    try:
        m = importlib.import_module(name)
        say(OK, f"{name}: {getattr(m, '__version__', 'present')}")
    except Exception as exc:  # noqa: BLE001
        say(WARN, f"{name}: missing ({exc.__class__.__name__})")

print("\n== OCR model cache (offline requirement) ==")
candidates = []
for env in ("OMNILECTOR_HOME", "OMNILECTOR_MODELS", "XDG_DATA_HOME"):
    v = os.environ.get(env)
    if v:
        candidates.append(Path(v))
candidates += [
    Path.home() / ".omnilector",
    Path.home() / ".cache" / "omnilector",
    Path(os.environ.get("LOCALAPPDATA", "")) / "omnilector",
    Path(os.environ.get("APPDATA", "")) / "omnilector",
]
found_any = False
for c in candidates:
    if c.exists():
        found_any = True
        total = 0
        files = 0
        for p in c.rglob("*"):
            if p.is_file():
                files += 1
                total += p.stat().st_size
        say(OK, f"{c}  ({files} files, {total / 1e6:.1f} MB)")


def report_model_dir(label: str, value: object) -> None:
    print(f"   {label}: {value}")


for attr in ("MODEL_DIR", "models_dir", "MODELS_DIR", "get_model_dir"):
    if mod is not None and hasattr(mod, attr):
        val = getattr(mod, attr)
        try:
            val = val() if callable(val) else val
        except Exception:  # noqa: BLE001
            continue
        report_model_dir(attr, val)

if not found_any:
    say(WARN, "no omnilector model cache directory found yet (run: omnilector download --lang zh)")

print("\n== conversion smoke test ==")
if len(sys.argv) > 1:
    src = Path(sys.argv[1]).expanduser()
    if not src.is_file():
        say(BAD, f"file not found: {src}")
    elif mod is None:
        say(BAD, "cannot convert: omnilector not importable")
    else:
        fn = None
        for candidate in ("to_markdown", "extract", "convert", "to_md", "read"):
            if hasattr(mod, candidate):
                fn = getattr(mod, candidate)
                break
        if fn is None:
            say(WARN, f"no obvious entry point on package root; module members: {[n for n in dir(mod) if not n.startswith('_')]}")
        else:
            try:
                out = fn(str(src))
                text = out if isinstance(out, str) else str(out)
                say(OK, f"converted {src.name}: {len(text)} chars, first line: {text.splitlines()[0][:80] if text else '<empty>'}")
            except Exception as exc:  # noqa: BLE001
                say(BAD, f"conversion raised {exc.__class__.__name__}: {exc}")
else:
    say(WARN, "skipped (pass a document path to test a real conversion)")

print("\n== result ==")
print("READY" if not failed else "NOT READY")
sys.exit(0 if not failed else 1)
