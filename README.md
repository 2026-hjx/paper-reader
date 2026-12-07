# 📚 Paper-Reader (本地离线论文阅读助手)

## ⚠️ 硬件门槛（非常重要）

本项目依赖纯本地的 AI 算力（本地大模型推理），**对显卡有硬性要求**：
*   **推荐配置**：拥有 **8GB 及以上显存** 的独立显卡（如 RTX 3060/4060 及以上）。
*   **不支持**：轻薄本、核显、或显存低于 8GB 的老旧显卡（例如 6GB 显存的显卡，强行运行会导致爆显存或极度卡顿）。
*   *💡 如果你没有符合条件的显卡，敬请期待未来推出的【在线云端版】（支持填入 API Key，无需本地算力）。*
* **QQ讨论群**：1139425091

一个基于 DeepSeek 辅助开发、结合 Gradio UI 与本地大模型的纯本地、离线论文辅助阅读神器。**全程断网可用，绝对保护论文隐私**，专为阅读未发表的机密论文、长篇外文文献而设计。

## 🖼️ 界面预览

| 白天（流萤春日） | 夜晚（深蓝毛玻璃） |
|---|---|
| ![day](docs/screenshots/ui-day.png) | ![night](docs/screenshots/ui-night.png) |

## ✨ 核心特性

- 🔒 **绝对隐私**：底层 PDF 解析、大模型推理、语音合成均在本地完成，断网可用，论文数据绝不上传云端。
- ⚡ **一键极速解析**：基于本地 `qwen2.5:7b` 模型，极速生成 300-500 字中文导览摘要、结构大纲与关键句。
- 🖼️ **图表智能提取**：自动提取 PDF 内嵌图表，底层自动修正 PDF 图像旋转与镜像矩阵错误。
- 💬 **RAG 严格问答**：基于原文的检索增强生成，答案附带段落出处，并在找不到答案时严格拒绝编造（防 AI 幻觉）。
- 🌐 **划词翻译**：选中原文即可一键翻译或解释专业术语。
- 🔊 **本地语音朗读**：支持 Windows 原生 SAPI 或 Piper 引擎，解放双眼。

## 🛠️ 环境准备（首次使用必看）

由于本项目依赖纯本地的 AI 算力，你的电脑需要提前安装以下环境：

1. **安装 Ollama（本地大模型运行器）**
   - 前往 [Ollama 官网](https://ollama.com/download) 下载并安装 Windows 版本。
   - 安装后，打开终端，输入以下命令下载本地大模型（约 4.7 GB）：
   `ollama pull qwen2.5:7b`

2. **安装 Python (3.10 以上) 及文档解析器（仅源码运行需要）**
   - 前往 [Python 官网](https://www.python.org/downloads/) 下载安装（务必勾选 Add Python to PATH）。
   - 打开终端，安装 PDF/Word 解析依赖：
   `pip install omnilector[office,layout] -i https://pypi.tuna.tsinghua.edu.cn/simple`
   `omnilector download --lang zh`

## 🚀 如何运行？

### 方式一：直接使用打包好的程序（推荐小白）
1. 在右侧 Releases 中下载 `paper-reader-windows.zip`。
2. 解压到一个非中文路径的文件夹（如 `D:\paper-reader`）。
3. 确保任务栏右下角 Ollama 正在运行。
4. 双击文件夹内的 `paper-reader.exe`，稍等片刻，浏览器会自动弹开界面。

### 方式二：从源码运行（推荐开发者）
- 克隆代码：`git clone https://github.com/2026-hjx/paper-reader.git`
- 进入目录：`cd paper-reader`
- 安装依赖：`pip install -r requirements.txt`
- 启动程序：`python launcher.py`

## ⚙️ 进阶说明（开发者/硬核玩家）

本项目包含一套完整的本地管线，如果您想深度定制，请参考以下说明：

- **环境变量**：支持通过 `PAPER_READER_PYTHON`、`PAPER_READER_PIPER_EXE` 等自定义路径。支持 `OLLAMA_MODELS` 更改模型存放位置。
- **断网演练**：进入 `scripts` 目录，断网后运行 `.\run_offline_test.ps1`，可一键验证解析、翻译、摘要、语音全链路并统计非回环连接，确保绝对安全。
- **故障排查**：
  - 若报 `DOC_NOT_CACHED`，说明文档缓存过期，请重新上传总结。
  - 若报 `OLLAMA_UNREACHABLE`，请检查 Ollama 是否在 11434 端口运行。

## ⚠️ 重要免责声明 (Disclaimer)

1. **关于 AI 幻觉**：本项目默认运行的是本地轻量级大模型（Qwen2.5-7B）。在处理超过 3 万字的超长论文，或包含大量复杂数学公式的文本时，模型极易产生“AI 幻觉”。本工具生成的所有结果仅供参考！请务必对照原始 PDF 核实！
2. **关于解析损耗**：若遇到解析卡死（如顶级会议的超复杂排版长文），请勾选「极速纯文本提取」。此模式会牺牲表格排版，仅做纯文本粗暴提取。若单篇文字超过 5 万字，系统会自动截断以保护显存。
3. **长文本进阶方案**：本项目定位为“离线隐私/短篇论文速读”。若需精读超长论文，敬请期待后续推出的【有线云端增强版】。

## 📄 License
本项目采用 [MIT License](LICENSE) 开源。