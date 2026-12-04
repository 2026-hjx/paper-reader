# Phase 0 — 环境自检报告

生成时间：2026-12-03 20:0x（本机）
检测方式：DSH 会话内实测 + `paper-reader/scripts/phase0_check.ps1`

## 1. 实测结果

| 项目 | 实测值 | 结论 |
|---|---|---|
| Python | `D:\python\python.exe`　3.14.7 | 可用（omnilector 要求 ≥3.10）|
| pip | 26.2.1 | 可用 |
| site-packages | `D:\python\Lib\site-packages`（**当前用户不可写**）| 必须用 venv 或 `--user` |
| omnilector | **未安装**（import 失败，CLI 不存在）| 待安装 |
| git | **未安装** | 不能用 `git+https`，改用 PyPI 正式版 1.1.0 |
| Ollama | 0.40.19，`http://127.0.0.1:11434` 可达 | 可用 |
| 本地模型 | `qwen2.5:7b`　7.6B　Q4_K_M　4.4 GB　ctx 32768 | 符合 7B/Q4_K_M 约束 |
| 大模型越界检查 | 无 ≥13B 模型 | 通过 |
| Piper | `D:\piper_windows_amd64\piper\piper.exe` + `zh_CN-huayan-medium.onnx`（60.3 MB）| 实测合成成功（RTF 0.06，4.3 s 音频 0.27 s 生成）|
| GPU | RTX 5060 Laptop，8151 MiB，驱动 621.24 | 8 GB 边界确认 |
| Node / pnpm | 系统 PATH 无 node；DSH 自带 `%USERPROFILE%\.dsh\dsh-runtimes\...\node.exe` 与 `pnpm.mjs` | 插件构建用 DSH 自带版本 |
| DSH profile | `desktop` → `C:\Users\skk\.dsh\profiles\desktop` | 插件装到该 profile |
| 外网 | 沙箱 shell 的 TLS 被拒（schannel 无凭证）；**Python(OpenSSL) 访问 PyPI 正常** | 安装需在普通窗口执行 |

## 2. 三个已确认的环境风险（及对策）

1. **`git+https` 安装方式不可用**：本机没有 git。
   对策：直接用 PyPI 上的 `omnilector==1.1.0`（与 GitHub 同源，含 `[office,layout]` extras）。
2. **`D:\python` 的 site-packages 不可写**：`pip` 会退化成 `--user` 安装，CLI 不在 PATH。
   对策：建项目专用 venv，路径写死，插件永远调用 `paper-reader\.venv\Scripts\python.exe`，不受 PATH 影响。
3. **Python 3.14 很新**：已逐个核对关键二进制依赖的 cp314 wheel，全部存在：
   `onnxruntime 1.32 (cp314)`、`pyclipper 1.4.0 (cp314)`、`shapely 2.2.0 (cp314)`、
   `pymupdf 2.2 (cp311-abi3，兼容 3.14)`、`opencv-python-headless 5.1 (cp37-abi3)`、
   `rapid-layout / rapid-table / rapidocr`（纯 Python）。
   → 3.14 可跑，无需另装 3.12。若安装中仍有个别包报「no matching distribution」，退路是
   `pip install "omnilector[office]"`（保留 OCR，仅失去版面/表格结构增强）。

## 3. 安装命令（请在**普通 PowerShell 窗口**执行，不要在本会话沙箱内）

```powershell
cd C:\Users\skk\Documents\deepseek-harness\default-workspace\paper-reader

# 1) 项目专用环境
D:\python\python.exe -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip

# 2) omnilector（PyPI 版，替代 git+https）
.\.venv\Scripts\python.exe -m pip install "omnilector[office,layout]"

# 3) 离线 OCR/版面模型（唯一一次需要联网的下载；之后断网可用）
.\.venv\Scripts\omnilector.exe download --lang zh
```

## 4. 验证命令（Phase 0 的验收动作）

```powershell
cd C:\Users\skk\Documents\deepseek-harness\default-workspace\paper-reader

# 4.1 包是否装上
.\.venv\Scripts\python.exe -m pip show omnilector

# 4.2 能 import 且打印版本
.\.venv\Scripts\python.exe -c "import omnilector, sys; print(omnilector.__version__); print(sys.executable)"

# 4.3 CLI 是否可用
.\.venv\Scripts\omnilector.exe --help

# 4.4 依赖完整性（无 broken requirement 即通过）
.\.venv\Scripts\python.exe -m pip check

# 4.5 综合体检（模型缓存 / OCR 后端 / 真实转换）
.\.venv\Scripts\python.exe .\scripts\check_omnilector.py
.\.venv\Scripts\python.exe .\scripts\check_omnilector.py "D:\papers\某篇论文.pdf"

# 4.6 全环境一键体检（Python + Ollama + Piper + GPU）
powershell -ExecutionPolicy Bypass -File .\scripts\phase0_check.ps1
```

判定标准：4.1–4.4 全绿；4.5 输出 `READY` 且能看到模型缓存目录的 MB 数；
4.6 输出 `PHASE 0 ENVIRONMENT: GREEN`。

## 5. 本阶段已交付文件

- `paper-reader/scripts/phase0_check.ps1` — 全环境自检（Python / omnilector / Ollama / Piper / GPU / 网络）
- `paper-reader/scripts/check_omnilector.py` — omnilector 专项探针（可带样例文件做真实转换）
- `paper-reader/samples/piper_smoke.wav` — Piper 中文合成实测产物（4.3 秒）

## 6. 待确认

Phase 0 只差「omnilector 未安装」一项。安装与模型下载完成后，把 4.5 与 4.6 的输出贴回来，
或直接说「装好了」，我进入 Phase 1（插件骨架 + `ingest_document`）。
