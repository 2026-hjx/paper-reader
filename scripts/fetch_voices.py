"""Download alternative Chinese Piper voices with progress, via the HF mirror."""

import os
import shutil
import urllib.request

BASES = [
    "https://hf-mirror.com/rhasspy/piper-voices/resolve/main/zh/zh_CN",
    "https://huggingface.co/rhasspy/piper-voices/resolve/main/zh/zh_CN",
]
TARGET = r"D:\piper_windows_amd64\piper"

VOICES = {
    "chaowen": "chaowen/medium/zh_CN-chaowen-medium",
    "xiao_ya": "xiao_ya/medium/zh_CN-xiao_ya-medium",
}


def download(url: str, dest: str) -> bool:
    tmp = dest + ".part"
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "paper-reader/1.0"})
        with urllib.request.urlopen(request, timeout=30) as response:
            total = int(response.headers.get("content-length") or 0)
            done = 0
            with open(tmp, "wb") as handle:
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    handle.write(chunk)
                    done += len(chunk)
                    if total and done % (5 * 1024 * 1024) < 1024 * 256:
                        print(f"    {done / 1024 / 1024:.1f}/{total / 1024 / 1024:.1f} MB", flush=True)
        if total and done < total:
            print(f"    incomplete ({done}/{total})", flush=True)
            os.remove(tmp)
            return False
        shutil.move(tmp, dest)
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"    fail: {type(exc).__name__}: {str(exc)[:100]}", flush=True)
        if os.path.exists(tmp):
            os.remove(tmp)
        return False


for name, remote in VOICES.items():
    for suffix in (".onnx", ".onnx.json"):
        filename = f"zh_CN-{name}-medium{suffix}"
        dest = os.path.join(TARGET, filename)
        if os.path.exists(dest) and os.path.getsize(dest) > 1024:
            print(f"skip  {filename}")
            continue
        for base in BASES:
            print(f"fetch {filename} from {base.split('/')[2]}", flush=True)
            if download(f"{base}/{remote}{suffix}", dest):
                print(f"  -> {os.path.getsize(dest) / 1024 / 1024:.1f} MB", flush=True)
                break

print("\ninstalled voices:")
for entry in sorted(os.listdir(TARGET)):
    if entry.endswith(".onnx"):
        print(f"  {entry}  {os.path.getsize(os.path.join(TARGET, entry)) / 1024 / 1024:.1f} MB")
