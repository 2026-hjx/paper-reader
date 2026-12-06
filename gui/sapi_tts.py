"""Windows SAPI speech synthesis (pyttsx3 first, System.Speech as a fallback).

Offline by definition: SAPI5 voices ship with Windows; nothing leaves the machine.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

try:
    import pyttsx3
except Exception:  # noqa: BLE001
    pyttsx3 = None

_LOCK = threading.Lock()

# 打包成 --noconsole 程序后，powershell 是控制台程序；不加这个标志会闪一下黑框
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

# 本机实测只有这两个 SAPI5 语音；OneCore 的 Kangkang/Yaoyao 需要 WinRT，未接入
FALLBACK_VOICES = [
    {
        "id": "huihui",
        "name": "Microsoft Huihui Desktop - Chinese (Simplified)",
        "lang": "zh-CN",
        "gender": "Female",
    },
    {
        "id": "zira",
        "name": "Microsoft Zira Desktop - English (United States)",
        "lang": "en-US",
        "gender": "Female",
    },
]


def _match_key(voice: dict) -> str:
    """Short stable key for the UI: 'huihui', 'zira', ..."""
    name = voice.get("name", "").lower()
    for key in ("huihui", "zira", "kangkang", "yaoyao"):
        if key in name:
            return key
    return name.split(" ")[-1][:12] or "voice"


def list_voices() -> list[dict]:
    """Installed SAPI5 voices as [{id, key, name, lang, gender}]."""
    if pyttsx3 is None:
        return [dict(voice, key=_match_key(voice)) for voice in FALLBACK_VOICES]
    try:
        with _LOCK:
            engine = pyttsx3.init()
            voices = engine.getProperty("voices") or []
            engine.stop()
    except Exception:  # noqa: BLE001
        return [dict(voice, key=_match_key(voice)) for voice in FALLBACK_VOICES]

    result = []
    for voice in voices:
        languages = getattr(voice, "languages", None) or []
        lang = languages[0] if languages else ""
        if isinstance(lang, bytes):
            lang = lang.decode("utf-8", "replace")
        item = {
            "id": voice.id,
            "name": voice.name,
            "lang": lang,
            "gender": getattr(voice, "gender", ""),
        }
        item["key"] = _match_key(item)
        result.append(item)
    return result


def pick_voice(key: str | None) -> dict | None:
    voices = list_voices()
    if not voices:
        return None
    wanted = (key or "").strip().lower()
    if wanted:
        for voice in voices:
            if wanted in voice["name"].lower() or wanted == voice["key"]:
                return voice
    # 默认挑中文，其次第一个
    for voice in voices:
        if voice["lang"].lower().startswith("zh"):
            return voice
    return voices[0]


def wav_seconds(path: str) -> float:
    try:
        with wave.open(path, "rb") as handle:
            return handle.getnframes() / handle.getframerate()
    except Exception:  # noqa: BLE001
        return 0.0


def _via_pyttsx3(text: str, out_path: str, voice: dict | None, rate: int) -> None:
    if pyttsx3 is None:
        raise RuntimeError("pyttsx3 未安装")
    with _LOCK:
        engine = pyttsx3.init()
        try:
            if voice:
                engine.setProperty("voice", voice["id"])
            engine.setProperty("rate", rate)
            engine.save_to_file(text, out_path)
            engine.runAndWait()
        finally:
            try:
                engine.stop()
            except Exception:  # noqa: BLE001
                pass


def _via_powershell(text: str, out_path: str, voice_name: str, rate: int) -> None:
    """Fallback path: System.Speech through a throwaway PowerShell script."""
    script = """
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$name = '{0}'
if ($name) {{
  $match = $synth.GetInstalledVoices() | Where-Object {{ $_.VoiceInfo.Name -like "*$name*" }} | Select-Object -First 1
  if ($match) {{ $synth.SelectVoice($match.VoiceInfo.Name) }}
}}
$synth.Rate = {1}
$synth.SetOutputToWaveFile('{2}')
$synth.Speak([IO.File]::ReadAllText('{3}', [Text.Encoding]::UTF8))
$synth.Dispose()
""".format(
        voice_name.replace("'", ""),
        int(rate),
        out_path.replace("'", "''"),
        "{TEXTFILE}",
    )

    with tempfile.TemporaryDirectory() as tmp:
        text_path = os.path.join(tmp, "text.txt")
        Path(text_path).write_text(text, encoding="utf-8")
        script_path = os.path.join(tmp, "speak.ps1")
        Path(script_path).write_text(script.replace("{TEXTFILE}", text_path), encoding="utf-8-sig")
        result = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script_path],
            capture_output=True,
            timeout=180,
            creationflags=NO_WINDOW,
        )
        if result.returncode != 0:
            raise RuntimeError(
                "System.Speech 失败：" + (result.stderr or b"").decode("utf-8", "replace")[-300:]
            )


def synthesize(
    text: str,
    out_path: str,
    voice_key: str | None = None,
    rate: int = 170,
) -> dict:
    """Write `text` to `out_path` as a wav using a Windows SAPI voice."""
    text = (text or "").strip()
    if not text:
        raise RuntimeError("没有可朗读的文本")

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    if Path(out_path).exists():
        Path(out_path).unlink()

    voice = pick_voice(voice_key)
    started = time.time()
    errors: list[str] = []

    try:
        _via_pyttsx3(text, out_path, voice, rate)
    except Exception as error:  # noqa: BLE001
        errors.append(f"pyttsx3: {error}")
        try:
            _via_powershell(text, out_path, voice["name"] if voice else "", rate)
        except Exception as fallback_error:  # noqa: BLE001
            errors.append(f"system.speech: {fallback_error}")
            raise RuntimeError("SAPI 合成失败：\n" + "\n".join(errors)) from fallback_error

    path = Path(out_path)
    if not path.is_file() or path.stat().st_size < 1000:
        raise RuntimeError("SAPI 没有生成有效的 wav：" + "；".join(errors))

    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "seconds": wav_seconds(str(path)),
        "voice": voice["name"] if voice else "default",
        "engine": "sapi",
        "elapsed": time.time() - started,
    }


if __name__ == "__main__":  # quick manual check
    print("voices:")
    for item in list_voices():
        print(" ", item)
    out = Path(os.environ.get("TEMP", ".")) / "sapi_selftest.wav"
    info = synthesize("这是一次 SAPI 自检。The model is offline.", str(out))
    print(info)
    sys.exit(0)
