"""Standalone local pipeline for the paper-reader GUI.

Same behaviour as the DSH plugin, without DSH:

    ingest    -> plugin/python/omnilector_bridge.py  (the plugin's own script)
    summarize -> map-reduce over the local Ollama endpoint (127.0.0.1 only)
    speak     -> text normalisation, then the local Piper binary

Everything here is standard library: no requests, no gradio, no cloud.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import wave
from dataclasses import dataclass, field
from pathlib import Path

# PyInstaller 会把数据解压到临时目录（sys._MEIPASS），此时 __file__ 不再指向项目根。
# 所有"找随包资源"的地方都必须走这里，而不是 Path(__file__).resolve().parent.parent。
def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_roots() -> list[Path]:
    """按优先级列出可能的资源根目录：_MEIPASS → exe 所在目录 → 源码目录。"""
    if _frozen():
        roots: list[Path] = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
        roots.append(Path(sys.executable).resolve().parent)
        return roots
    return [Path(__file__).resolve().parent.parent]


def resource_file(relative: str) -> Path:
    """定位打包进 exe 的数据文件（gui/styles.css、plugin/python/*.py 等）。"""
    relative_path = Path(relative)
    for root in resource_roots():
        candidate = root / relative_path
        if candidate.exists():
            return candidate
    return resource_roots()[0] / relative_path


ROOT = resource_roots()[0]
BRIDGE = resource_file("plugin/python/omnilector_bridge.py")

CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]"}

# 公式 OCR 乱码清洗：韩文（Hangul）与日文（假名）区间。
# 不含希腊字母 \u0370-\u03ff 和中文标点 \u3000-\u303f，α/β 和 。、，都会保留。
GARBAGE_RE = re.compile(
    "["
    "\u1100-\u11ff"  # Hangul Jamo
    "\u3040-\u309f"  # Hiragana
    "\u30a0-\u30ff"  # Katakana
    "\u3130-\u318f"  # Hangul Compatibility Jamo
    "\u31f0-\u31ff"  # Katakana Phonetic Extensions
    "\ua960-\ua97f"  # Hangul Jamo Extended-A
    "\uac00-\ud7af"  # Hangul Syllables
    "\ud7b0-\ud7ff"  # Hangul Jamo Extended-B
    "\uff66-\uff9d"  # Halfwidth Katakana
    "\uffa0-\uffdc"  # Halfwidth Hangul
    "]+"
)
MATH_PLACEHOLDER = "[数学公式]"


def scrub_math_garbage(text: str) -> str:
    """清掉公式误识别出的韩文/日文；连续 4 个以上替换成 [数学公式]。"""

    def replace(match: "re.Match[str]") -> str:
        return MATH_PLACEHOLDER if len(match.group(0)) > 3 else ""

    cleaned = GARBAGE_RE.sub(replace, text or "")
    return re.sub(r"(?:\[数学公式\]){2,}", MATH_PLACEHOLDER, cleaned)

# 冻结成 GUI 程序后没有控制台；子进程（python.exe / piper.exe / powershell）
# 是控制台程序，不显式关掉窗口就会在屏幕上闪黑框。
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _runnable_python(candidate: str, probe: str) -> bool:
    try:
        result = subprocess.run(
            [candidate, "-c", probe],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


_PYTHON_CACHE: str | None = None


def system_python() -> str:
    """打包后 sys.executable 是 exe 自己，不能拿它去跑 omnilector_bridge.py。

    依次尝试：PAPER_READER_PYTHON → `py -3` → PATH 里的 python，并优先选
    能 `import omnilector` 的那个（omnilector 装在系统 Python 里）。
    """
    global _PYTHON_CACHE
    if _PYTHON_CACHE:
        return _PYTHON_CACHE

    override = os.environ.get("PAPER_READER_PYTHON", "").strip()
    if override and Path(override).is_file():
        _PYTHON_CACHE = override
        return override

    if not _frozen():
        _PYTHON_CACHE = sys.executable
        return _PYTHON_CACHE

    candidates: list[str] = []
    launcher = shutil.which("py")
    if launcher:
        try:
            result = subprocess.run(
                [launcher, "-3", "-c", "import sys;print(sys.executable)"],
                capture_output=True,
                text=True,
                timeout=20,
                creationflags=NO_WINDOW,
            )
            if result.returncode == 0 and result.stdout.strip():
                candidates.append(result.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    for name in ("python", "python3", "python3.14", "python3.13", "python3.12"):
        found = shutil.which(name)
        if found:
            candidates.append(found)

    seen: set[str] = set()
    usable: list[str] = []
    for candidate in candidates:
        key = os.path.normcase(os.path.abspath(candidate))
        if key in seen or key == os.path.normcase(os.path.abspath(sys.executable)):
            continue
        seen.add(key)
        if not Path(candidate).is_file():
            continue
        usable.append(candidate)

    for candidate in usable:
        if _runnable_python(candidate, "import omnilector"):
            _PYTHON_CACHE = candidate
            return candidate
    for candidate in usable:
        if _runnable_python(candidate, "import sys"):
            _PYTHON_CACHE = candidate
            return candidate

    _PYTHON_CACHE = sys.executable
    return _PYTHON_CACHE

# ---------------------------------------------------------------- configuration


def _env(name: str, fallback: str) -> str:
    value = os.environ.get(name, "").strip()
    return value or fallback


@dataclass
class Config:
    python: str = field(default_factory=system_python)
    base_url: str = "http://127.0.0.1:11434/v1"
    model: str = "qwen2.5:7b"
    max_prompt_tokens: int = 2000
    temperature: float = 0.2
    llm_timeout: int = 180
    max_output_tokens: int = 500

    piper_exe: str = field(
        default_factory=lambda: _env(
            "PAPER_READER_PIPER_EXE", r"D:\piper_windows_amd64\piper\piper.exe"
        )
    )
    piper_voice: str = field(
        default_factory=lambda: _env(
            "PAPER_READER_PIPER_VOICE",
            r"D:\piper_windows_amd64\piper\zh_CN-huayan-medium.onnx",
        )
    )
    audio_dir: str = field(
        default_factory=lambda: _env("PAPER_READER_AUDIO_DIR", r"D:\paper-reader-audio")
    )
    # 从 PDF 提取的图表缓存目录；<docId> 子目录由 bridge 生成
    images_dir: str = field(
        default_factory=lambda: _env("PAPER_READER_IMAGES_DIR", r"D:\paper-reader-audio\images")
    )
    piper_timeout: int = 120
    length_scale: float = 1.02
    sentence_silence: float = 0.35
    noise_w: float = 0.8
    latin_policy: str = "skip"
    max_speech_chars: int = 900
    glossary: dict = field(default_factory=dict)

    # 朗读引擎：sapi（Windows 原生，英文更准）或 piper（中文更自然）
    tts_engine: str = field(default_factory=lambda: _env("PAPER_READER_TTS_ENGINE", "sapi"))
    sapi_voice: str = field(default_factory=lambda: _env("PAPER_READER_SAPI_VOICE", "huihui"))
    # 200 与 Piper 的节奏基本一致；170 会明显变慢
    sapi_rate: int = 200

    def check(self) -> None:
        assert_loopback(self.base_url)
        if not BRIDGE.is_file():
            raise RuntimeError(f"找不到 omnilector_bridge.py：{BRIDGE}")
        if self.tts_engine == "piper":
            if not Path(self.piper_exe).is_file():
                raise RuntimeError(f"找不到 piper.exe：{self.piper_exe}")
            if not Path(self.piper_voice).is_file():
                raise RuntimeError(f"找不到音色：{self.piper_voice}")


def assert_loopback(base_url: str) -> str:
    from urllib.parse import urlparse

    parsed = urlparse(base_url)
    if parsed.hostname not in LOOPBACK:
        raise RuntimeError(f"模型端点必须是回环地址，拒绝 {parsed.hostname}")
    return base_url.rstrip("/") + "/"


# ---------------------------------------------------------------- tokens


def estimate_tokens(text: str) -> int:
    """Conservative estimate calibrated on qwen2.5: CJK ≈ 1.1 token/char, Latin ≈ 4 chars/token."""
    if not text:
        return 0
    cjk = sum(1 for ch in text if CJK.match(ch))
    other = len(text) - cjk
    return int(cjk * 1.1 + other / 4.0 + 0.999)


def clip_to_tokens(text: str, budget: int) -> str:
    if budget <= 0:
        return ""
    if estimate_tokens(text) <= budget:
        return text
    chars = int(budget * 1.5)
    while chars > 0 and estimate_tokens(text[:chars]) > budget:
        chars = int(chars * 0.8)
    if chars <= 0:
        return ""
    return text[:chars] + "……（上下文过长已截断）"


# ---------------------------------------------------------------- ollama

_lock = threading.Lock()


class LlmError(RuntimeError):
    pass


def chat(cfg: Config, messages: list[dict], max_tokens: int | None = None) -> dict:
    endpoint = assert_loopback(cfg.base_url) + "chat/completions"
    payload = {
        "model": cfg.model,
        "messages": messages,
        "temperature": cfg.temperature,
        "max_tokens": max_tokens or cfg.max_output_tokens,
        "stream": False,
    }
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"content-type": "application/json"},
        method="POST",
    )
    started = time.time()
    with _lock:
        try:
            with urllib.request.urlopen(request, timeout=cfg.llm_timeout) as response:
                raw = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:400]
            raise LlmError(f"本地模型返回 {exc.code}：{body}") from exc
        except urllib.error.URLError as exc:
            raise LlmError(
                f"连不上本地模型端点 {endpoint}（Ollama 是否在运行？）: {exc.reason}"
            ) from exc
        except TimeoutError as exc:
            raise LlmError(f"本地模型 {cfg.llm_timeout}s 内没有响应") from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LlmError(f"本地模型返回的不是 JSON：{raw[:200]}") from exc
    content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
    if not isinstance(content, str) or not content.strip():
        raise LlmError("本地模型返回了空内容")
    return {
        "content": content.strip(),
        "usage": data.get("usage") or {},
        "elapsed": time.time() - started,
    }


# ---------------------------------------------------------------- ingest

# 解析总超时；超时 subprocess.run 会自动 kill 子进程
INGEST_TIMEOUT = 90

# 正文/段落上限：几十万字直接喂模型会爆显存，超过就截断
MAX_TEXT_CHARS = 50_000


def ingest(
    path: str,
    cfg: Config,
    languages: str = "zh",
    max_pages: int = 80,
    extract_images: bool = True,
    fast_text: bool = False,
) -> dict:
    target = Path(path)
    if not target.is_file():
        raise RuntimeError(f"找不到文件：{target}")

    request = json.dumps(
        {
            "path": str(target),
            "languages": languages,
            "layout": not fast_text,      # 极速模式不跑版面分析
            "maxPages": max_pages,
            "imagesDir": cfg.images_dir,
            "extractImages": bool(extract_images) and not fast_text,
            "fastText": bool(fast_text),
        },
        ensure_ascii=False,
    )
    started = time.time()
    try:
        # subprocess.run 在超时时会自己 kill 子进程，再抛 TimeoutExpired
        result = subprocess.run(
            [cfg.python, "-X", "utf8", str(BRIDGE)],
            input=request,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=INGEST_TIMEOUT,
            creationflags=NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"解析超时（{INGEST_TIMEOUT} 秒），已终止解析进程。"
            "复杂图表很吃算力：可以取消勾选「提取论文图表」后重试。"
        ) from exc
    stdout = (result.stdout or "").strip()
    if not stdout:
        raise RuntimeError(f"解析失败（退出码 {result.returncode}）：{(result.stderr or '')[-600:]}")
    data = json.loads(stdout)
    if not data.get("ok"):
        error = data.get("error") or {}
        raise RuntimeError(f"{error.get('code', 'INGEST_FAILED')}: {error.get('message', '')}")

    # 防御性清洗：即便 bridge 是旧版（没做清洗），这里也会把公式乱码挡掉。
    # 注意只替换内容，不删除段落，保证 key_sentences 里的 para_index 仍然对得上。
    if isinstance(data.get("title"), str):
        data["title"] = scrub_math_garbage(data["title"]).strip()
    if isinstance(data.get("markdown"), str):
        data["markdown"] = scrub_math_garbage(data["markdown"])
        meta = data.get("meta")
        if isinstance(meta, dict):
            meta["chars"] = len(data["markdown"])
    paragraphs = data.get("paragraphs")
    if isinstance(paragraphs, list):
        data["paragraphs"] = [
            scrub_math_garbage(item) if isinstance(item, str) else item for item in paragraphs
        ]

    # 图表：只保留真实存在的文件，路径统一成绝对路径（Gradio 需要）
    raw_images = data.get("images")
    images: list[str] = []
    if isinstance(raw_images, list):
        for item in raw_images:
            if not isinstance(item, str) or not item:
                continue
            candidate = Path(item)
            if candidate.is_file():
                images.append(str(candidate.resolve()))
    data["images"] = images

    # 防显存爆炸：正文超过 5 万字直接截断（段落同步截断，保证 para_index 仍然有效）
    truncated = False
    markdown = data.get("markdown")
    if isinstance(markdown, str) and len(markdown) > MAX_TEXT_CHARS:
        data["markdown"] = markdown[:MAX_TEXT_CHARS]
        truncated = True

    paragraphs = data.get("paragraphs")
    if isinstance(paragraphs, list):
        kept: list[str] = []
        total = 0
        for item in paragraphs:
            if not isinstance(item, str):
                continue
            if kept and total + len(item) > MAX_TEXT_CHARS:
                truncated = True
                break
            kept.append(item)
            total += len(item)
        data["paragraphs"] = kept

    data["truncated"] = truncated
    meta = data.get("meta")
    if isinstance(meta, dict):
        meta["truncated"] = truncated
        if isinstance(data.get("markdown"), str):
            meta["chars"] = len(data["markdown"])

    data["elapsed"] = time.time() - started
    return data


# ---------------------------------------------------------------- summarize

CHUNK_BUDGET = 1200
MAX_CHUNKS = 16
CANDIDATE_CHARS = 160

MAP_SYSTEM = (
    "你是论文速读助手。阅读给定的论文段落，只输出 JSON，不要任何解释。"
    '格式：{"points":["要点1","要点2"],"keyParaIndex":段号}'
    " points 为 2–3 条中文要点，每条不超过 40 字；keyParaIndex 是这些段落中最关键那句话前面的段号（方括号里的数字）。"
    "只使用段落里出现的信息，不要编造。"
)

MERGE_SYSTEM = (
    "你是论文导读作者。根据给定的「分段要点」和「候选关键句」写一份中文导览："
    "先写一段 300–500 字的连续摘要，按「研究问题 → 方法 → 主要结果 → 意义与局限」组织，"
    "语言平实，不要分点、不要加标题、不要出现“摘要”二字，只使用给定信息，不要编造。"
    "然后另起一行写：关键句编号：1,3,5（从候选中挑 3–5 个最能代表全文的编号，用逗号分隔）。"
    "只输出这两部分，不要输出其它内容。"
)

OUTLINE_SYSTEM = (
    "你是论文结构分析助手。根据给定的分段要点，输出这篇论文的 Markdown 层级大纲。"
    "格式示例：\n"
    "1. 研究背景\n"
    "   1.1 现有方法的不足\n"
    "2. 核心方法\n"
    "   2.1 模型结构\n"
    "要求：只输出大纲本身，不要任何解释或标题；一级 4–6 项，每项最多 3 个二级；"
    "总行数不超过 20 行；只使用给定信息，不要编造。"
)


def _normalise_heading(text: str) -> str:
    return re.sub(r"^#{1,6}\s*", "", text).strip()


def select_reading_range(paragraphs: list[str]) -> tuple[int, int]:
    start = 0
    for index, text in enumerate(paragraphs):
        head = _normalise_heading(text)
        if re.match(r"^(abstract|摘要)\b", head, re.I) or re.match(r"^1(\.|\s)+introduction\b", head, re.I) or re.match(r"^引言|^一、引言", head):
            start = index
            break
    end = len(paragraphs)
    for index in range(start, len(paragraphs)):
        head = _normalise_heading(paragraphs[index])
        if re.match(r"^(references|bibliography|参考文献)\b", head, re.I) or re.match(r"^acknowledg", head, re.I):
            end = index
            break
    if end - start < 3:
        return 0, len(paragraphs)
    return start, end


def build_chunks(paragraphs: list[str], start: int, end: int) -> list[list[tuple[int, str]]]:
    chunks: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    tokens = 0
    for index in range(start, end):
        text = paragraphs[index]
        if not text or not text.strip():
            continue
        cost = estimate_tokens(text) + 8
        if current and tokens + cost > CHUNK_BUDGET:
            chunks.append(current)
            current = []
            tokens = 0
        current.append((index, text))
        tokens += cost
        if len(chunks) >= MAX_CHUNKS:
            break
    if current and len(chunks) < MAX_CHUNKS:
        chunks.append(current)
    return chunks[:MAX_CHUNKS]


def _parse_json_loose(text: str) -> dict | None:
    blocks = [text] + [part for part in text.split("```") if "{" in part]
    for block in blocks:
        start = block.find("{")
        end = block.rfind("}")
        if start < 0 or end <= start:
            continue
        try:
            return json.loads(block[start : end + 1])
        except json.JSONDecodeError:
            continue
    return None


def _parse_merge_reply(text: str) -> tuple[str, list[int]]:
    match = re.search(r"关键句(?:编号)?\s*[:：]\s*([0-9,，、\s]+)", text)
    ids: list[int] = []
    if match:
        for piece in re.split(r"[,，、\s]+", match.group(1)):
            if piece.isdigit():
                ids.append(int(piece))
        body = text[: match.start()]
    else:
        body = text
    body = re.sub(r"```[a-z]*\s*", "", body)
    lines = [
        line
        for line in body.splitlines()
        if not re.match(r"^\s*(?:【|#{1,6}\s|摘要[:：]?\s*$|导览摘要)", line)
    ]
    body = re.sub(r"^\s*摘要[:：]\s*", "", " ".join(lines)).strip()
    return body, ids


def _fit_summary(text: str) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= 520:
        return clean
    cut = clean[:500]
    stop = max(cut.rfind("。"), cut.rfind("；"), cut.rfind(". "))
    return (cut[: stop + 1] if stop > 200 else cut) + "……"


def _first_sentence(text: str) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= CANDIDATE_CHARS:
        return clean
    match = re.match(r"^.{30,240}?[.!?。！？](?=\s|$)", clean)
    if match:
        return match.group(0)
    return clean[:CANDIDATE_CHARS] + "……"


def _outline_from_notes(notes: list[str], cfg: Config) -> str:
    """One extra call: turn the per-chunk notes into a numbered Markdown outline."""
    material = "\n".join(f"- {note}" for note in notes)
    budget = max(300, cfg.max_prompt_tokens - estimate_tokens(OUTLINE_SYSTEM) - 30)
    reply = chat(
        cfg,
        [
            {"role": "system", "content": OUTLINE_SYSTEM},
            {"role": "user", "content": "分段要点：\n" + clip_to_tokens(material, budget)},
        ],
        max_tokens=450,
    )
    text = re.sub(r"```[a-z]*\s*|\s*```", "", reply["content"]).strip()
    kept = [
        line.rstrip()
        for line in text.splitlines()
        if re.match(r"^\s*\d+(?:\.\d+)*[.、)]?\s+\S", line)
    ][:20]
    if kept:
        return "\n".join(kept)
    # 模型没按格式输出时，用要点兜底
    return "\n".join(
        f"{index}. {note.split('：', 1)[-1][:40]}" for index, note in enumerate(notes[:6], start=1)
    )


def summarize(
    paragraphs: list[str],
    cfg: Config,
    on_progress=None,
) -> dict:
    if not paragraphs:
        raise RuntimeError("没有可读的正文段落")

    started = time.time()
    start, end = select_reading_range(paragraphs)
    chunks = build_chunks(paragraphs, start, end)
    if not chunks:
        raise RuntimeError("文档里没有可读的正文段落，无法生成导览摘要")

    prompt_max = 0
    notes: list[str] = []
    candidates: list[dict] = []

    for number, chunk in enumerate(chunks, start=1):
        if on_progress:
            on_progress(f"分段 {number}/{len(chunks)}：模型阅读中…")
        body = "\n".join(f"[{index}] {text}" for index, text in chunk)
        user = f"段落（每行以 [段号] 开头）：\n{clip_to_tokens(body, CHUNK_BUDGET)}"
        prompt_max = max(prompt_max, estimate_tokens(MAP_SYSTEM) + estimate_tokens(user) + 8)

        reply = chat(
            cfg,
            [
                {"role": "system", "content": MAP_SYSTEM},
                {"role": "user", "content": user},
            ],
            max_tokens=220,
        )
        parsed = _parse_json_loose(reply["content"]) or {}
        points = [str(p).strip() for p in parsed.get("points", []) if str(p).strip()][:3]
        if not points:
            points = [chunk[0][1][:120]]
        wanted = parsed.get("keyParaIndex")
        hit = next((item for item in chunk if item[0] == wanted), chunk[0])
        candidates.append(
            {"id": len(candidates) + 1, "para_index": hit[0], "sentence": _first_sentence(hit[1])}
        )
        notes.append(f"第 {chunk[0][0]}–{chunk[-1][0]} 段：{'；'.join(points)}")

    if on_progress:
        on_progress("合并要点，撰写导览…")

    merge_user = "\n".join(
        ["分段要点：", *[f"- {note}" for note in notes], "", "候选关键句："]
        + [f"[{c['id']}]（段 {c['para_index']}）{c['sentence']}" for c in candidates]
    )
    merged = chat(
        cfg,
        [
            {"role": "system", "content": MERGE_SYSTEM},
            {"role": "user", "content": clip_to_tokens(merge_user, 1500)},
        ],
        max_tokens=700,
    )
    prompt_max = max(prompt_max, estimate_tokens(MERGE_SYSTEM) + estimate_tokens(clip_to_tokens(merge_user, 1500)) + 8)

    body, wanted_ids = _parse_merge_reply(merged["content"])
    summary = _fit_summary(body)
    if len(summary) < 100:
        summary = _fit_summary("；".join(note.split("：", 1)[-1] for note in notes))

    picked: list[dict] = []
    for wanted_id in wanted_ids:
        candidate = next((c for c in candidates if c["id"] == wanted_id), None)
        if candidate and candidate not in picked:
            picked.append(candidate)
        if len(picked) >= 5:
            break
    for candidate in candidates:
        if len(picked) >= 3:
            break
        if candidate not in picked:
            picked.append(candidate)
    if len(picked) < 3:
        span = max(1, (end - start) // 4)
        for step in (1, 2, 3):
            if len(picked) >= 3:
                break
            index = min(end - 1, start + step * span)
            text = paragraphs[index] if index < len(paragraphs) else ""
            # Headings and fragments make poor "key sentences"
            if not text or len(text) < 40 or text.lstrip().startswith("#"):
                continue
            if any(c["para_index"] == index for c in picked):
                continue
            picked.append(
                {"id": -len(picked), "para_index": index, "sentence": _first_sentence(text)}
            )

    outline = ""
    try:
        if on_progress:
            on_progress("生成结构大纲…")
        outline = _outline_from_notes(notes, cfg)
        prompt_max = max(
            prompt_max,
            estimate_tokens(OUTLINE_SYSTEM)
            + estimate_tokens(clip_to_tokens("\n".join(notes), max(300, cfg.max_prompt_tokens - 200)))
            + 8,
        )
    except Exception:  # noqa: BLE001
        outline = ""

    return {
        "summary": summary,
        "outline": outline,
        "key_sentences": [
            {"text": c["sentence"], "para_index": c["para_index"]} for c in picked[:5]
        ],
        "chunks": len(chunks),
        "prompt_max_tokens": prompt_max,
        "elapsed": time.time() - started,
    }


# ---------------------------------------------------------------- speech text

DEFAULT_GLOSSARY = {
    "transformer": "变换器",
    "self-attention": "自注意力",
    "multi-head": "多头",
    "attention": "注意力",
    "bleu": "布鲁",
    "rnn": "循环神经网络",
    "lstm": "长短期记忆网络",
    "cnn": "卷积神经网络",
    "gpu": "显卡",
    "cpu": "处理器",
    "api": "接口",
    "dropout": "随机失活",
    "softmax": "归一化指数",
    "embedding": "词嵌入",
    "embeddings": "词嵌入",
    "token": "词元",
    "tokens": "词元",
    "beam search": "束搜索",
    "label smoothing": "标签平滑",
    "fine-tuning": "微调",
    "baseline": "基线",
    "encoder": "编码器",
    "decoder": "解码器",
    "sota": "最先进水平",
    "adam": "亚当优化器",
    "o(n)": "时间复杂度 n",
    "qwen": "通义千问",
}

GREEK = {
    "α": "阿尔法", "β": "贝塔", "γ": "伽马", "δ": "德尔塔", "ε": "艾普西龙",
    "λ": "拉姆达", "θ": "西塔", "σ": "西格玛", "μ": "缪", "π": "派", "Δ": "德尔塔",
}


def _strip_markup(text: str) -> str:
    text = re.sub(r"```[\s\S]*?```", " ", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\|.*\|", " ", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"^[ \t]*#{1,6}[ \t]*", "", text, flags=re.M)
    text = re.sub(r"^[ \t]*[-*+][ \t]+", "", text, flags=re.M)
    text = re.sub(r"^[ \t]*\d+[.)][ \t]+", "", text, flags=re.M)
    text = re.sub(r"[*_~]{1,3}", "", text)
    return re.sub(r"[ \t]+", " ", text)


def _math_to_words(text: str) -> str:
    replacements = [
        (r"O\(\s*n\s*log\s*n\s*\)", "线性对数复杂度"),
        (r"O\(\s*n\s*\^\s*2\s*\)", "平方复杂度"),
        (r"O\(\s*n\s*²\s*\)", "平方复杂度"),
        (r"O\(\s*n\s*\)", "线性复杂度"),
        (r"O\(\s*1\s*\)", "常数复杂度"),
        (r"O\(([^()]{1,16})\)", r"复杂度 \1"),
        (r"\^2", "平方"),
        (r"\^3", "立方"),
    ]
    for pattern, replacement in replacements:
        text = re.sub(pattern, replacement, text, flags=re.I)
    # Avoid "复杂度 平方复杂度" when the prose already said 复杂度
    text = re.sub(r"复杂度\s*(平方复杂度|线性复杂度|常数复杂度|线性对数复杂度)", r"\1", text)
    return text


def _units_to_words(text: str) -> str:
    replacements = [
        (r"(\d+(?:\.\d+)?)\s*B\b", r"\1十亿"),
        (r"(\d+(?:\.\d+)?)\s*GB\b", r"\1吉字节"),
        (r"(\d+(?:\.\d+)?)\s*MB\b", r"\1兆字节"),
        (r"(\d+(?:\.\d+)?)\s*KB\b", r"\1千字节"),
        (r"(\d+(?:\.\d+)?)\s*ms\b", r"\1毫秒"),
        (r"(\d+(?:\.\d+)?)\s*s\b(?![\w])", r"\1秒"),
        (r"(\d+(?:\.\d+)?)\s*%", r"百分之\1"),
    ]
    for pattern, replacement in replacements:
        text = re.sub(pattern, replacement, text, flags=re.I)
    return text


def _apply_glossary(text: str, glossary: dict) -> str:
    for key in sorted(glossary, key=len, reverse=True):
        value = glossary[key]
        if re.fullmatch(r"[a-z0-9 ().-]+", key, flags=re.I):
            text = re.sub(rf"\b{re.escape(key)}\b", value, text, flags=re.I)
        else:
            text = text.replace(key, value)
    return text


def prepare_speech(raw: str, cfg: Config, keep_latin: bool = False) -> str:
    glossary = {**DEFAULT_GLOSSARY, **(cfg.glossary or {})}
    text = _strip_markup(str(raw or ""))
    text = _math_to_words(text)
    text = _units_to_words(text)
    for symbol, name in GREEK.items():
        text = text.replace(symbol, name)
    text = _apply_glossary(text, glossary)

    # SAPI 念英文没有问题；Piper 的 zh 音色会把拉丁字母念成怪音
    if not keep_latin and cfg.latin_policy == "skip":
        text = re.sub(r"[A-Za-z][A-Za-z0-9'’.-]*", " ", text)

    text = re.sub(r"[（）()]", " ", text)
    text = re.sub(r"[【】\[\]{}<>]", " ", text)
    text = re.sub(r"[、，,]+[ ]*", "，", text)
    text = re.sub(r"[。；;]+[ ]*", "。", text)
    text = re.sub(r"\s*([，。！？])\s*", r"\1", text)
    text = re.sub(r"\.\s+", "。", text)
    text = re.sub(r"([。！？])(?=[^。！？])", r"\1\n", text)
    text = re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])", "", text)
    text = re.sub(r"(?<=\d)[ \t]+(?=[\u3400-\u9fff])", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text).strip()

    if len(text) > cfg.max_speech_chars:
        cut = text[: cfg.max_speech_chars]
        stop = max(cut.rfind("。"), cut.rfind("\n"))
        text = cut[: stop + 1] if stop > cfg.max_speech_chars * 0.5 else cut

    sentences = [line.strip() for line in text.split("\n") if line.strip()]
    merged: list[str] = []
    for line in sentences:
        if merged and (len(line) < 6 or len(merged[-1]) < 6):
            merged[-1] = merged[-1] + line
        else:
            merged.append(line)
    return "\n".join(merged)


# ---------------------------------------------------------------- speech


def _new_audio_path(cfg: Config, tag: str) -> Path:
    out_dir = Path(cfg.audio_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return out_dir / f"paper-reader-{tag}-{stamp}.wav"


def synthesize_piper(text: str, cfg: Config, tag: str = "gui") -> dict:
    out_path = _new_audio_path(cfg, tag)

    command = [cfg.piper_exe, "-m", cfg.piper_voice, "-f", str(out_path)]
    command += ["--length_scale", str(cfg.length_scale)]
    command += ["--sentence_silence", str(cfg.sentence_silence)]
    command += ["--noise_w", str(cfg.noise_w)]

    result = subprocess.run(
        command,
        input=text.encode("utf-8"),
        capture_output=True,
        timeout=cfg.piper_timeout,
        creationflags=NO_WINDOW,
    )
    if result.returncode != 0 or not out_path.is_file() or out_path.stat().st_size < 1000:
        stderr = (result.stderr or b"").decode("utf-8", "replace")[-400:]
        raise RuntimeError(f"Piper 合成失败（退出码 {result.returncode}）：{stderr}")
    return {
        "path": str(out_path),
        "bytes": out_path.stat().st_size,
        "engine": "piper",
        "voice": Path(cfg.piper_voice).stem,
    }


def synthesize_sapi(text: str, cfg: Config, tag: str = "gui", voice_key: str | None = None) -> dict:
    from sapi_tts import synthesize as sapi_synthesize

    out_path = _new_audio_path(cfg, f"sapi-{tag}")
    info = sapi_synthesize(
        text,
        str(out_path),
        voice_key=voice_key or cfg.sapi_voice,
        rate=cfg.sapi_rate,
    )
    return {
        "path": info["path"],
        "bytes": info["bytes"],
        "engine": "sapi",
        "voice": info.get("voice", ""),
    }


def synthesize(text: str, cfg: Config, tag: str = "gui", engine: str | None = None, voice: str | None = None) -> dict:
    """Dispatch to the requested engine; SAPI is the default."""
    chosen = (engine or cfg.tts_engine or "sapi").lower()
    if chosen == "piper":
        return synthesize_piper(text, cfg, tag)
    return synthesize_sapi(text, cfg, tag, voice_key=voice)


def wav_seconds(path: str) -> float:
    try:
        with wave.open(path, "rb") as handle:
            return handle.getnframes() / handle.getframerate()
    except Exception:  # noqa: BLE001
        return 0.0


def run_pipeline(
    path: str,
    cfg: Config,
    on_progress=None,
    tts_choice: str | None = None,
    extract_images: bool = True,
    fast_text: bool = False,
) -> dict:
    """Ingest → summarize → speak. Returns everything the UI needs.

    tts_choice: "sapi:<voice-key>" or "piper:<voice>" (None = config default).
    """
    report = on_progress or (lambda _message: None)

    engine = cfg.tts_engine
    voice = cfg.sapi_voice
    if tts_choice:
        head, _, tail = tts_choice.partition(":")
        if head in ("sapi", "piper"):
            engine = head
            if tail:
                voice = tail

    report("解析文档（本机 OCR / 版面分析）…")
    document = ingest(
        path,
        cfg,
        extract_images=extract_images,
        fast_text=fast_text,
    )
    report(
        f"解析完成：{document['meta'].get('pages', '?')} 页 · "
        f"{document['meta'].get('chars', 0)} 字 · {len(document['paragraphs'])} 段"
    )

    result = summarize(document["paragraphs"], cfg, on_progress=report)
    report(f"摘要完成：{len(result['summary'])} 字，{result['chunks']} 个分段")

    report(f"合成语音（{engine}）…")
    speech_text = prepare_speech(result["summary"], cfg, keep_latin=(engine == "sapi"))
    audio = synthesize(speech_text, cfg, engine=engine, voice=voice)
    report(f"语音完成：{wav_seconds(audio['path']):.1f} 秒")

    return {
        "title": document.get("title") or Path(path).stem,
        "markdown": document.get("markdown", ""),
        "paragraphs": document.get("paragraphs", []),
        "images": document.get("images", []),
        "truncated": document.get("truncated", False),
        "stats": document.get("meta", {}),
        "paragraph_count": len(document["paragraphs"]),
        "summary": result["summary"],
        "outline": result.get("outline", ""),
        "key_sentences": result["key_sentences"],
        "chunks": result["chunks"],
        "prompt_max_tokens": result["prompt_max_tokens"],
        "speech_text": speech_text,
        "audio_path": audio["path"],
        "audio_bytes": audio["bytes"],
        "audio_engine": audio.get("engine", engine),
        "audio_voice": audio.get("voice", voice),
        "elapsed": document["elapsed"] + result["elapsed"],
    }
