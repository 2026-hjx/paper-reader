"""Print format and duration for every preview wav in the audio folder."""

import glob
import os
import wave

for path in sorted(glob.glob(r"D:\paper-reader-audio\*.wav"), key=os.path.getmtime):
    name = os.path.basename(path)
    if "preview" not in name and not name.startswith("windows-sapi-"):
        continue
    try:
        with wave.open(path, "rb") as handle:
            frames = handle.getnframes()
            rate = handle.getframerate()
            channels = handle.getnchannels()
            bits = handle.getsampwidth() * 8
        print(f"{name}\n   {os.path.getsize(path) / 1024:.0f} KB | {channels}ch {bits}bit {rate}Hz | {frames / rate:.1f} s")
    except Exception as exc:  # noqa: BLE001
        print(f"{name}  ERR {exc}")
