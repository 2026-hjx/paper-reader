"""paper-reader 打包入口 / launcher。

开发态：
    python launcher.py            # 等同 python gui\\app.py

打包后（PyInstaller）：
    gui\\ 与 plugin\\ 由 --add-data 放进 sys._MEIPASS（onedir 下是 _internal\\），
    本文件负责：
      1. 把 TEMP/TMP 指到 exe 旁边，绕开系统临时目录的权限/杀软拦截；
      2. 把 gui\\ 放进 sys.path，让 app.py 里的 import assist / pipeline 能找到；
      3. 无控制台（--windowed）时把 stdout/stderr 落到日志文件；
      4. 任何未捕获异常都弹一个 Windows 消息框，而不是双击后"什么都没发生"。
"""

from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / f".paper-reader-write-test-{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _prepare_temp_dir() -> Path | None:
    """把 TEMP/TMP 重定向到 exe 所在目录。

    顺序：PAPER_READER_TEMP → exe 所在目录 → %LOCALAPPDATA%\\paper-reader\\tmp
          → 系统临时目录\\paper-reader。

    注意：--onefile 的解压在进入 Python 之前就完成了，这里改 TEMP 管不到那一步；
    onedir 模式不需要解压，所以这里主要是给 Gradio 上传、TTS 和子进程用。
    """
    if not _frozen():
        return None

    candidates: list[Path] = []
    override = os.environ.get("PAPER_READER_TEMP", "").strip()
    if override:
        candidates.append(Path(override))
    candidates.append(Path(sys.executable).resolve().parent)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "paper-reader" / "tmp")
    candidates.append(Path(tempfile.gettempdir()) / "paper-reader")

    for candidate in candidates:
        try:
            if not _writable(candidate):
                continue
        except OSError:
            continue
        resolved = str(candidate)
        os.environ["TEMP"] = resolved
        os.environ["TMP"] = resolved
        os.environ["TMPDIR"] = resolved
        tempfile.tempdir = resolved  # 让本进程内的 tempfile 立刻生效
        return candidate
    return None


def _base_dir() -> Path:
    """exe 的解压目录（onedir 下是 _internal）或源码根目录。"""
    if _frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def _gui_dir() -> Path:
    base = _base_dir()
    for candidate in (base / "gui", Path(sys.executable).resolve().parent / "gui"):
        if (candidate / "app.py").is_file():
            return candidate
    return base / "gui"


def _log_path() -> Path:
    root = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    directory = Path(root) / "paper-reader" / "logs"
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        directory = Path(tempfile.gettempdir())
    return directory / "paper-reader.log"


def _setup_streams() -> Path:
    """--windowed 下 sys.stdout/sys.stderr 是 None，print()/库写日志会出错。

    统一重定向到 %LOCALAPPDATA%\\paper-reader\\logs\\paper-reader.log，
    出问题时把这份日志发出来即可。
    """
    log_path = _log_path()
    if not _frozen():
        return log_path
    try:
        stream = open(log_path, "a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        try:
            fallback = Path(tempfile.gettempdir()) / "paper-reader.log"
            stream = open(fallback, "a", encoding="utf-8", errors="replace", buffering=1)
            log_path = fallback
        except OSError:
            stream = open(os.devnull, "w", encoding="utf-8")
    sys.stdout = stream
    sys.stderr = stream
    return log_path


def _fatal(message: str) -> None:
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "paper-reader", 0x10)
    except Exception:  # noqa: BLE001
        try:
            print(message)
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    # 必须在 import gradio 之前关掉遥测
    os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

    gui_dir = _gui_dir()
    if str(gui_dir) not in sys.path:
        sys.path.insert(0, str(gui_dir))

    # 把绝对路径传给 app.py，避免打包后 __file__ / _MEIPASS 解析出岔子
    os.environ.setdefault("PAPER_READER_RESOURCE_DIR", str(_base_dir()))
    os.environ.setdefault("PAPER_READER_GUI_DIR", str(gui_dir))

    if _frozen():
        print(f"[launcher] base={_base_dir()}")
        print(f"[launcher] gui={gui_dir}")
        print(f"[launcher] TEMP={os.environ.get('TEMP')}")

    import app  # noqa: E402  (gui/app.py)

    return app.main()


if __name__ == "__main__":
    _prepare_temp_dir()
    log_path = _setup_streams()
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        detail = traceback.format_exc()
        tail = "\n".join(detail.strip().splitlines()[-12:])
        _fatal(
            "paper-reader 启动失败：\n\n"
            f"{tail}\n\n"
            f"完整日志：{log_path}"
        )
        raise SystemExit(1)