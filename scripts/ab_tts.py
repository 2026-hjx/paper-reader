"""Fair A/B: the SAME text through SAPI and through Piper."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gui"))

from pipeline import Config, prepare_speech, synthesize, wav_seconds  # noqa: E402

text = (ROOT / "samples" / "summary_sample.txt").read_text(encoding="utf-8").strip()
cfg = Config()
print(f"source chars: {len(text)}")

jobs = [
    ("sapi:huihui", "sapi", "huihui", True),
    ("piper:huayan", "piper", "huayan", False),
]

for label, engine, voice, keep_latin in jobs:
    speech = prepare_speech(text, cfg, keep_latin=keep_latin)
    info = synthesize(speech, cfg, tag=f"ab-{engine}", engine=engine, voice=voice)
    print(f"\n=== {label} ===")
    print("speech text:", speech[:160].replace("\n", " / "))
    print(
        f"bytes={info['bytes'] / 1024:.0f} KB  seconds={wav_seconds(info['path']):.1f}  "
        f"voice={info.get('voice')}"
    )
    print("file:", info["path"])
