"""paper-reader 本地 WebUI（Gradio）。

完全本地：解析用本机 omnilector，摘要/问答/划词走 127.0.0.1:11434，朗读用本机 SAPI 或 Piper。
不依赖 DSH，不联网（Gradio 遥测已关闭，服务只绑定回环地址）。

    python gui\app.py
    python gui\app.py --port 7861
"""

from __future__ import annotations

import argparse
import os
import sys
import traceback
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
from pipeline import Config, run_pipeline, wav_seconds  # noqa: E402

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
EMPTY = ("", "", "", "", "", None, "", "", None, "", "", None)

# 划词菜单：在 <head> 里注入，等组件出现后绑定。
# 注意：<textarea> 里的选中内容 window.getSelection() 拿不到，必须用 selectionStart/End。
STYLE_PATH = Path(__file__).resolve().parent / "styles.css"


def _head_html() -> str:
    """Gradio 6 会把 css_paths 里的规则做容器作用域重写（body/变量会失效），
    所以样式直接以 <style> 注入 <head>，保持全局作用域。"""
    try:
        css = STYLE_PATH.read_text(encoding="utf-8")
    except OSError:
        css = ""
    return f"<style>\n{css}\n</style>\n" + THEME_HEAD


def _log(message: str) -> None:
    print(f"[paper-reader] {message}", flush=True)


def _stats_markdown(result: dict) -> str:
    stats = result.get("stats") or {}
    minutes, seconds = divmod(int(result.get("elapsed", 0)), 60)
    return "\n".join(
        [
            f"**{result['title']}**",
            "",
            f"- 页数：{stats.get('pages', '?')} · 类型：{stats.get('kind', '?')} · 字数：{stats.get('chars', 0):,}",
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
    def handler(file_path, tts_choice, progress=gr.Progress()):
        _log(f"click: file={file_path!r}")
        try:
            path = _resolve_upload(file_path)
            if not path:
                return ("请先上传一个文件。") + EMPTY[1:]

            suffix = Path(path).suffix.lower()
            if suffix not in ALLOWED_SUFFIXES:
                return (f"不支持的文件类型：{suffix}；支持 {' / '.join(ALLOWED_SUFFIXES)}",) + EMPTY[1:]

            _log(f"start pipeline: {path}")

            def on_progress(message: str) -> None:
                _log(message)
                try:
                    progress(0.05 + 0.9 * _progress_fraction(message), desc=message)
                except Exception:  # noqa: BLE001
                    pass

            result = run_pipeline(path, cfg, on_progress=on_progress, tts_choice=tts_choice)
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
            }

            return (
                "✅ 完成",
                result["markdown"],
                result["summary"],
                result.get("outline", "") or "（模型没有给出大纲）",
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
            return (f"❌ 失败：{detail}\n\n完整堆栈已打印到启动终端。") + EMPTY[1:]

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


# ---------------------------------------------------------------- layout


def build_demo(cfg: Config) -> gr.Blocks:
    summarize_handler = make_handler(cfg)
    search_handler = make_search_handler()
    qa_handler = make_qa_handler(cfg)
    translate_handler = make_selection_handler(cfg, "translate")
    explain_handler = make_selection_handler(cfg, "explain")
    export_handler = make_export_handler()

    tts_items = _tts_choices()

    with gr.Blocks(title="paper-reader") as demo:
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
                tts_picker = gr.Dropdown(
                    label="朗读引擎 / 音色",
                    elem_id="pr_tts",
                    choices=list(zip([label for label, _v in tts_items], [v for _l, v in tts_items])),
                    value=tts_items[0][1] if tts_items else "sapi:huihui",
                    interactive=True,
                )
                run_button = gr.Button("一键总结", size="lg", elem_id="pr_run")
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

        gr.Markdown(
            f"<sub>模型 `{cfg.model}` · 端点 `{cfg.base_url}` · "
            f"音色 `{Path(cfg.piper_voice).name}` · 音频目录 `{cfg.audio_dir}`</sub>"
        )

        run_button.click(
            fn=summarize_handler,
            inputs=[upload, tts_picker],
            outputs=[
                status,
                markdown,
                summary,
                outline_box,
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

    return demo


def main() -> int:
    parser = argparse.ArgumentParser(description="paper-reader local web UI")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (loopback by default)")
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser")
    args = parser.parse_args()

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"[warn] 绑定到 {args.host} 会让局域网可访问；本项目默认只允许回环。")

    cfg = Config()
    try:
        cfg.check()
    except Exception as error:  # noqa: BLE001
        print(f"[错误] {error}")
        return 1

    print(f"模型：{cfg.model} @ {cfg.base_url}")
    print(f"Python：{cfg.python}")
    print(f"语音引擎：{cfg.tts_engine}")
    print(f"音频目录：{cfg.audio_dir}")

    demo = build_demo(cfg)
    demo.queue(default_concurrency_limit=1)
    demo.launch(
        server_name=args.host,
        server_port=args.port,
        inbrowser=not args.no_browser,
        share=False,
        theme=gr.themes.Soft(
            primary_hue=gr.themes.colors.blue,
            neutral_hue=gr.themes.colors.slate,
            radius_size=gr.themes.sizes.radius_lg,
            spacing_size=gr.themes.sizes.spacing_lg,
        ),
        allowed_paths=[cfg.audio_dir],
        head=_head_html(),
        ssr_mode=False,
        footer_links=[],
        quiet=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
