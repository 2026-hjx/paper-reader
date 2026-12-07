"""paper-reader 本地 WebUI（Gradio）。

完全本地：解析用本机 omnilector，摘要/问答/划词走 127.0.0.1:11434，朗读用本机 SAPI 或 Piper。
不依赖 DSH，不联网（Gradio 遥测已关闭，服务只绑定回环地址）。

    python gui\app.py
    python gui\app.py --port 7861
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

# 必须在 import gradio 之前关闭遥测与分享相关的网络行为
os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

# Windows 控制台默认 GBK，中文日志会花屏；强制 UTF-8
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

import gradio as gr  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))

import assist  # noqa: E402
import export as note_export  # noqa: E402
import qa as paper_qa  # noqa: E402
import sapi_tts  # noqa: E402
import search as paper_search  # noqa: E402
from pipeline import Config, resource_file, run_pipeline, wav_seconds  # noqa: E402

ALLOWED_SUFFIXES = [".pdf", ".docx", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"]

HERO_HTML = """
<div class="pr-hero">
  <div class="pr-hero-badge">Local · Offline</div>
  <h1>paper-reader</h1>
  <p>上传一篇论文，得到中文导览摘要、结构大纲、关键句与朗读；支持全文检索、基于原文的问答、划词翻译和笔记导出。</p>
  <div class="pr-hero-meta">qwen2.5:7b · 127.0.0.1:11434 · SAPI / Piper · 全部在本机完成</div>
</div>
"""

# 日夜切换：Gradio 自己就是用 body.dark 表示暗色
THEME_TOGGLE_JS = """
() => {
  const dark = document.body.classList.toggle('dark');
  try { localStorage.setItem('theme', dark ? 'dark' : 'light'); } catch (e) {}
  return null;
}
"""

# 刷新后保持上次的选择（在首屏渲染前把 class 补上，避免闪白）
THEME_HEAD = """
<script>
(function () {
  function apply() {
    try {
      if (localStorage.getItem('theme') === 'dark') {
        document.body.classList.add('dark');
      }
    } catch (e) {}
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', apply);
  } else {
    apply();
  }
  setTimeout(apply, 400);
})();
</script>
"""

# 输出组件的顺序；handler 的返回值必须与它同长同序
# 顺序：状态、Markdown、摘要、大纲、画廊、空图提示、关键句、音频、统计、音频信息、state、检索、问答、历史
EMPTY_GALLERY = gr.update(value=[], visible=False)
EMPTY_HINT = gr.update(value="", visible=False)
EMPTY = ("", "", "", "", EMPTY_GALLERY, EMPTY_HINT, "", None, "", "", None, "", "", None)

# ---------------------------------------------------------------- safety

MAX_UPLOAD_BYTES = 50 * 1024 * 1024      # 单文件 50 MB
CLEANUP_MAX_AGE_SECONDS = 24 * 60 * 60   # 只清一天前的缓存
EXIT_DELAY_SECONDS = 2.5                 # 先让前端收到“已关闭”，再杀进程
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def _safe_host(host: str) -> str:
    """永远只绑回环地址，防止同一 Wi-Fi 下别人访问本地 AI。"""
    if host in LOOPBACK_HOSTS:
        return host
    print(f"[warn] 拒绝绑定 {host}，已强制改为 127.0.0.1")
    return "127.0.0.1"


def _purge_older_than(root: Path, max_age_seconds: int) -> int:
    """删除 root 下超过 max_age_seconds 的条目（不跟随符号链接）。"""
    if not root.is_dir():
        return 0
    resolved = root.resolve()
    if len(resolved.parts) <= 2:  # 防呆：绝不清理盘符根 / 用户根
        return 0
    cutoff = time.time() - max_age_seconds
    try:
        entries = list(resolved.iterdir())
    except OSError:
        return 0
    removed = 0
    for entry in entries:
        try:
            if entry.is_symlink():
                continue
            if entry.stat().st_mtime >= cutoff:
                continue
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)
            removed += 1
        except OSError:
            continue
    return removed


def cleanup_stale_cache(cfg: Config) -> int:
    """启动时清理 Gradio 上传缓存和图表缓存，防止磁盘被撑爆。"""
    roots = [
        Path(os.environ.get("GRADIO_TEMP_DIR") or (Path(tempfile.gettempdir()) / "gradio")),
        Path(cfg.images_dir),
    ]
    removed = 0
    for root in roots:
        count = _purge_older_than(root, CLEANUP_MAX_AGE_SECONDS)
        if count:
            _log(f"cleanup: removed {count} stale entries from {root}")
        removed += count
    return removed

# 划词菜单：在 <head> 里注入，等组件出现后绑定。
# 注意：<textarea> 里的选中内容 window.getSelection() 拿不到，必须用 selectionStart/End。

_CSS_CACHE: str | None = None


def _style_candidates() -> list[Path]:
    """按优先级列出 styles.css 可能的位置。

    打包后 launcher 会设置 PAPER_READER_GUI_DIR / PAPER_READER_RESOURCE_DIR，
    这样即使 __file__ 指向 _MEIPASS 里的临时路径也不会找错。
    """
    candidates: list[Path] = []
    gui_env = os.environ.get("PAPER_READER_GUI_DIR", "").strip()
    if gui_env:
        candidates.append(Path(gui_env) / "styles.css")
    resource_env = os.environ.get("PAPER_READER_RESOURCE_DIR", "").strip()
    if resource_env:
        candidates.append(Path(resource_env) / "gui" / "styles.css")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "gui" / "styles.css")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "gui" / "styles.css")
        candidates.append(exe_dir / "_internal" / "gui" / "styles.css")
    candidates.append(Path(__file__).resolve().parent / "styles.css")
    candidates.append(resource_file("gui/styles.css"))
    return candidates


def _style_css() -> str:
    """读取主题 CSS；找不到时把查找过的路径全部写进日志，避免再次静默丢样式。"""
    global _CSS_CACHE
    if _CSS_CACHE is not None:
        return _CSS_CACHE

    tried: list[Path] = []
    for candidate in _style_candidates():
        if candidate in tried:
            continue
        tried.append(candidate)
        try:
            css = candidate.read_text(encoding="utf-8")
        except OSError:
            continue
        if css.strip():
            _log(f"styles.css: {candidate} ({len(css)} chars)")
            _CSS_CACHE = css
            return css

    _log("[warn] 找不到 styles.css，界面会退化成 Gradio 默认主题；已查找：")
    for candidate in tried:
        _log(f"  - {candidate}")
    _CSS_CACHE = ""
    return ""

# 图标：打包时由 build.bat 的 --add-data 放到 exe 根目录；开发态回退到原文件。
ICON_CANDIDATES = [
    "app.ico",
    r"D:\jmduw-bsfjy\p3r68-cdx67\jmduw-bsfjy-001.ico",
]


def _favicon_path() -> str | None:
    for entry in ICON_CANDIDATES:
        candidate = Path(entry) if Path(entry).is_absolute() else resource_file(entry)
        if candidate.is_file():
            return str(candidate)
    return None


def _head_html() -> str:
    """Gradio 6 会把 css_paths 里的规则做容器作用域重写（body/变量会失效），
    所以样式直接以 <style> 注入 <head>，保持全局作用域。"""
    return f"<style>\n{_style_css()}\n</style>\n" + THEME_HEAD


def _log(message: str) -> None:
    print(f"[paper-reader] {message}", flush=True)


# ---------------------------------------------------------------- env checks


def _ollama_root(cfg: Config) -> str:
    """http://127.0.0.1:11434/v1 -> http://127.0.0.1:11434"""
    base = cfg.base_url.rstrip("/")
    return base[:-3].rstrip("/") if base.endswith("/v1") else base


