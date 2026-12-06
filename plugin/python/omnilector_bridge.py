#!/usr/bin/env python
"""paper-reader / omnilector bridge.

Reads one JSON request on stdin, writes one JSON object on stdout.
Never writes anything else to stdout: all diagnostics go to stderr.

Request:
    {"path": "<abs path>", "file": "<original file name>",
     "languages": "zh", "layout": true, "maxPages": 60}

Response (ok):
    {"ok": true,
     "title": "...",
     "markdown": "...",
     "paragraphs": ["...", ...],
     "meta": {"kind": "pdf", "pages": 9, "methods": ["ocr"], "engines": ["rapidocr"],
              "warnings": [], "chars": 12345, "elapsedMs": 8123}}

Response (error):
    {"ok": false, "error": {"code": "FILE_NOT_FOUND", "message": "..."}}
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
import time
import traceback
from pathlib import Path

MAX_PARAGRAPH_CHARS = 2000
MIN_IMAGE_SIDE = 100          # 小于 100x100 的 logo / 线条直接丢弃
MAX_IMAGES = 80               # 单篇论文最多提取这么多张
MAX_IMAGE_BYTES = 30 * 1024 * 1024
MAX_FILE_BYTES = 50 * 1024 * 1024   # 防绕过前端的超大文件
TERMINATORS = ".!?。！？…:：;；"
CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
HEADING_LIKE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?\s+\S"
    r"|(?:abstract|introduction|related\s+work|background|method(?:s|ology)?|approach|"
    r"experiments?|evaluation|results?|discussion|conclusions?|references|"
    r"acknowledg(?:e)?ments?|appendix|摘要|引言|绪论|相关工作|方法|实验|结果|讨论|结论|参考文献)\b)",
    re.IGNORECASE,
)
PAGE_MARKER = re.compile(r"^#{1,6}\s*Page\s+\d+\s*$", re.IGNORECASE)

# OCR 在复杂数学公式上常把符号误识别成韩文/日文字符。这些区间不含希腊字母
# （\u0370-\u03ff）和中文标点（\u3000-\u303f），所以 α、β、。、，会原样保留。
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
    """清掉公式误识别产生的韩文/日文；连续 4 个以上替换成 [数学公式]。"""

    def replace(match: "re.Match[str]") -> str:
        return MATH_PLACEHOLDER if len(match.group(0)) > 3 else ""

    cleaned = GARBAGE_RE.sub(replace, text or "")
    # 相邻占位符合并，避免出现 [数学公式][数学公式]
    return re.sub(r"(?:\[数学公式\]){2,}", MATH_PLACEHOLDER, cleaned)


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    sys.stdout.flush()


def fail(code: str, message: str) -> None:
    emit({"ok": False, "error": {"code": code, "message": message}})
    sys.exit(2)


def split_blocks(markdown: str) -> list[str]:
    blocks: list[str] = []
    current: list[str] = []
    for line in markdown.splitlines():
        if line.strip() == "":
            if current:
                blocks.append("\n".join(current))
                current = []
            continue
        current.append(line.rstrip())
    if current:
        blocks.append("\n".join(current))
    return blocks


def classify(block: str) -> str:
    first = block.lstrip()
    if first.startswith("#"):
        return "heading"
    if first.startswith("|"):
        return "table"
    if first.startswith(("- ", "* ")) or re.match(r"^\d+[.)]\s", first):
        return "list"
    return "paragraph"


def join_text(left: str, right: str) -> str:
    if not left:
        return right
    if left.endswith("-") and not left.endswith("--"):
        return left[:-1] + right  # de-hyphenate a wrapped English word
    if CJK.match(left[-1]) and CJK.match(right[0]):
        return left + right  # no space between CJK fragments
    return left + " " + right


def dewrap(lines: list[str]) -> list[str]:
    """Turn visual lines (PDF wrapping, docx one-line paragraphs) into logical paragraphs."""
    paragraphs: list[str] = []
    buffer = ""
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if not buffer:
            buffer = line
            continue
        previous = buffer.rstrip()
        if HEADING_LIKE.match(line):
            paragraphs.append(buffer)
            buffer = line
        elif previous.endswith(tuple(TERMINATORS)) or HEADING_LIKE.match(previous):
            paragraphs.append(buffer)
            buffer = line
        else:
            buffer = join_text(buffer, line)
    if buffer:
        paragraphs.append(buffer)
    return paragraphs


def to_paragraphs(markdown: str) -> list[str]:
    result: list[str] = []
    for block in split_blocks(markdown):
        if PAGE_MARKER.match(block.strip()):
            continue  # page breaks stay in the Markdown, not in the paragraph list
        kind = classify(block)
        if kind in ("table", "list", "heading"):
            result.append(block.strip()[:MAX_PARAGRAPH_CHARS])
        else:
            result.extend(p[:MAX_PARAGRAPH_CHARS] for p in dewrap(block.splitlines()))
    # Drop leftovers that carry no text at all.
    return [p for p in result if p.strip()]


CONTINUATION_WORDS = {
    "to", "and", "or", "for", "with", "of", "in", "the", "a", "an", "by", "from",
    "on", "at", "as", "that", "is", "are", "we", "this", "its", "their", "our",
}


def looks_like_title(line: str) -> bool:
    text = line.strip()
    if not 8 <= len(text) <= 120:
        return False
    if any(mark in text for mark in ("@", "∗", "†", "‡", "http")):
        return False
    if text.endswith((".", "。", "?", "!", ":", "；", ";")):
        return False
    words = text.split()
    if not 2 <= len(words) <= 14:
        return False
    # A line that stops on a function word is a wrapped sentence, not a title.
    if words[-1].lower().strip(",;:") in CONTINUATION_WORDS:
        return False
    capitalized = sum(1 for word in words if word[:1].isupper() or CJK.match(word[:1]))
    return capitalized >= max(2, int(len(words) * 0.6))


def derive_title(blocks: list[str], file_name: str) -> tuple[list[str], str]:
    """Recover the paper title from a leading heading or the first title-looking line."""
    if blocks:
        first = blocks[0].lstrip()
        if first.startswith("# ") and first[2:].strip().lower() == file_name.strip().lower():
            blocks = blocks[1:]

    for block in blocks[:40]:
        stripped = block.strip()
        if not stripped.startswith("#") or PAGE_MARKER.match(stripped):
            continue
        text = stripped.lstrip("#").strip()
        # "Abstract" or "1 Introduction" name a section, not the paper.
        if text and not HEADING_LIKE.match(text):
            return blocks, text

    # PDF text often arrives as one block per page, so the title is a middle line.
    for block in blocks[:8]:
        for line in block.splitlines()[:14]:
            candidate = line.strip()
            if not candidate or candidate.startswith(("#", "|", "- ", "* ")):
                continue
            if HEADING_LIKE.match(candidate):
                continue
            if looks_like_title(candidate):
                return blocks, candidate

    return blocks, Path(file_name).stem


# ---------------------------------------------------------------- images


def document_id(path: Path) -> str:
    """同一份 PDF（路径+大小+修改时间）得到稳定的缓存目录名。"""
    stat = path.stat()
    key = f"{path.resolve()}|{stat.st_size}|{int(stat.st_mtime)}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _image_display_rotation(fitz, page, xref: int) -> tuple[int, bool]:
    """图片在页面上显示时相对原始像素的变换：(顺时针角度, 是否左右镜像)。

    extract_image() 给的是原始位图，既不看内容流里的 cm 矩阵，也不看 page.rotation。
    这里从 get_image_info() 的 transform 反推：
      - 行列式 a*d - b*c < 0 说明矩阵带镜像；
      - 再看图片的 (0,0)、(1,0) 落在显示矩形的哪个角，得出旋转角。
    镜像时把两个探测点交换，因为镜像后图的左上角对应原图的右上角。
    """
    try:
        for info in page.get_image_info(xrefs=True):
            if info.get("xref") != xref:
                continue
            rect = fitz.Rect(info["bbox"])
            matrix = fitz.Matrix(info["transform"])
            mirrored = (matrix.a * matrix.d - matrix.b * matrix.c) < 0

            p00 = fitz.Point(0, 0) * matrix
            p10 = fitz.Point(1, 0) * matrix
            if mirrored:
                p00, p10 = p10, p00

            tol = max(rect.width, rect.height) * 0.02

            def near(point, corner) -> bool:
                return abs(point.x - corner.x) <= tol and abs(point.y - corner.y) <= tol

            tl = fitz.Point(rect.x0, rect.y0)
            tr = fitz.Point(rect.x1, rect.y0)
            bl = fitz.Point(rect.x0, rect.y1)
            br = fitz.Point(rect.x1, rect.y1)
            if near(p00, tl) and near(p10, tr):
                image_cw = 0
            elif near(p00, tr) and near(p10, br):
                image_cw = 90
            elif near(p00, br) and near(p10, bl):
                image_cw = 180
            elif near(p00, bl) and near(p10, tl):
                image_cw = 270
            else:
                # 带斜切之类，旋转救不了，至少把页面旋转补上
                return int(page.rotation) % 360, mirrored
            return (int(page.rotation) + image_cw) % 360, mirrored
    except Exception:  # noqa: BLE001
        pass
    return int(getattr(page, "rotation", 0)) % 360, False


def _normalise_image(data: bytes, ext: str, clockwise: int, mirrored: bool = False) -> tuple[bytes, str]:
    """先镜像、再旋转，把位图摆成 PDF 里看到的方向。

    故意不调用 exif_transpose：PDF 渲染器本来就不看 EXIF，翻转反而会二次旋转；
    这里通过重新编码把 EXIF 丢掉，浏览器就不会自作主张。
    """
    from io import BytesIO

    from PIL import Image, ImageOps

    with Image.open(BytesIO(data)) as image:
        try:
            orientation = int(image.getexif().get(274, 1) or 1)
        except Exception:  # noqa: BLE001
            orientation = 1
        if clockwise % 360 == 0 and not mirrored and orientation == 1:
            return data, ext  # 不需要动，保持原始字节，最快也最无损
        if image.width * image.height > 40_000_000:
            return data, ext  # 超大图不冒内存风险

        fixed = ImageOps.mirror(image) if mirrored else image
        if clockwise % 360:
            fixed = fixed.rotate(-clockwise, expand=True)  # PIL 正角是逆时针

        buffer = BytesIO()
        if ext == "jpg" and fixed.mode in ("RGB", "L"):
            fixed.save(buffer, format="JPEG", quality=95, subsampling=0)
            return buffer.getvalue(), "jpg"
        if fixed.mode not in ("RGB", "RGBA", "L", "LA"):
            fixed = fixed.convert("RGBA" if "A" in fixed.getbands() else "RGB")
        fixed.save(buffer, format="PNG")
        return buffer.getvalue(), "png"


def _open_pdf(path: Path):
    """PyMuPDF 2.x 推荐 `pymupdf`，老版本只有 `fitz`。"""
    try:
        import pymupdf as fitz  # type: ignore
    except Exception:  # noqa: BLE001
        import fitz  # type: ignore
    return fitz, fitz.open(str(path))


def extract_pdf_images(
    path: Path,
    base_dir: Path,
    min_side: int = MIN_IMAGE_SIDE,
    max_images: int = MAX_IMAGES,
) -> tuple[list[str], list[str]]:
    """把 PDF 里的位图按页导出成 png/jpeg，返回 (绝对路径列表, 警告列表)。

    只处理 PDF 内嵌的位图（流程图/架构图/截图）。纯矢量绘制的图不会出现在这里。
    """
    warnings: list[str] = []
    try:
        fitz, document = _open_pdf(path)
    except Exception as exc:  # noqa: BLE001
        return [], [f"图片提取跳过（PyMuPDF 不可用）：{type(exc).__name__}: {exc}"]

    out_dir = base_dir / document_id(path)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        document.close()
        return [], [f"图片目录不可写：{exc}"]

    saved: list[str] = []
    seen_xrefs: set[int] = set()
    seen_digests: set[str] = set()
    try:
        for page_index in range(document.page_count):
            page = document.load_page(page_index)
            for info in page.get_images(full=True):
                xref = info[0]
                width, height = info[2], info[3]
                if xref in seen_xrefs or width < min_side or height < min_side:
                    continue
                seen_xrefs.add(xref)
                try:
                    payload = document.extract_image(xref)
                except Exception:  # noqa: BLE001
                    continue
                data = payload.get("image") or b""
                ext = (payload.get("ext") or "png").lower()
                if not data or len(data) > MAX_IMAGE_BYTES:
                    continue
                if ext in ("jpg", "jpeg"):
                    ext = "jpg"
                elif ext != "png":
                    # jpx / tiff / bmp 等浏览器不一定能显示，统一转 PNG
                    try:
                        pix = fitz.Pixmap(document, xref)
                        if pix.colorspace is None or pix.colorspace.n not in (1, 3):
                            pix = fitz.Pixmap(fitz.csRGB, pix)
                        data = pix.tobytes("png")
                        ext = "png"
                    except Exception:  # noqa: BLE001
                        continue

                clockwise, mirrored = _image_display_rotation(fitz, page, xref)
                try:
                    data, ext = _normalise_image(data, ext, clockwise, mirrored)
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"图片摆正失败（按原样保存）：{exc}")

                digest = hashlib.sha1(data).hexdigest()
                if digest in seen_digests:
                    continue
                seen_digests.add(digest)

                target = out_dir / f"p{page_index + 1:03d}-{digest[:8]}.{ext}"
                try:
                    target.write_bytes(data)
                except OSError as exc:
                    warnings.append(f"图片写入失败：{exc}")
                    continue
                saved.append(str(target.resolve()))
                if len(saved) >= max_images:
                    return saved, warnings
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"图片提取中断：{type(exc).__name__}: {exc}")
    finally:
        document.close()
    return saved, warnings


def fast_text_payload(path: Path, started: float) -> dict:
    """极速模式：只读 PDF 文字层，不跑版面分析 / OCR / 图表提取。

    排版会变粗（页眉页脚、分栏顺序可能乱），但几秒内必定返回，不会卡死。
    """
    try:
        fitz, document = _open_pdf(path)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": {"code": "PYMUPDF_UNAVAILABLE", "message": f"{type(exc).__name__}: {exc}"},
        }

    try:
        pages = [page.get_text("text") for page in document]
        page_count = document.page_count
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": {"code": "FAST_TEXT_FAILED", "message": f"{type(exc).__name__}: {exc}"},
        }
    finally:
        document.close()

    raw = scrub_math_garbage("\n\n".join(part.strip() for part in pages if part.strip()))
    if not raw.strip():
        return {
            "ok": False,
            "error": {
                "code": "NO_TEXT_LAYER",
                "message": "极速模式没有提取到文字层，这份 PDF 可能是扫描件；请取消勾选「极速纯文本提取」改用 OCR。",
            },
        }

    blocks = split_blocks(raw)
    blocks, title = derive_title(blocks, path.name)
    title = scrub_math_garbage(title).strip() or path.stem
    markdown = "\n\n".join(blocks).strip() + "\n"
    paragraphs = to_paragraphs(markdown)

    return {
        "ok": True,
        "title": title,
        "markdown": markdown,
        "paragraphs": paragraphs,
        "images": [],
        "meta": {
            "kind": "pdf",
            "pages": page_count,
            "methods": ["fast-text"],
            "engines": ["pymupdf"],
            "warnings": ["极速纯文本模式：跳过版面分析、OCR 与图表提取，排版可能不完整"],
            "chars": len(markdown),
            "elapsedMs": int((time.time() - started) * 1000),
        },
    }


def main() -> None:
    started = time.time()
    raw = sys.stdin.read()
    try:
        request = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        fail("BAD_REQUEST", f"request is not valid JSON: {exc}")

    target = Path(str(request.get("path") or "")).expanduser()
    if not target.is_file():
        fail("FILE_NOT_FOUND", f"no such file: {target}")

    try:
        size_bytes = target.stat().st_size
    except OSError:
        size_bytes = 0
    if size_bytes > MAX_FILE_BYTES:
        fail(
            "FILE_TOO_LARGE",
            f"文件 {size_bytes / (1024 * 1024):.1f} MB 超过 {MAX_FILE_BYTES // (1024 * 1024)} MB 上限。",
        )

    # 极速模式：完全不碰 omnilector，连 import 都不做
    if bool(request.get("fastText")):
        emit(fast_text_payload(target, started))
        return

    try:
        import omnilector
    except Exception as exc:  # noqa: BLE001
        fail("OMNILECTOR_MISSING", f"cannot import omnilector: {exc}. Run the install script first.")

    options: dict[str, object] = {}
    languages = request.get("languages") or "zh"
    options["languages"] = languages
    if request.get("layout") is not None:
        options["layout"] = bool(request["layout"])
    max_pages = request.get("maxPages")
    if isinstance(max_pages, int) and max_pages > 0:
        options["max_pages"] = max_pages

    try:
        document = omnilector.read(str(target), **options)
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        code = "UNSUPPORTED_FORMAT" if "Unsupported" in name else "CONVERSION_FAILED"
        fail(code, f"{name}: {exc}")

    if getattr(document, "error", None) is not None:
        err = document.error
        fail("CONVERSION_FAILED", f"{type(err).__name__}: {err}")

    # 先清洗再切块：公式乱码不会污染标题判断和段落切分
    markdown = scrub_math_garbage(document.to_markdown() or "")
    blocks = split_blocks(markdown)
    blocks, title = derive_title(blocks, target.name)
    title = scrub_math_garbage(title).strip() or Path(target.name).stem
    markdown = "\n\n".join(blocks).strip() + "\n"
    paragraphs = to_paragraphs(markdown)

    # 图表提取（只依赖系统 Python 里的 PyMuPDF，和 omnilector 无关）
    # 图表提取最吃算力：关闭时直接跳过，连 PyMuPDF 的像素解码都不做
    if request.get("extractImages", True) is False:
        images, image_warnings = [], []
    else:
        raw_images_dir = str(request.get("imagesDir") or "").strip()
        images_base = Path(raw_images_dir) if raw_images_dir else Path(tempfile.gettempdir()) / "paper-reader-images"
        images, image_warnings = extract_pdf_images(target, images_base)

    methods = []
    for page in getattr(document, "pages", []) or []:
        method = getattr(page, "method", None)
        if method and method not in methods:
            methods.append(method)

    engines = list(getattr(document, "engines", []) or [])
    warnings = list(getattr(document, "warnings", []) or []) + image_warnings

    emit(
        {
            "ok": True,
            "title": title,
            "markdown": markdown,
            "paragraphs": paragraphs,
            "images": images,
            "meta": {
                "kind": getattr(document, "kind", "unknown"),
                "pages": len(getattr(document, "pages", []) or []),
                "methods": methods,
                "engines": engines,
                "warnings": warnings[:20],
                "chars": len(markdown),
                "elapsedMs": int((time.time() - started) * 1000),
            },
        }
    )


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        traceback.print_exc(file=sys.stderr)
        fail("INTERNAL", traceback.format_exc(limit=3).splitlines()[-1][:400])