def probe_ollama(cfg: Config, timeout: float = 1.5) -> tuple[str, str]:
    """探一下本机 Ollama，返回 (level, message)，level ∈ ok / warn / error。

    只读一次 /api/tags，任何异常都吞掉：Ollama 没起来时界面也必须能正常打开。
    """
    root = _ollama_root(cfg)
    try:
        with urllib.request.urlopen(root + "/api/tags", timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        return "warn", f"Ollama 有响应，但 `/api/tags` 返回 HTTP {exc.code}。"
    except Exception as exc:  # noqa: BLE001  URLError / timeout / JSONDecodeError
        return "error", f"连不上 `{root}`（{type(exc).__name__}）。"

    models = [str(item.get("name") or "") for item in payload.get("models") or []]
    if not models:
        return "warn", "Ollama 正在运行，但一个模型都没有。请执行 `ollama pull qwen2.5:7b`。"
    if cfg.model not in models and f"{cfg.model}:latest" not in models:
        shown = "、".join(models[:5])
        return "warn", f"Ollama 正在运行，但没有 `{cfg.model}`。已安装：{shown}"
    return "ok", f"Ollama 已连接 · {cfg.model}"


def _ollama_banner(cfg: Config) -> str:
    """Ollama 不可用时在页面顶部挂一条友好提示；正常时什么都不渲染。"""
    level, message = probe_ollama(cfg)
    if level == "ok":
        return ""

    color = "#c0392b" if level == "error" else "#b9770e"
    background = "rgba(192,57,43,.08)" if level == "error" else "rgba(185,119,14,.10)"
    if level == "error":
        advice = (
            "请先打开一个终端运行 <code>ollama serve</code>"
            "（并确认已执行 <code>ollama pull qwen2.5:7b</code>），然后"
        )
    else:
        advice = "处理完之后"
    return (
        f'<div style="margin:10px 0 14px;padding:12px 16px;border-radius:12px;'
        f'border:1px solid {color}55;background:{background};color:{color};'
        f'font-size:14px;line-height:1.65;">'
        "<strong>⚠️ 本地模型不可用</strong><br>"
        f"{message}<br>"
        f'{advice} <a href="/" style="color:inherit;text-decoration:underline;">重新检测</a>。'
        "在这之前，「一键总结 / 问答 / 划词」会提示连接失败，其余功能不受影响。"
        "</div>"
    )


# ---------------------------------------------------------------- browser / port


def _pick_port(preferred: int, attempts: int = 12) -> int:
    """7860 被占用时顺延，避免打包后双击没反应。"""
    for port in range(preferred, preferred + attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    return preferred


def _open_browser_when_ready(url: str, timeout: float = 120.0) -> None:
    """后台线程：等服务真正起来后再调系统默认浏览器。

    inbrowser=True 在 PyInstaller 的 no-console 模式下偶尔不生效，所以自己轮询。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status < 500:
                    break
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    else:
        _log(f"等待服务超时，请手动访问 {url}")
        return

    try:
        webbrowser.open(url)
        _log(f"已用默认浏览器打开 {url}")
    except Exception as exc:  # noqa: BLE001
        _log(f"自动打开浏览器失败（{exc}），请手动访问 {url}")


def _stats_markdown(result: dict) -> str:
    stats = result.get("stats") or {}
    minutes, seconds = divmod(int(result.get("elapsed", 0)), 60)
    return "\n".join(
        [
            f"**{result['title']}**",
            "",
            f"- 页数：{stats.get('pages', '?')} · 类型：{stats.get('kind', '?')} · 字数：{stats.get('chars', 0):,}",
            f"- 图表：{len(result.get('images') or [])} 张",
            f"- 段落：{result['paragraph_count']} · 摘要分段：{result['chunks']} · 单次提示最大：{result['prompt_max_tokens']} token",
            f"- 摘要长度：{len(result['summary'])} 字 · 耗时：{minutes} 分 {seconds} 秒",
            f"- 音频：{result['audio_bytes'] / 1024:.0f} KB",
        ]
    )


def _resolve_upload(value) -> str | None:
    """Accept whatever Gradio hands us: str path, Path, NamedString, dict or object with .path."""
    if value is None:
        return None
    if isinstance(value, (str, os.PathLike)):
        return str(value)
    if isinstance(value, dict):
        for key in ("path", "name", "orig_name"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate:
                return candidate
        return None
    candidate = getattr(value, "path", None) or getattr(value, "name", None)
    return str(candidate) if candidate else None


def _progress_fraction(message: str) -> float:
    if message.startswith("解析完成"):
        return 0.25
    if message.startswith("分段"):
        try:
            current, total = message.split()[1].split("/")
            return 0.3 + 0.55 * (int(current) / max(1, int(total)))
        except Exception:  # noqa: BLE001
            return 0.4
    if message.startswith("合并"):
        return 0.88
    if message.startswith("摘要完成"):
        return 0.92
    if message.startswith("合成语音"):
        return 0.95
    if message.startswith("语音完成"):
        return 1.0
    return 0.1


SHORT_VOICE_NAMES = {
    "huihui": "慧慧 (SAPI)",
    "zira": "Zira (English)",
    "kangkang": "康康 (SAPI)",
    "yaoyao": "瑶瑶 (SAPI)",
}


def _tts_choices() -> list[tuple[str, str]]:
    """[(label, value)] — 标签短，值仍是 sapi:<key> / piper:<voice>。"""
    items: list[tuple[str, str]] = []
    for voice in sapi_tts.list_voices():
        key = voice.get("key", "")
        label = SHORT_VOICE_NAMES.get(key) or voice["name"].split(" Desktop")[0][:18]
        items.append((label, f"sapi:{key}"))
    items.append(("Piper · 花言", "piper:huayan"))
    return items


# ---------------------------------------------------------------- handlers


def make_handler(cfg: Config):
    def handler(file_path, tts_choice, extract_images, fast_text, progress=gr.Progress()):
        _log(f"click: file={file_path!r}")
        try:
            path = _resolve_upload(file_path)
            if not path:
                return ("请先上传一个文件。",) + EMPTY[1:]

            suffix = Path(path).suffix.lower()
            if suffix not in ALLOWED_SUFFIXES:
                return (f"不支持的文件类型：{suffix}；支持 {' / '.join(ALLOWED_SUFFIXES)}",) + EMPTY[1:]

            try:
                size_bytes = Path(path).stat().st_size
            except OSError:
                size_bytes = 0
            if size_bytes > MAX_UPLOAD_BYTES:
                return (
                    f"❌ 文件过大：{size_bytes / (1024 * 1024):.1f} MB，上限 50 MB。",
                ) + EMPTY[1:]

            _log(f"start pipeline: {path}")

            def on_progress(message: str) -> None:
                _log(message)
                try:
                    progress(0.05 + 0.9 * _progress_fraction(message), desc=message)
                except Exception:  # noqa: BLE001
                    pass

            result = run_pipeline(
                path,
                cfg,
                on_progress=on_progress,
                tts_choice=tts_choice,
                extract_images=bool(extract_images),
                fast_text=bool(fast_text),
            )
            _log(
                f"done: summary {len(result['summary'])} chars, "
                f"audio {result['audio_path']} ({result.get('audio_engine')})"
            )

            key_block = "### 关键句\n\n" + "\n\n".join(
                f"{index}. （第 {item['para_index']} 段）{item['text']}"
                for index, item in enumerate(result["key_sentences"], start=1)
            )
            audio_info = (
                f"🔊 {wav_seconds(result['audio_path']):.1f} 秒 · "
                f"{result.get('audio_engine', '?')} · {result.get('audio_voice', '')} · "
                f"`{result['audio_path']}`"
            )

            state = {
                "title": result["title"],
                "paragraphs": result.get("paragraphs", []),
                "summary": result["summary"],
                "outline": result.get("outline", ""),
                "key_sentences": result["key_sentences"],
                "markdown": result["markdown"],
                "meta": result.get("stats", {}),
                "audio_engine": result.get("audio_engine", ""),
                "audio_voice": result.get("audio_voice", ""),
                "images": result.get("images", []),
            }

            images = result.get("images") or []
            gallery_update = gr.update(value=images, visible=bool(images))
            if images:
                hint_update = gr.update(value="", visible=False)
            elif fast_text:
                hint_update = gr.update(
                    value="极速纯文本模式：本次未提取图表", visible=True
                )
            elif not extract_images:
                hint_update = gr.update(
                    value="本次未提取图表（已关闭「提取论文图表」）", visible=True
                )
            else:
                hint_update = gr.update(
                    value="未检测到重要图表（小于 100×100 的图标已忽略）", visible=True
                )

            status_text = "✅ 完成"
            if result.get("truncated"):
                status_text = "✅ 完成 · ⚠️ 文档过长，仅解析前 5 万字（长文本已截断，总结可能有偏差）"

            return (
                status_text,
                result["markdown"],
                result["summary"],
                result.get("outline", "") or "（模型没有给出大纲）",
                gallery_update,
                hint_update,
                key_block,
                result["audio_path"],
                _stats_markdown(result),
                audio_info,
                state,
                "",
                "",
                [],
            )

        except Exception:  # noqa: BLE001
            traceback.print_exc()
            detail = traceback.format_exc(limit=3).strip().splitlines()[-1]
            return (f"❌ 失败：{detail}\n\n完整堆栈已打印到启动终端。",) + EMPTY[1:]

    return handler


def _search(query, state) -> str:
    if not state or not state.get("paragraphs"):
        return (
            '<div style="padding:12px;color:#c0392b;">'
            "请先上传论文并点「一键总结」，解析完成后才能搜索。</div>"
        )
    needle = (query or "").strip()
    if not needle:
        return '<div style="padding:12px;opacity:.7;">输入关键词后按回车或点「搜索」。</div>'

    hits = paper_search.search(state["paragraphs"], needle)
    _log(f"search: {needle!r} -> {len(hits)} hits")
    return paper_search.render(hits, needle, len(state["paragraphs"]))


def make_search_handler():
    def handler(query, state):
        return _search(query, state), ""

    return handler


def _qa_markdown(question: str, state, cfg: Config) -> tuple[str, dict | None]:
    text = (question or "").strip()
    if not text:
        return '<div style="padding:12px;opacity:.7;">请输入一个问题。</div>', None
    if not state or not state.get("paragraphs"):
        return (
            '<div style="padding:12px;color:#c0392b;">'
            "请先上传论文并点「一键总结」，解析完成后才能提问。</div>",
            None,
        )

    _log(f"qa: {text!r}")
    try:
        result = paper_qa.answer(text, state["paragraphs"], cfg, on_progress=_log)
        _log(f"qa done: {len(result['answer'])} chars, cited={result['citations']}")
        return f"### 🤖 智能问答\n\n{paper_qa.render(result, text)}", {
            "question": text,
            "answer": result["answer"],
        }
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        detail = traceback.format_exc(limit=3).strip().splitlines()[-1]
        return f"❌ 问答失败：{detail}\n\n完整堆栈已打印到启动终端。", None


def make_qa_handler(cfg: Config):
    def handler(question, state, history):
        block, record = _qa_markdown(question, state, cfg)
        updated = list(history or [])
        if record:
            updated.append(record)
        return "", block, updated

    return handler


def make_selection_handler(cfg: Config, kind: str):
    def handler(selection: str) -> str:
        text = (selection or "").strip()
        if not text:
            return '<div style="padding:12px;color:#c0392b;">先在上面的原文里选中一段文字。</div>'
        _log(f"assist[{kind}]: {len(text)} chars")
        try:
            result = assist.translate(text, cfg) if kind == "translate" else assist.explain(text, cfg)
            _log(f"assist[{kind}] done: {len(result['text'])} chars")
            return assist.render(text, result)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            detail = traceback.format_exc(limit=3).strip().splitlines()[-1]
            return f"❌ 失败：{detail}\n\n完整堆栈已打印到启动终端。"

    return handler


def _rotate_image_cw(path: str) -> str:
    """把单张图顺时针转 90°，写成同目录新文件（换文件名可绕开浏览器缓存）。"""
    from PIL import Image

    source = Path(path)
    base_stem = source.stem.split("-r90-")[0]
    with Image.open(source) as image:
        rotated = image.rotate(-90, expand=True)
        target = source.with_name(f"{base_stem}-r90-{int(time.time() * 1000)}{source.suffix}")
        if source.suffix.lower() in (".jpg", ".jpeg") and rotated.mode in ("RGB", "L"):
            rotated.save(target, quality=95, subsampling=0)
        else:
            rotated.save(target)
    return str(target)


def make_rotate_handler():
    """画廊兜底：整批顺时针 90°，专门救那种本身就是歪的扫描件。"""

    def handler(state):
        images = list((state or {}).get("images") or [])
        if not images:
            return gr.update(), state
        rotated: list[str] = []
        for item in images:
            try:
                rotated.append(_rotate_image_cw(item))
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                rotated.append(item)
        updated = {**(state or {}), "images": rotated}
        _log(f"rotate: {len(rotated)} images +90°")
        return gr.update(value=rotated, visible=True), updated

    return handler


def _mirror_image_lr(path: str) -> str:
    """把单张图左右翻转，写成同目录新文件（-mir- 标记可绕开浏览器缓存）。"""
    from PIL import Image, ImageOps

    source = Path(path)
    base_stem = source.stem.split("-mir-")[0]
    with Image.open(source) as image:
        mirrored = ImageOps.mirror(image)
        target = source.with_name(f"{base_stem}-mir-{int(time.time() * 1000)}{source.suffix}")
        if source.suffix.lower() in (".jpg", ".jpeg") and mirrored.mode in ("RGB", "L"):
            mirrored.save(target, quality=95, subsampling=0)
        else:
            mirrored.save(target)
    return str(target)


def make_mirror_handler():
    """画廊兜底：整批左右翻转，救那种带镜像矩阵的 PDF。"""

    def handler(state):
        images = list((state or {}).get("images") or [])
        if not images:
            return gr.update(), state
        mirrored: list[str] = []
        for item in images:
            try:
                mirrored.append(_mirror_image_lr(item))
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                mirrored.append(item)
        updated = {**(state or {}), "images": mirrored}
        _log(f"mirror: {len(mirrored)} images flipped left-right")
        return gr.update(value=mirrored, visible=True), updated

    return handler


def make_export_handler():
    def handler(state, history):
        if not state or not state.get("summary"):
            return gr.update(), "⚠️ 还没有可导出的内容，请先完成一次「一键总结」。"
        try:
            content = note_export.build_note(
                title=state.get("title", ""),
                summary=state.get("summary", ""),
                outline=state.get("outline", ""),
                key_sentences=state.get("key_sentences", []),
                markdown=state.get("markdown", ""),
                qa_history=history or [],
                meta=state.get("meta", {}),
                audio_engine=state.get("audio_engine", ""),
                audio_voice=state.get("audio_voice", ""),
            )
            path = note_export.write_note(content, state.get("title", ""))
            _log(f"export: {path} ({len(content)} chars)")
            return gr.update(value=path, visible=True), f"✅ 已生成 `{Path(path).name}`（{len(content):,} 字符），点上方按钮下载。"
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            detail = traceback.format_exc(limit=3).strip().splitlines()[-1]
            return gr.update(), f"❌ 导出失败：{detail}"

    return handler


# ---------------------------------------------------------------- exit

_EXIT_SCHEDULED = False


def _terminate_process_tree() -> None:
    """先杀子进程（例如正在解析的 bridge），再硬退出当前进程。"""
    try:
        import psutil

        current = psutil.Process(os.getpid())
        for child in current.children(recursive=True):
            try:
                child.kill()
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass
    os._exit(0)


def _schedule_exit(delay: float = EXIT_DELAY_SECONDS) -> None:
    """先让前端收到“服务已关闭”，再在后台硬退出。

    Gradio 跑在 uvicorn 线程里，sys.exit() 只会退出当前线程，必须用 os._exit()。
    """
    global _EXIT_SCHEDULED
    if _EXIT_SCHEDULED:
        return
    _EXIT_SCHEDULED = True

    def worker() -> None:
        time.sleep(delay)
        _log("exit: terminating process tree")
        _terminate_process_tree()

    threading.Thread(target=worker, daemon=True).start()


def make_exit_handlers():
    """三段式退出：点按钮 → 出现确认条 → 确认后提示并退出（可取消）。"""

    def ask():
        return gr.update(visible=True)

    def cancel():
        return gr.update(visible=False)

    def confirm():
        _log("exit: confirmed by user")
        _schedule_exit()
        return (
            gr.update(value="✅ 服务已关闭，您可以关闭此网页了。"),
            gr.update(visible=False),
        )

    return ask, cancel, confirm


# ---------------------------------------------------------------- layout


def build_demo(cfg: Config) -> gr.Blocks:
    summarize_handler = make_handler(cfg)
    search_handler = make_search_handler()
    qa_handler = make_qa_handler(cfg)
    translate_handler = make_selection_handler(cfg, "translate")
    explain_handler = make_selection_handler(cfg, "explain")
    export_handler = make_export_handler()
    exit_ask, exit_cancel, exit_confirm = make_exit_handlers()
    rotate_handler = make_rotate_handler()
    mirror_handler = make_mirror_handler()

    tts_items = _tts_choices()

    with gr.Blocks(title="paper-reader") as demo:
        # Ollama 没启动时在顶部给一条友好提示，正常时这里是空字符串
        gr.HTML(_ollama_banner(cfg), container=False, padding=False)
        gr.HTML(HERO_HTML, container=False, padding=False)
        theme_button = gr.Button("🌗 日夜模式", elem_id="pr_theme", size="sm")
        theme_button.click(fn=None, js=THEME_TOGGLE_JS)

        doc_state = gr.State(None)
        qa_history = gr.State([])

        with gr.Group(elem_id="pr_tools_card"):
            with gr.Tabs(elem_id="pr_tools"):
                with gr.Tab("关键词检索"):
                    with gr.Row():
                        search_query = gr.Textbox(
                            show_label=False,
                            placeholder="输入关键词，例如 Transformer / attention / 局限",
                            scale=6,
                        )
                        search_button = gr.Button("搜索", scale=1, variant="secondary", elem_id="pr_search")
                    search_results = gr.HTML("")
                with gr.Tab("智能问答"):
                    with gr.Row():
                        qa_query = gr.Textbox(
                            show_label=False,
                            placeholder="提出一个问题，例如：这篇论文的方法有什么局限性？",
                            scale=6,
                        )
                        qa_button = gr.Button("提问", scale=1, variant="primary", elem_id="pr_qa")
                    qa_answer = gr.Markdown("")

        with gr.Row(equal_height=False, elem_id="pr_main"):
            with gr.Column(scale=1, min_width=360, elem_id="pr_left", elem_classes=["pr-card"]):
                gr.Markdown("#### 导入与朗读")
                gr.HTML(
                    '<div class="pr-field">'
                    '<span class="pr-field-name">论文文件</span>'
                    '<span class="pr-field-hint">PDF · Word · 图片</span>'
                    "</div>",
                    container=False,
                    padding=False,
                )
                upload = gr.File(
                    label="论文文件",
                    show_label=False,
                    file_count="single",
                    file_types=ALLOWED_SUFFIXES,
                    type="filepath",
                    height=118,
                    elem_id="pr_upload",
                )
                extract_images = gr.Checkbox(
                    label="提取论文图表（若卡顿请取消勾选）",
                    value=False,
                    info="解析复杂图表极其消耗算力，纯文字阅读可关闭以极速解析",
                )
                fast_text = gr.Checkbox(
                    label="极速纯文本提取（长文/乱码时必选）",
                    value=False,
                    info=(
                        "跳过版面分析与图表提取，只读 PDF 文字层；排版会变粗，但不会卡死。"
                        "⚠️ 极速模式会丢失排版。长文本极易产生AI幻觉，总结仅供参考，请核对原论文！"
                    ),
                )
                tts_picker = gr.Dropdown(
                    label="朗读引擎 / 音色",
                    elem_id="pr_tts",
                    choices=list(zip([label for label, _v in tts_items], [v for _l, v in tts_items])),
                    value=tts_items[0][1] if tts_items else "sapi:huihui",
                    interactive=True,
                )
                with gr.Row():
                    run_button = gr.Button("一键总结", size="lg", elem_id="pr_run", scale=3)
                    stop_button = gr.Button(
                        "停止",
                        size="lg",
                        variant="stop",
                        elem_id="pr_stop",
                        scale=1,
                    )
                status = gr.Textbox(
                    value="等待上传…",
                    show_label=False,
                    interactive=False,
                    lines=2,
                    elem_id="pr_status",
                )
                gr.HTML(
                    '<div class="pr-field">'
                    '<span class="pr-field-name">朗读</span>'
                    '<span class="pr-field-hint">导览摘要 · 生成后可播放</span>'
                    "</div>",
                    container=False,
                    padding=False,
                )
                audio = gr.Audio(
                    label="朗读",
                    show_label=False,
                    type="filepath",
                    interactive=False,
                    elem_id="pr_audio",
                )
                audio_info = gr.Markdown("")
                stats = gr.Markdown("")

            with gr.Column(scale=2, min_width=560, elem_id="pr_right", elem_classes=["pr-card"]):
                summary = gr.Textbox(
                    label="导览摘要（300–500 字）",
                    lines=9,
                    interactive=False,
                )
                with gr.Accordion("结构大纲", open=False):
                    outline_box = gr.Markdown("")
                with gr.Accordion("论文图表（展开查看）", open=False):
                    with gr.Row():
                        rotate_images_button = gr.Button(
                            "↻ 图片倒了？全部顺时针旋转 90°",
                            size="sm",
                            elem_id="pr_rotate",
                            scale=1,
                        )
                        mirror_images_button = gr.Button(
                            "🪞 图片反了？全部左右翻转",
                            size="sm",
                            elem_id="pr_mirror",
                            scale=1,
                        )
                    images_gallery = gr.Gallery(
                        label="点击缩略图查看大图",
                        show_label=True,
                        columns=3,
                        height=400,
                        object_fit="contain",   # 外框固定大小，图片按原比例缩放，不拉伸
                        fit_columns=False,      # 少于 3 张时也保持三列，不把单张图拉满整行
                        allow_preview=True,     # 点击缩略图弹出大图（preview=True 才是轮播模式）
                        visible=False,
                        elem_id="pr_gallery",
                    )
                    images_hint = gr.Markdown("", visible=False)
                keys = gr.Markdown("")
                markdown = gr.Textbox(
                    label="原文 Markdown（复制片段可做翻译 / 解释）",
                    lines=16,
                    interactive=False,
                    elem_id="md_box",
                )
                with gr.Accordion("划词翻译 / 解释", open=False):
                    selection = gr.Textbox(
                        label="选中的文字（Ctrl+V 粘贴到这里）",
                        lines=2,
                        elem_id="sel_text",
                        placeholder="从上面的原文复制一段粘贴进来，或直接手输",
                    )
                    with gr.Row():
                        translate_button = gr.Button("翻译", elem_id="btn_translate")
                        explain_button = gr.Button("解释", elem_id="btn_explain")
                    selection_result = gr.Markdown("")

        with gr.Group(elem_id="pr_export_card"):
            with gr.Row():
                export_button = gr.Button("导出 Markdown 笔记", variant="secondary")
                download_button = gr.DownloadButton("下载 .md", visible=False, variant="primary")
                export_status = gr.Markdown("", scale=3)
            with gr.Row():
                exit_button = gr.Button("⏻ 退出程序", variant="stop", scale=1, elem_id="pr_exit")
                exit_message = gr.Markdown("", scale=3)
            with gr.Group(visible=False) as exit_confirm_group:
                gr.Markdown("⚠️ **确定要退出吗？** 退出后需要重新双击 exe 启动。")
                with gr.Row():
                    exit_confirm_button = gr.Button("确认退出", variant="stop")
                    exit_cancel_button = gr.Button("取消", variant="secondary")

        gr.Markdown(
            f"<sub>模型 `{cfg.model}` · 端点 `{cfg.base_url}` · "
            f"音色 `{Path(cfg.piper_voice).name}` · 音频目录 `{cfg.audio_dir}`</sub>"
        )

        gr.Markdown(
            '<div style="color: #888; font-size: 12px; margin-top: 20px;">'
            "⚠️ 声明：本地7B模型在处理超长/复杂文本时极易产生AI幻觉，生成内容仅供参考。"
            "如需精准解析长文本与复杂公式，请期待后续的在线增强版。</div>"
        )

        summarize_event = run_button.click(
            fn=summarize_handler,
            inputs=[upload, tts_picker, extract_images, fast_text],
            outputs=[
                status,
                markdown,
                summary,
                outline_box,
                images_gallery,
                images_hint,
                keys,
                audio,
                stats,
                audio_info,
                doc_state,
                search_results,
                qa_answer,
                qa_history,
            ],
            api_name="summarize",
            show_progress="full",
        )

        stop_button.click(
            fn=None,
            inputs=None,
            outputs=None,
            cancels=[summarize_event],
            queue=False,
        )

        rotate_images_button.click(
            fn=rotate_handler,
            inputs=[doc_state],
            outputs=[images_gallery, doc_state],
        )

        mirror_images_button.click(
            fn=mirror_handler,
            inputs=[doc_state],
            outputs=[images_gallery, doc_state],
        )

        search_button.click(
            fn=search_handler,
            inputs=[search_query, doc_state],
            outputs=[search_results, qa_answer],
            api_name="search",
        )
        search_query.submit(
            fn=search_handler,
            inputs=[search_query, doc_state],
            outputs=[search_results, qa_answer],
        )

        qa_button.click(
            fn=qa_handler,
            inputs=[qa_query, doc_state, qa_history],
            outputs=[search_results, qa_answer, qa_history],
            api_name="qa",
        )
        qa_query.submit(
            fn=qa_handler,
            inputs=[qa_query, doc_state, qa_history],
            outputs=[search_results, qa_answer, qa_history],
        )

        translate_button.click(fn=translate_handler, inputs=[selection], outputs=[selection_result])
        explain_button.click(fn=explain_handler, inputs=[selection], outputs=[selection_result])

        export_button.click(
            fn=export_handler,
            inputs=[doc_state, qa_history],
            outputs=[download_button, export_status],
            api_name="export_note",
        )

        # 退出流程不走队列，避免被正在跑的总结任务卡住
        exit_button.click(
            fn=exit_ask,
            inputs=None,
            outputs=[exit_confirm_group],
            queue=False,
        )
        exit_cancel_button.click(
            fn=exit_cancel,
            inputs=None,
            outputs=[exit_confirm_group],
            queue=False,
        )
        exit_confirm_button.click(
            fn=exit_confirm,
            inputs=None,
            outputs=[exit_message, exit_confirm_group],
            queue=False,
        )

    return demo


def main() -> int:
    parser = argparse.ArgumentParser(description="paper-reader local web UI")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (loopback by default)")
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser")
    args = parser.parse_args()

    host = _safe_host(args.host)

    cfg = Config()
    try:
        cfg.check()
    except Exception as error:  # noqa: BLE001
        message = f"[错误] {error}"
        print(message)
        # 打包成 GUI 程序后没有控制台，抛出去让 launcher 弹窗，别静默退出
        if getattr(sys, "frozen", False):
            raise RuntimeError(message) from error
        return 1

    print(f"模型：{cfg.model} @ {cfg.base_url}")
    print(f"Python：{cfg.python}")
    print(f"语音引擎：{cfg.tts_engine}")
    print(f"音频目录：{cfg.audio_dir}")
    print(f"图表目录：{cfg.images_dir}")
    print(f"图标：{_favicon_path() or '（未找到，用 Gradio 默认图标）'}")
    Path(cfg.audio_dir).mkdir(parents=True, exist_ok=True)
    Path(cfg.images_dir).mkdir(parents=True, exist_ok=True)
    cleanup_stale_cache(cfg)

    demo = build_demo(cfg)
    demo.queue(default_concurrency_limit=1)

    port = _pick_port(args.port)
    browser_host = "127.0.0.1"
    url = f"http://{browser_host}:{port}"
    if port != args.port:
        print(f"[warn] 端口 {args.port} 被占用，改用 {port}")
    print(f"界面地址：{url}")

    if not args.no_browser and os.environ.get("PAPER_READER_NO_BROWSER", "") != "1":
        threading.Thread(target=_open_browser_when_ready, args=(url,), daemon=True).start()

    demo.launch(
        server_name=host,
        server_port=port,
        inbrowser=False,
        share=False,
        max_file_size="50mb",
        favicon_path=_favicon_path(),
        theme=gr.themes.Soft(
            primary_hue=gr.themes.colors.blue,
            neutral_hue=gr.themes.colors.slate,
            radius_size=gr.themes.sizes.radius_lg,
            spacing_size=gr.themes.sizes.spacing_lg,
        ),
        allowed_paths=[cfg.audio_dir, cfg.images_dir],
        head=_head_html(),
        ssr_mode=False,
        footer_links=[],
        quiet=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
